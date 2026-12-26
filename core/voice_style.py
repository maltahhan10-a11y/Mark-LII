"""The sound of the voice on its way to the speaker: the chosen character and the speed.

core/voices.py says what each of the three voices is; this turns samples into it.
Everything is done on the stream as it plays, a chunk at a time, in numpy:

  speed and pitch   WSOLA time-stretch, then a resample. Speed never moves the
                    pitch and pitch never moves the timing.
  character         one equaliser curve, a leveller that keeps every word close, soft saturation, a slow ring, a short
                    metal comb and a few early reflections
"""
from __future__ import annotations

import functools
import json
import math
import threading
from pathlib import Path

import numpy as np

from core import voices

BASE_DIR = Path(__file__).resolve().parent.parent
CONFIG = BASE_DIR / "config" / "api_keys.json"
DEFAULTS = {"speed": 1.0}
LIMITS = {"speed": (0.75, 1.4)}

_lock = threading.Lock()
_style: dict | None = None


def _clamp(style: dict) -> dict:
    out = dict(DEFAULTS)
    for k, (lo, hi) in LIMITS.items():
        try:
            out[k] = max(lo, min(hi, float(style.get(k, DEFAULTS[k]))))
        except (TypeError, ValueError):
            pass
    return out


def get() -> dict:
    global _style
    with _lock:
        if _style is None:
            try:
                raw = json.loads(CONFIG.read_text(encoding="utf-8")).get("voice_style") or {}
            except Exception:
                raw = {}
            _style = _clamp(raw)
        return dict(_style)


def set_live(**kw) -> dict:
    """Change the style for this run (the speaker reads it every chunk)."""
    global _style
    with _lock:
        _style = _clamp({**(_style or DEFAULTS), **kw})
        return dict(_style)


def save(style: dict | None = None) -> dict:
    s = set_live(**(style or {}))
    try:
        data = json.loads(CONFIG.read_text(encoding="utf-8"))
    except Exception:
        data = {}
    data["voice_style"] = {"speed": round(s["speed"], 2)}
    CONFIG.write_text(json.dumps(data, indent=4), encoding="utf-8")
    return s


# ── the character ────────────────────────────────────────────────────────────

