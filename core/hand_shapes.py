"""Which shape a hand is making: a small network trained on 25,000 real hands, and shapes recorded by the user.

The network was trained on hand landmarks taken from the HaGRID photographs
(tools/train_hand_shapes.py says how, and how well it does). It reads only
where the 21 points are, never the picture. Shapes the user records are matched
against their own frames, with no training: see Mine.

Positions here are "square": x and y in the same unit, whatever the camera's
shape. `core.gestures` works in units of the picture's width.
"""
from __future__ import annotations

import functools
from pathlib import Path

import numpy as np

MODEL = Path(__file__).resolve().parent.parent / "assets" / "gestures" / "shapes.npz"
SURE = 0.80                 # below this the reading is "not sure", and nothing is named

# What each one is called on screen.
NAMES = {"point": "Point", "two": "Two fingers", "three": "Three fingers", "gun": "Thumb and two fingers",
         "four": "Four fingers", "palm": "Open hand", "fist": "Fist", "ok": "OK sign", "call": "Call me",
         "rock": "Rock on", "thumbs_up": "Thumbs up", "thumbs_down": "Thumbs down"}
FINGERS = ("Thumb", "Index", "Middle", "Ring", "Little")


def points(lms, aspect: float = 1.0) -> np.ndarray:
    """(21, 2), square, from MediaPipe landmarks or plain rows."""
    a = np.array([(p.x, p.y) if hasattr(p, "x") else (p[0], p[1]) for p in lms], np.float32)
    a[:, 1] *= aspect
    return a


def size(p: np.ndarray) -> float:
    """How big the hand is: the wrist to the four knuckles, on average."""
    return float(np.linalg.norm(p[[5, 9, 13, 17]] - p[0], axis=1).mean()) or 1e-6


def features(p: np.ndarray) -> np.ndarray:
    """Every point from the wrist in hand sizes, then how open each finger is and which tips are close together."""
    q = (p - p[0]) / size(p)
    tips, mids = q[[4, 8, 12, 16, 20]], q[[2, 6, 10, 14, 18]]
    reach = np.linalg.norm(tips, axis=1) / np.maximum(np.linalg.norm(mids, axis=1), 1e-3)
    thumb = np.linalg.norm(tips[1:] - tips[0], axis=1)
    side = np.linalg.norm(tips[2:] - tips[1:-1], axis=1)
    return np.concatenate([q[1:].ravel(), reach, thumb, side]).astype(np.float32)


def openness(p: np.ndarray) -> list[float]:
    """How straight each finger is, 0 (curled) to 1 (straight), thumb first. From the angles at its joints."""
    out = []
    for a, b, c, d in ((1, 2, 3, 4), (5, 6, 7, 8), (9, 10, 11, 12), (13, 14, 15, 16), (17, 18, 19, 20)):
        u, v, w = p[b] - p[a], p[c] - p[b], p[d] - p[c]
        bend = sum(np.degrees(np.arccos(np.clip(m @ n / max(1e-9, np.linalg.norm(m) * np.linalg.norm(n)), -1, 1)))
                   for m, n in ((u, v), (v, w)))
        out.append(float(np.clip(1 - bend / (90 if a == 1 else 160), 0, 1)))
    return out


@functools.lru_cache(maxsize=1)
def _net():
    with np.load(MODEL) as z:
        return {k: z[k] for k in z.files}


def read(p: np.ndarray) -> tuple[str, float]:
    """(shape, how sure). "" when it is none of them, or not clearly one."""
    m = _net()
    x = (features(p) - m["mean"]) / m["std"]
    h = np.maximum(x @ m["W1"] + m["b1"], 0)
    z = h @ m["W2"] + m["b2"]
    e = np.exp(z - z.max())
    e /= e.sum()
    i = int(e.argmax())
    name = str(m["labels"][i])
    return ("" if name == "none" or e[i] < SURE else name), float(e[i])


def typical(name: str) -> np.ndarray:
    """(21, 2): what this shape usually looks like, from the wrist in hand sizes. For drawing it."""
    m = _net()
    return m["typical"][list(m["labels"]).index(name)]


# ── shapes the user recorded ─────────────────────────────────────────────────

_WEIGHT = np.ones(21, np.float32)
_WEIGHT[[4, 8, 12, 16, 20]] = 2.0                       # the fingertips say the most


def outline(p: np.ndarray) -> np.ndarray:
    """What two shapes are compared on: the points from the wrist in hand sizes."""
    return (p - p[0]) / size(p)


def apart(a: np.ndarray, b: np.ndarray) -> float:
    """How different two outlines are, in hand sizes. Either hand, and tilted a little either way."""
    best = 9.0
    for flip in (1, -1):
        c = b * np.array([flip, 1], np.float32)
        num = float((_WEIGHT * (c[:, 0] * a[:, 1] - c[:, 1] * a[:, 0])).sum())
        den = float((_WEIGHT * (c * a).sum(1)).sum())
        t = float(np.clip(np.arctan2(num, den), -.35, .35))            # the turn that fits best, up to 20 degrees
        co, si = np.cos(t), np.sin(t)
        r = np.stack([co * c[:, 0] - si * c[:, 1], si * c[:, 0] + co * c[:, 1]], 1)
        best = min(best, float(np.sqrt((_WEIGHT * ((r - a) ** 2).sum(1)).sum() / _WEIGHT.sum())))
    return best


BASE, WIDEST = 0.17, 0.34


class Mine:
    """One recorded shape: a few typical frames, and how far a hand may be from them."""

    def __init__(self, frames, slack: float = 1.0):
        self.frames = [np.asarray(f, np.float32) for f in frames]
        self.slack = slack
        wobble = [min((apart(f, g) for g in self.frames if g is not f), default=0) for f in self.frames]
        self.limit = float(np.clip(BASE + 1.2 * max(wobble, default=0), BASE, WIDEST)) * slack

    def fit(self, o: np.ndarray) -> float:
        """1 is the same shape, 0.5 the edge of what counts, 0 nothing like it."""
        d = min(apart(f, o) for f in self.frames)
        return float(max(0.0, 1 - .5 * d / self.limit))

    @staticmethod
    def pick(frames, keep: int = 6) -> list[np.ndarray]:
        """The frames to keep from a recording: the most typical first, then the ones that add most."""
        fs = [np.asarray(f, np.float32) for f in frames][:: max(1, len(frames) // 40)]
        d = np.array([[apart(a, b) for b in fs] for a in fs])
        ok = d.mean(1) <= np.median(d.mean(1)) * 1.8 + 1e-6             # a hand on its way in or out is not the shape
        fs, d = [f for f, k in zip(fs, ok) if k], d[ok][:, ok]
        chosen = [int(d.mean(1).argmin())]
        while len(chosen) < min(keep, len(fs)):
            chosen.append(int(d[:, chosen].min(1).argmax()))
        return [fs[i] for i in chosen]
