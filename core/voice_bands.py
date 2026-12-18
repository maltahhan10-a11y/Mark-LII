"""His voice as eighteen levels, deep sounds first: what makes the reactor's cells ripple with the words.

The speaker only keeps a reference to the block it has just played; the sums are done here, on whoever
asks (about 25 times a second, 0.05 ms each), never on the audio thread.
"""
from __future__ import annotations

import time

import numpy as np

COUNT, LOW, HIGH, SIZE = 18, 80.0, 8000.0, 1024
PEAK_S = 2.0                                         # a quiet voice and a loud one both fill the ring


class Bands:
    def __init__(self, rate: int, clock=time.monotonic):
        f = np.fft.rfftfreq(SIZE, 1.0 / rate)
        edges = np.geomspace(LOW, min(HIGH, rate / 2 * .98), COUNT + 1)
        # A low band is narrower than one step of the transform, so each band takes at least the step nearest to it.
        self._at = [(int(np.searchsorted(f, a)), int(np.searchsorted(f, b))) for a, b in zip(edges, edges[1:])]
        self._at = [(min(a, len(f) - 1), max(b, min(a, len(f) - 1) + 1)) for a, b in self._at]
        self._window = np.hanning(SIZE).astype(np.float32)
        self._peak, self._when, self._clock = 1e-3, clock(), clock

    def read(self, pcm: bytes | None) -> list[float] | None:
        """Eighteen numbers from 0 to 1 for a block of 16-bit sound, or None when there is nothing to hear."""
        if not pcm or len(pcm) < 256:
            return None
        x = np.frombuffer(pcm[-SIZE * 2:], np.int16).astype(np.float32) / 32768.0
        if len(x) < SIZE:
            x = np.pad(x, (SIZE - len(x), 0))
        s = np.abs(np.fft.rfft(x * self._window))
        v = np.sqrt(np.array([s[a:b].max() for a, b in self._at]) / (SIZE / 4))
        now = self._clock()
        self._peak = max(float(v.max()), self._peak * .5 ** ((now - self._when) / PEAK_S), 1e-3)
        self._when = now
        if v.max() < .02:
            return None
        return [round(float(k), 2) for k in np.clip(v / self._peak, 0, 1)]
