"""Which movement a hand made: circles, ticks and other drawn signs, straight throws, waves, and the user's own.

A movement is the path of one point (the fingertip when pointing, else the
palm). Paths are compared after being cut into 32 equal steps, centred and
scaled, by where they go and by which way they are heading at each step. The
built-in signs are drawn here; the user's are three takes of their own.
"""
from __future__ import annotations

import functools
import math

import numpy as np

NAMES = {"swipe_up": "Swipe up", "swipe_down": "Swipe down", "wave": "Wave", "circle_right": "Circle clockwise",
         "circle_left": "Circle the other way", "check": "Draw a tick", "zed": "Draw a Z", "triangle": "Draw a triangle"}
DRAWN = ("circle_right", "circle_left", "check", "zed", "triangle")      # with one finger out
STEPS = 32
LOOKS_LIKE = 0.86           # how alike a path and a sign must be
TICK_LIKE = 0.92            # a tick is only two strokes, so stray paths come close to it
CLEARER = 0.035             # and by how much more than the next sign
LEAST = 1.5                 # a path must span this many hand sizes to be a movement at all


def even(path: np.ndarray, n: int = STEPS) -> np.ndarray:
    """The path as n points equally far apart along it."""
    p = np.asarray(path, np.float32)[:, :2]
    d = np.concatenate([[0], np.cumsum(np.linalg.norm(np.diff(p, axis=0), axis=1))])
    if d[-1] <= 0:
        return np.repeat(p[:1], n, 0)
    at = np.linspace(0, d[-1], n)
    return np.stack([np.interp(at, d, p[:, 0]), np.interp(at, d, p[:, 1])], 1).astype(np.float32)


def signature(path: np.ndarray) -> np.ndarray:
    """Half where it goes, half which way it is heading, each of length 1: a dot product is the likeness."""
    p = even(path)
    c = p - p.mean(0)
    c /= max(1e-9, float(np.linalg.norm(c)))
    v = p[2:] - p[:-2]
    v /= np.maximum(np.linalg.norm(v, axis=1, keepdims=True), 1e-9)
    v /= math.sqrt(len(v))
    return np.concatenate([c.ravel(), v.ravel()]) * math.sqrt(.5)


def _corners(*pts, close=False):
    pts = [*pts, pts[0]] if close else list(pts)
    return even(np.array(pts, np.float32), 64)


@functools.lru_cache(maxsize=1)
def _signs() -> tuple[np.ndarray, list[str]]:
    out: list[tuple[str, np.ndarray]] = []

    def add(name, path):
        for tilt in (-14, 0, 14):
            t = math.radians(tilt)
            out.append((name, signature(path @ np.array([[math.cos(t), math.sin(t)], [-math.sin(t), math.cos(t)]]))))
    for start in range(0, 360, 30):
        for name, way in (("circle_right", 1), ("circle_left", -1)):
            for turns in (.88, 1.0, 1.15):
                a = np.radians(start) + way * np.linspace(0, 2 * np.pi * turns, 64)
                out.append((name, signature(np.stack([np.cos(a), np.sin(a)], 1))))
    for bottom in (.3, .4):
        add("check", _corners((0, .55), (bottom, 1), (1.1, 0)))
    for h in (.75, 1.05):
        add("zed", _corners((0, 0), (1, 0), (0, h), (1, h)))
    corners = ((.5, 0), (1, .9), (0, .9))
    for s in range(3):
        for way in (1, -1):
            add("triangle", _corners(*[corners[(s + way * i) % 3] for i in range(3)], close=True))
    return np.array([s for _n, s in out]), [n for n, _s in out]


def span(path: np.ndarray) -> float:
    p = np.asarray(path)[:, :2]
    return float(np.linalg.norm(p.max(0) - p.min(0)))


def read(path, seconds: float, hand: float, drawing: bool) -> tuple[str, float]:
    """(movement, how sure) for a finished path. `hand` is the size of the hand; `drawing` is one finger out."""
    p = np.asarray(path, np.float32)[:, :2]
    if len(p) < 5 or span(p) < LEAST * hand:
        return "", 0.0
    if drawing:
        sigs, names = _signs()
        like = sigs @ signature(p)
        best: dict[str, float] = {}
        for n, s in zip(names, like):
            best[n] = max(best.get(n, 0), float(s))
        (a, sa), (_b, sb) = sorted(best.items(), key=lambda kv: -kv[1])[:2]
        return (a if sa >= (TICK_LIKE if a == "check" else LOOKS_LIKE) and sa - sb >= CLEARER else ""), sa
    go = p[-1] - p[0]
    far = float(np.linalg.norm(go))
    straight = far / max(1e-9, float(np.linalg.norm(np.diff(even(p, 16), axis=0), axis=1).sum()))
    upright = abs(go[1]) / max(far, 1e-9)
    if straight > .88 and upright > .88 and seconds < .9 and far > 1.8 * hand:
        return ("swipe_up" if go[1] < 0 else "swipe_down"), min(1.0, straight * upright)
    return "", 0.0


def waving(path, hand: float) -> bool:
    """Side to side at least three times, without wandering off. Asked while the hand is still moving."""
    p = np.asarray(path, np.float32)
    if len(p) < 8:
        return False
    x, turns, at, way = p[:, 0], 0, p[0, 0], 0
    for v in x:
        if way >= 0 and v < at - .5 * hand:
            turns, way, at = turns + (way != 0), -1, v
        elif way <= 0 and v > at + .5 * hand:
            turns, way, at = turns + (way != 0), 1, v
        elif (way > 0 and v > at) or (way < 0 and v < at) or way == 0:
            at = v if way else at
    return turns >= 3 and float(np.ptp(p[:, 1])) < .8 * float(np.ptp(x)) and float(np.ptp(x)) < 5 * hand


class Mine:
    """A movement the user recorded, from a few takes of it."""

    def __init__(self, takes, slack: float = 1.0):
        self.takes = [np.asarray(t, np.float32) for t in takes]
        self.sigs = np.array([signature(t) for t in self.takes])
        n = len(takes)
        among = self.sigs @ self.sigs.T
        self.agree = float(among[~np.eye(n, dtype=bool)].min()) if n > 1 else 1.0       # how alike the takes were
        self.need = 1 - (1 - float(np.clip(self.agree - .05, .80, .90))) * slack

    def fit(self, path) -> float:
        """1 is the same movement, 0.5 the edge of what counts."""
        s = float((self.sigs @ signature(path)).max())
        return float(np.clip(1 - .5 * (1 - s) / max(1e-6, 1 - self.need), 0, 1))
