"""The top octave of the voice: 24 kHz speech in, 48 kHz speech out, as it streams.

Every voice Jarvis can use, online or local, stops at 12 kHz. That is what makes
"s", "t" and breath sound soft. A small network (LavaSR v2 by Yatharth Sharma,
Apache-2.0, about 14 million weights) hears the speech below that and writes what
belongs above it. The speech itself passes through untouched; only the missing
part is added.

It runs in numpy, so nothing extra is installed, and many times faster than the
speech plays. If the file is missing the voice is simply played as it was.
"""
from __future__ import annotations

import threading
from pathlib import Path

import numpy as np

FILE = Path(__file__).resolve().parent.parent / "assets" / "voices" / "detail.npz"
IN, OUT = 24_000, 48_000
N, HOP = 2048, 512
PAD = (N - HOP) // 2                    # frame i covers samples [i*HOP - PAD, i*HOP - PAD + N)
PAST, AHEAD, STEP = 20, 3, 6            # frames of context kept, waited for, and made at a time
FROM, TO = 10_500.0, 11_800.0           # Hz over which the made part comes in

_net: "Net | None | bool" = False       # False: not tried yet
_lock = threading.Lock()


class Net:
    """The network itself: 80 mel bands to a 48 kHz spectrum, frame by frame."""

    def __init__(self, path: Path = FILE):
        w = {}
        with np.load(path) as z:
            for k in z.files:
                if k.endswith("|s"):
                    continue
                v = z[k].astype(np.float32)
                w[k] = v * z[k + "|s"].reshape((-1,) + (1,) * (v.ndim - 1)) if k + "|s" in z.files else v
        self.fb, self.out = w["fb"], (w["head.out.w"].T.copy(), w["head.out.b"])
        self.embed = (w["embed.w"].reshape(w["embed.w"].shape[0], -1).T.copy(), w["embed.b"])
        self.first, self.last = (w["norm.w"], w["norm.b"]), (w["final_layer_norm.w"], w["final_layer_norm.b"])
        self.blocks = []
        i = 0
        while f"{i}.gamma" in w:
            g = {k.split(".", 1)[1]: v for k, v in w.items() if k.startswith(f"{i}.")}
            self.blocks.append((g["dwconv.w"][:, 0, :].T.copy(), g["dwconv.b"], (g["norm.w"], g["norm.b"]), g["pw1.w"].T.copy(), g["pw1.b"],
                                g["pw2.w"].T.copy(), g["pw2.b"], g["gamma"]))
            i += 1
        self.win = np.hanning(N + 1)[:-1].astype(np.float32)

    @staticmethod
    def _norm(x, wb):
        x = x - x.mean(-1, keepdims=True)
        return x / np.sqrt((x * x).mean(-1, keepdims=True) + 1e-6) * wb[0] + wb[1]

    def mel(self, frames: np.ndarray) -> np.ndarray:
        return np.log(np.maximum(np.abs(np.fft.rfft(frames * self.win, axis=1)).astype(np.float32) @ self.fb, 1e-7))

    def spectrum(self, mel: np.ndarray, start: int = 0, stop: int | None = None) -> np.ndarray:
        """The spectra of frames [start:stop], judged with all of `mel` as context."""
        t = len(mel)
        x = np.lib.stride_tricks.sliding_window_view(np.pad(mel, ((3, 3), (0, 0))), 7, axis=0).reshape(t, -1) @ self.embed[0] + self.embed[1]
        x = self._norm(x, self.first)
        for k, kb, norm, a, ab, b, bb, gamma in self.blocks:
            p = np.pad(x, ((3, 3), (0, 0)))
            y = kb + sum(p[j:j + t] * k[j] for j in range(7))
            y = self._norm(y, norm) @ a + ab
            y = .5 * y * (1 + np.tanh(.7978846 * (y + .044715 * y * y * y)))
            x = x + gamma * (y @ b + bb)
        o = self._norm(x[start:stop], self.last) @ self.out[0] + self.out[1]
        half = N // 2 + 1
        size, turn = np.exp(np.minimum(o[:, :half], 6.9)), o[:, half:]
        return size * (np.cos(turn) + 1j * np.sin(turn))


def net() -> Net | None:
    """The network, opened once. None when it cannot be."""
    global _net
    with _lock:
        if _net is False:
            try:
                _net = Net()
            except Exception as exc:
                print(f"[Voice] playing without the added detail: {exc}")
                _net = None
        return _net


def _half_band(taps: int = 63) -> np.ndarray:
    n = np.arange(taps) - taps // 2
    return (np.sinc(n * .485) * .97 * np.kaiser(taps, 7)).astype(np.float32)


class Detail:
    """One stream. `process` takes float samples at 24 kHz and gives them back at 48 kHz, a little later."""

    _FIR = _half_band()

    def __init__(self, network: Net | None = None):
        self.net = network or net()
        f = np.fft.rfftfreq(N, 1 / OUT)
        self._mask = np.clip((f - FROM) / (TO - FROM), 0, 1).astype(np.float32)
        self.reset()

    def reset(self) -> None:
        self._tail = np.zeros(self._FIR.size - 1, np.float32)
        self._x = np.zeros(PAD, np.float32)                  # speech at 48 kHz, from the first frame not yet read
        self._mel = np.zeros((0, 80), np.float32)            # past context, then frames read but not made
        self._new = 0                                        # how many of those are not made
        self._ola = np.zeros(N, np.float32)
        self._dry = np.zeros(PAD, np.float32)                # speech waiting for its top
        self._skip = PAD                                     # the silence put in front of it

    def _double(self, x: np.ndarray) -> np.ndarray:
        up = np.zeros(x.size * 2, np.float32)
        up[::2] = x
        up = np.concatenate([self._tail, up])
        self._tail = up[-self._tail.size:].copy()
        return np.convolve(up, self._FIR, "valid").astype(np.float32)

    def process(self, x: np.ndarray, end: bool = False) -> np.ndarray:
        if not x.size and not end:
            return np.zeros(0, np.float32)
        y = self._double(x)
        if self.net is None:
            return y
        self._x, self._dry = np.concatenate([self._x, y]), np.concatenate([self._dry, y])
        n = (self._x.size - N) // HOP + 1 if self._x.size >= N else 0
        if n:
            self._mel = np.concatenate([self._mel, self.net.mel(np.lib.stride_tricks.sliding_window_view(self._x, N)[::HOP][:n])])
            self._x = self._x[n * HOP:].copy()
            self._new += n
        make = self._new - (0 if end else AHEAD)
        if make < (1 if end else STEP):
            return np.zeros(0, np.float32)
        at = len(self._mel) - self._new
        made = np.fft.irfft(self.net.spectrum(self._mel, at, at + make) * self._mask, axis=1).astype(np.float32) * self.net.win / 1.5
        out = np.zeros(make * HOP + N, np.float32)
        out[:N] = self._ola
        for i, fr in enumerate(made):
            out[i * HOP:i * HOP + N] += fr
        self._ola = out[make * HOP:make * HOP + N].copy()
        self._new -= make
        self._mel = self._mel[max(0, at + make - PAST):].copy()
        top, dry = out[:make * HOP], self._dry[:make * HOP]
        self._dry = self._dry[make * HOP:].copy()
        dry = dry + top[:dry.size]
        lead, self._skip = dry[self._skip:], max(0, self._skip - dry.size)
        return lead

    def flush(self) -> np.ndarray:
        """What is still inside, at the end of a turn."""
        out = self.process(np.zeros(N, np.float32), end=True)
        self.reset()
        return out
