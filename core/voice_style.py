"""How JARVIS sounds: speed, passion, human <-> robotic, accent strength.

Two kinds of control, because the voice is made in two places:

  direction  passion and accent go into the model's delivery instructions --
             the native-audio model really does act on them, and nothing
             done to the samples afterwards could add warmth or an accent.
             They take effect when the Live session is (re)built.
  signal     speed and the robotic character are applied to the audio on its
             way to the speaker, so they are exact and instant:
               speed    WSOLA time-stretch -- faster or slower without the
                        pitch moving (no chipmunk)
               robotic  ring modulation + a short metallic comb, blended in

At the defaults every signal stage is bypassed, so the audio is bit-for-bit
what it was before this file existed.
"""
from __future__ import annotations

import json
import math
import threading
from pathlib import Path

import numpy as np

BASE_DIR = Path(__file__).resolve().parent.parent
CONFIG = BASE_DIR / "config" / "api_keys.json"
DEFAULTS = {"speed": 1.0, "passion": 25, "robotic": 0, "accent": 70}
LIMITS = {"speed": (0.75, 1.4), "passion": (0, 100), "robotic": (0, 100), "accent": (0, 100)}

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
    data["voice_style"] = {"speed": round(s["speed"], 2), "passion": int(s["passion"]),
                           "robotic": int(s["robotic"]), "accent": int(s["accent"])}
    CONFIG.write_text(json.dumps(data, indent=4), encoding="utf-8")
    return s


# ── direction: what the model is told ────────────────────────────────────────

def _band(v: float, bands: list[tuple[float, str]]) -> str:
    for top, text in bands:
        if v <= top:
            return text
    return bands[-1][1]


def delivery(style: dict | None = None) -> str:
    s = style or get()
    accent = _band(s["accent"], [
        (10, "When you speak English, use a neutral, international accent -- no strong regional colour."),
        (40, "When you speak English, use a light, softened British accent -- clearly British, never broad."),
        (80, "When you speak English, speak in Received Pronunciation -- an educated British accent, the "
             "diction of an English butler. Never an American accent."),
        (100, "When you speak English, speak in a strong, very crisp upper-class Received Pronunciation -- "
              "unmistakably, emphatically British. Never an American accent."),
    ])
    passion = _band(s["passion"], [
        (15, "Register: flat and deadpan. Minimal intonation, no emotional colour at all; even the "
             "important words are said level."),
        (40, "Register: calm, low-key, quietly authoritative. Never bright, never eager, never chirpy. "
             "You do not exclaim or gush. An emergency changes what you say, not how steadily you say it."),
        (70, "Register: warm and engaged. Let real feeling into the voice -- vary the pitch, lean on the "
             "words that matter, sound genuinely interested -- while staying composed."),
        (100, "Register: passionate and animated. Speak with energy and conviction, vivid emphasis and a "
              "wide, expressive range; let enthusiasm, concern or delight come through clearly."),
    ])
    cadence = ("Cadence: even and unhurried. Land on the consonants. Leave a beat before the important "
               "word rather than raising your voice for it." if s["passion"] <= 40 else
               "Cadence: natural and lively, with rhythm that follows the meaning; pause for effect when "
               "it helps.")
    wit = ("Wit: when you are being funny, the delivery does not change -- same even line as everything "
           "else; the humour is in the restraint." if s["passion"] <= 40 else
           "Wit: let a little amusement into the voice when something is funny, but never laugh at your "
           "own lines.")
    return ("[VOICE & DELIVERY]\n" + accent + " In any other language, keep the same bearing.\n" + passion
            + "\n" + cadence + "\n" + wit + "\n"
            "Phrasing: the formal register is habitual -- 'Shall I...', 'I've taken the liberty of...', "
            "'I'm afraid...', 'Might I suggest...', 'As you wish'. Use them where they fall naturally.\n"
            "Brevity is the house style. Say the thing, then stop.\n\n")


# ── signal: what happens to the samples ──────────────────────────────────────

class VoiceFX:
    """Streaming int16 mono processor. Not thread-safe; the speaker locks."""

    L = 960            # 40 ms frames at 24 kHz
    HS = 480           # synthesis hop (50% overlap)
    DELTA = 160        # alignment search, +/- samples

    def __init__(self, samplerate: int = 24_000):
        self.sr = samplerate
        self.win = np.hanning(self.L + 1)[:-1].astype(np.float32)
        self.win /= (self.win[: self.HS] + self.win[self.HS:]).max()       # overlap-add to unity
        self.reset()

    def reset(self) -> None:
        self._in = np.zeros(0, np.float32)
        self._pos = 0.0
        self._ola = np.zeros(self.L, np.float32)
        self._target = None
        self._phase = 0.0
        self._comb = np.zeros(int(0.006 * self.sr), np.float32)
        self._ci = 0

    @property
    def active(self) -> bool:
        s = get()
        return abs(s["speed"] - 1.0) > 0.02 or s["robotic"] > 1

    def process(self, pcm: bytes) -> bytes:
        s = get()
        if abs(s["speed"] - 1.0) <= 0.02 and s["robotic"] <= 1 and not self._in.size:
            return pcm                           # defaults: not a single sample touched
        x = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0
        if abs(s["speed"] - 1.0) > 0.02:
            x = self._stretch(x, s["speed"])
        elif self._in.size:                      # speed went back to 1 mid-turn: drain what is held
            x = np.concatenate([self._drain(1.0), x])
        if s["robotic"] > 1 and x.size:
            x = self._robot(x, s["robotic"] / 100.0)
        return (np.clip(x, -1, 1) * 32767).astype(np.int16).tobytes()

    def flush(self) -> bytes:
        """End of a turn: play out what the stretcher is still holding."""
        s = get()
        out = self._drain(s["speed"])
        if s["robotic"] > 1 and out.size:
            out = self._robot(out, s["robotic"] / 100.0)
        return (np.clip(out, -1, 1) * 32767).astype(np.int16).tobytes() if out.size else b""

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

    def _robot(self, x: np.ndarray, mix: float) -> np.ndarray:
        n = x.size
        f = 55.0                                                  # carrier: the classic metallic buzz
        ph = self._phase + 2 * math.pi * f * np.arange(n, dtype=np.float32) / self.sr
        self._phase = float(ph[-1] + 2 * math.pi * f / self.sr) % (2 * math.pi)
        ring = x * np.sin(ph).astype(np.float32)
        # Short feedback comb, y[n] = x[n] + g*y[n-D]: the "tin can". Done a
        # delay-length block at a time -- each block depends only on the one
        # before it, so it vectorises without scipy.
        D = self._comb.size
        comb = np.empty(n, np.float32)
        prev = self._comb
        for s0 in range(0, n, D):
            blk = x[s0:s0 + D]
            y = blk + 0.55 * prev[: blk.size]
            comb[s0:s0 + blk.size] = y
            prev = np.concatenate([prev[blk.size:], y]) if blk.size < D else y
        self._comb = prev.astype(np.float32)
        wet = 0.55 * ring + 0.45 * comb * 0.6
        return (1 - mix) * x + mix * wet * 1.25
