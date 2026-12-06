"""The One Euro filter (Casiez, Roussel & Vogel, CHI 2012).

A low-pass filter whose cutoff rises with speed: a still hand is smoothed
hard, so the landmark jitter MediaPipe produces every frame stops nudging a
dial or a dragged window; a moving hand is barely smoothed, so it does not
lag. A fixed moving average can only trade one of those for the other.
"""
from __future__ import annotations

import math


class OneEuro:
    def __init__(self, min_cutoff: float = 1.2, beta: float = 0.0, d_cutoff: float = 1.0):
        self.min_cutoff, self.beta, self.d_cutoff = min_cutoff, beta, d_cutoff
        self.reset()

    def reset(self) -> None:
        self._x = self._dx = self._t = None

    @staticmethod
    def _alpha(cutoff: float, dt: float) -> float:
        tau = 1.0 / (2 * math.pi * cutoff)
        return 1.0 / (1.0 + tau / dt)

    def __call__(self, x: float, t: float) -> float:
        if self._t is None or t <= self._t:
            self._x, self._dx, self._t = x, 0.0, t
            return x
        dt = t - self._t
        self._t = t
        dx = (x - self._x) / dt
        a_d = self._alpha(self.d_cutoff, dt)
        self._dx = self._dx + a_d * (dx - self._dx)
        cutoff = self.min_cutoff + self.beta * abs(self._dx)
        a = self._alpha(cutoff, dt)
        self._x = self._x + a * (x - self._x)
        return self._x


class OneEuroAngle:
    """The same filter on an angle: unwrapped first, so crossing +/-pi is not a jump."""

    def __init__(self, min_cutoff: float = 1.0, beta: float = 0.3):
        self._f = OneEuro(min_cutoff, beta)
        self._prev: float | None = None
        self._unwrapped = 0.0

    def reset(self) -> None:
        self._f.reset()
        self._prev = None

    def __call__(self, angle: float, t: float) -> float:
        if self._prev is None:
            self._unwrapped = angle
        else:
            d = angle - self._prev
            d = (d + math.pi) % (2 * math.pi) - math.pi
            self._unwrapped += d
        self._prev = angle
        out = self._f(self._unwrapped, t)
        return (out + math.pi) % (2 * math.pi) - math.pi