@functools.lru_cache(maxsize=8)
def _curve(points: tuple, sr: int) -> np.ndarray:
    """A linear-phase filter through (Hz, dB) points, straight lines on a log scale between them."""
    taps = 2 * int(127 * sr / 24_000) + 1            # the same detail in the bass at any rate
    n = 4096
    f = np.fft.rfftfreq(n, 1 / sr)
    hz, db = zip(*points)
    mag = 10 ** (np.interp(np.log(np.maximum(f, 1)), np.log(hz), db) / 20)
    h = np.roll(np.fft.irfft(mag, n), taps // 2)[:taps]
    return (h * np.hamming(taps)).astype(np.float32)


class _Layer:
    """The voice again, at another pitch and in step with it: two read heads sliding along the last moments, in turn."""

    def __init__(self, pitch: float, mix: float, top: float, sr: int):
        self.pitch, self.mix, self.size = pitch, mix, int(sr * .045)
        self.fir = _curve(((20, 0), (top, 0), (top * 2, -24), (top * 4, -60)), sr) if top else None
        self._f = np.zeros(self.fir.size - 1 if top else 0, np.float32)
        self._past = np.zeros(self.size + 2, np.float32)
        self._at = 0                                  # samples so far

    def __call__(self, x: np.ndarray) -> np.ndarray:
        n, whole = x.size, np.concatenate([self._past, x])
        t = self._at + np.arange(n)
        y = np.zeros(n, np.float32)
        for head in (0.0, .5):
            place = ((1 - self.pitch) * t / self.size + head) % 1.0
            at = self._past.size + np.arange(n) - place * self.size
            lo = np.floor(at).astype(np.int64)
            part = (at - lo).astype(np.float32)
            y += (np.sin(np.pi * place) ** 2).astype(np.float32) * (whole[lo] * (1 - part) + whole[np.minimum(lo + 1, whole.size - 1)] * part)
        self._past = whole[-self._past.size:].copy()
        self._at += n
        if self.fir is not None:
            whole = np.concatenate([self._f, y])
            self._f = whole[-self._f.size:].copy()
            y = np.convolve(whole, self.fir, "valid").astype(np.float32)
        return self.mix * y


class Character:
    """One voices.Sound applied to a stream of float samples."""

    def __init__(self, sound: voices.Sound, sr: int):
        self.s, self.sr = sound, sr
        self.fir = _curve(sound.eq, sr) if sound.eq else None
        self._x = np.zeros(self.fir.size - 1 if sound.eq else 0, np.float32)
        self._block = sr // 400                       # 2.5 ms
        self._held = np.zeros(0, np.float32)
        self._env, self._was = -60.0, 1.0
        self._layers = [_Layer(*spec, sr) for spec in sound.layers]
        self._phase = 0.0
        self._comb = np.zeros(max(1, int(sound.comb[0] * sr / 1000)) if sound.comb else 0, np.float32)
        self._taps = [(max(1, int(ms * sr / 1000)), g) for ms, g in sound.echoes]
        self._past = np.zeros(max((d for d, _g in self._taps), default=0), np.float32)

    @property
    def tail(self) -> int:
        """Samples of ring-out still inside at the end of a turn."""
        return self._x.size // 2 + 3 * self._comb.size + self._past.size + (self._block if self.s.press else 0)

    def _level(self, x: np.ndarray) -> np.ndarray:
        """Brings soft words up and loud ones down, without pumping. Works on whole blocks, so chunks make no difference."""
        x = np.concatenate([self._held, x])
        n = x.size // self._block
        self._held = x[n * self._block:].copy()
        if not n:
            return x[:0]
        rows = x[:n * self._block].reshape(n, self._block)
        db = 10 * np.log10((rows ** 2).mean(1) + 1e-9)
        gain = np.empty(n + 1, np.float32)
        gain[0] = self._was
        for i, v in enumerate(db):
            self._env += (v - self._env) * (.45 if v > self._env else .028)       # 4 ms up, 90 ms down
            over = self._env + 38                     # below that it is breath and room, which stay where they are
            gain[i + 1] = 10 ** ((-over * .55 + 9.5 if over > 0 else 9.5 * max(0.0, 1 + over / 14)) * self.s.press / 20)
        self._was = float(gain[n])
        ramp = np.arange(1, self._block + 1, dtype=np.float32) / self._block
        return (rows * (gain[:-1, None] + (gain[1:] - gain[:-1])[:, None] * ramp)).ravel().astype(np.float32)

    def __call__(self, x: np.ndarray) -> np.ndarray:
        s, n = self.s, x.size
        if not n:
            return x
        if self.fir is not None:
            whole = np.concatenate([self._x, x])
            self._x = whole[-self._x.size:].copy()
            x = np.convolve(whole, self.fir, "valid").astype(np.float32)
        if s.press:
            x = self._level(x)
            n = x.size
            if not n:
                return x
        if self._layers:
            x = x + sum(layer(x) for layer in self._layers)
        if s.drive:
            k = 1 + 5 * s.drive
            x = (1 - s.drive) * x + s.drive * np.tanh(k * x) / math.sqrt(k)
        if s.ring[1]:
            ph = self._phase + 2 * math.pi * s.ring[0] * np.arange(n) / self.sr
            self._phase = (self._phase + 2 * math.pi * s.ring[0] * n / self.sr) % (2 * math.pi)
            x = x * (1 - s.ring[1] + s.ring[1] * np.sin(ph).astype(np.float32))
        if s.comb:
            _ms, back, mix = s.comb
            size, wet, prev = self._comb.size, np.empty(n, np.float32), self._comb
            for at in range(0, n, size):                 # each block needs only the one before it
                blk = x[at:at + size]
                y = blk + back * prev[:blk.size]
                wet[at:at + blk.size] = y
                prev = np.concatenate([prev[blk.size:], y])
            self._comb = prev
            x = (1 - mix) * x + mix * wet
        if self._taps:
            whole = np.concatenate([self._past, x])
            keep = self._past.size
            for d, g in self._taps:
                x = x + g * whole[keep - d:keep - d + n]
            self._past = whole[-keep:].copy()
        # Loud peaks round off instead of clipping; ordinary speech is under the knee.
        x = x * s.gain
        a = np.abs(x)
        return np.where(a > .7, np.sign(x) * (.7 + .29 * np.tanh((a - .7) / .29)), x).astype(np.float32)


# ── the stream ───────────────────────────────────────────────────────────────

class VoiceFX:
    """Streaming int16 mono processor. Not thread-safe; the speaker locks."""

    L = 960            # 40 ms frames at 24 kHz
    HS = 480           # synthesis hop (50% overlap)
    DELTA = 160        # alignment search, +/- samples

    def __init__(self, samplerate: int = 24_000, persona: voices.Persona | None = None, speed: float | None = None,
                 out: int | None = None, maker: str = ""):
        """`persona` and `speed` pin this one; left out, it follows the settings as they change.
        `out` 48000 also gives the voice the top octave it was made without (core/voice_detail.py)."""
        self.out, self._maker = out or samplerate, maker
        self._detail = None
        if self.out != samplerate:
            from core import voice_detail
            self._detail = voice_detail.Detail()
        self.sr, self._pin, self._fixed = samplerate, persona, speed
        self.win = np.hanning(self.L + 1)[:-1].astype(np.float32)
        self.win /= (self.win[: self.HS] + self.win[self.HS:]).max()       # overlap-add to unity
        self.reset()

    def wear(self, who: str) -> None:
        """Shape the next samples as this one's designed voice; "" goes back to the chosen voice."""
        if not hasattr(self, "_mine"):
            self._mine = self._pin, self._maker
        self._pin, self._maker = (voices.ALL[who], "own") if who else self._mine
        self.reset()

    def reset(self) -> None:
        self._in = np.zeros(0, np.float32)
        self._pos = 0.0
        self._ola = np.zeros(self.L, np.float32)
        self._target = None
        self._res = np.zeros(3, np.float32)      # resampler: the last samples, and where between them it is
        self._frac = 1.0
        self._who = self._pin or voices.get()
        self._sound = voices.sound(self._who, self._maker)
        self._char = Character(self._sound, self.out)
        if self._detail is not None:
            self._detail.reset()
        self._fed = False

    def _now(self) -> tuple[float, float]:
        """(stretch, pitch) for this chunk, after a change of voice has been taken in."""
        who = self._pin or voices.get()
        if who is not self._who or voices.sound(who, self._maker) is not self._sound:
            self.reset()
        p = self._sound.pitch
        return (self._fixed or get()["speed"]) / p, p

    def _shape(self, x: np.ndarray, pitch: float, end: bool = False) -> bytes:
        if pitch != 1.0:
            x = self._resample(x, pitch)
        if self._detail is not None:
            x = self._detail.process(x)
            if end:
                x = np.concatenate([x, self._detail.flush()])
        if end:                                  # the character rings out
            x = np.concatenate([x, np.zeros(self._char.tail, np.float32)])
        x = self._char(x)
        return (np.clip(x, -1, 1) * 32767).astype(np.int16).tobytes()

    def process(self, pcm: bytes) -> bytes:
        speed, pitch = self._now()
        x = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0
        self._fed = self._fed or x.size > 0
        if abs(speed - 1.0) > 0.02:
            x = self._stretch(x, speed)
        elif self._in.size:                      # speed went back to 1 mid-turn: drain what is held
            x = np.concatenate([self._drain(1.0), x])
        return self._shape(x, pitch)

    def flush(self) -> bytes:
        """End of a turn: play out what is still held, and let the character ring out."""
        if not self._fed:
            return b""
        speed, pitch = self._now()
        out = self._shape(self._drain(speed), pitch, end=True)
        self.reset()
        return out

    def _resample(self, x: np.ndarray, step: float) -> np.ndarray:
        """Read the stream `step` samples at a time: under 1 is deeper and longer. Four-point curve."""
        x = np.concatenate([self._res, x])
        n = int(np.floor((x.size - 2 - self._frac) / step)) if x.size > 3 else 0
        if n <= 0:
            self._res = x
            return np.zeros(0, np.float32)
        t = self._frac + step * np.arange(n)
        i = t.astype(np.int64)
        f = (t - i).astype(np.float32)
        a, b, c, d = x[i - 1], x[i], x[i + 1], x[i + 2]
        out = b + .5 * f * (c - a + f * (2 * a - 5 * b + 4 * c - d + f * (3 * (b - c) + d - a)))
        at = self._frac + step * n
        cut = int(at) - 1
        self._res, self._frac = x[cut:].copy(), at - cut
        return out.astype(np.float32)

    # WSOLA: take frames from the input at a stride of HS*speed, each nudged
    # (within DELTA) to where it best continues the previous one, and lay them
    # down at a stride of HS. Duration scales by 1/speed; pitch does not move.
    def _stretch(self, x: np.ndarray, speed: float) -> np.ndarray:
        self._in = np.concatenate([self._in, x])
        out = []
        L, HS, D = self.L, self.HS, self.DELTA
        ha = HS * speed
        while self._pos + L + D + HS < self._in.size:
            nom = int(self._pos)
            if self._target is None:
                k = nom
            else:
                lo, hi = max(0, nom - D), nom + D
                cands = np.lib.stride_tricks.sliding_window_view(self._in[lo:hi + L], L)
                k = lo + int(np.argmax(cands @ self._target))
            frame = self._in[k:k + L] * self.win
            self._ola += frame
            out.append(self._ola[:HS].copy())
            self._ola = np.concatenate([self._ola[HS:], np.zeros(HS, np.float32)])
            self._target = self._in[k + HS:k + HS + L]
            self._pos += ha
        # forget input that no future frame can reach
        cut = max(0, int(self._pos) - D - 1)
        if cut:
            self._in = self._in[cut:]
            self._pos -= cut
        return np.concatenate(out) if out else np.zeros(0, np.float32)

    def _drain(self, speed: float) -> np.ndarray:
        """Pad with a little silence so every held sample passes through a
        frame, then release the overlap tail. Costs ~50 ms of silence at the
        end of a turn, which is where silence already is."""
        if not self._in.size:
            return np.zeros(0, np.float32)
        out = self._stretch(np.zeros(self.L + self.DELTA + self.HS, np.float32),
                            speed if abs(speed - 1.0) > 0.02 else 1.0)
        tail = self._ola[: self.L - self.HS].copy()
        self._in = np.zeros(0, np.float32)
        self._pos = 0.0
        self._ola = np.zeros(self.L, np.float32)
        self._target = None
        return np.concatenate([out, tail])


def apply(pcm: bytes, persona: voices.Persona | None = None, speed: float | None = None, out: int | None = None,
          maker: str = "") -> bytes:
    """A whole recording at once, for voice notes and samples."""
    fx = VoiceFX(persona=persona, speed=speed, out=out, maker=maker)
    return b"".join(fx.process(pcm[i:i + 9600]) for i in range(0, len(pcm), 9600)) + fx.flush()
