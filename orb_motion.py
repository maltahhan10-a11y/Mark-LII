"""How the floating orb travels: held, thrown, bouncing off the screen edges.

Plain numbers and no Qt, so it can be tested without a window. FloatingOrb
feeds it (overlay.py) and moves itself to whatever `step` returns.

    m.hold(x, y)            taken hold of, at the window's place
    m.drag(dx, dy, t)       the hand moved; or to(x, y, t) for a mouse
    m.let_go(t)             released: glides on if it was thrown
    m.step(dt, clamp)       -> (dx, dy) of an edge it hit, or None

The hand is seen 30 times a second and the screen redrawn 60 or more, so
while held the orb eases toward the hand instead of jumping with it.
A throw's speed is averaged over the last frames before the release, leaving
out the very last one, when the opening fingers already drag the hand along.
"""
from __future__ import annotations

import math
from collections import deque

HAND_LAG = 0.045          # seconds to close most of the gap to the hand
MOUSE_LAG = 0.012         # a mouse is exact and fast; barely soften it
THROW_WINDOW = 0.13       # how much of the path before the release counts
STALE = 0.20              # held still this long before letting go: not a throw
THROW_MIN = 420.0         # pixels a second; slower than this it stays put
THROW_MAX = 5200.0
FRICTION = 2.0            # share of its speed lost per second (as an exponent)
BOUNCE = 0.52             # speed kept off an edge
STOP = 26.0


class Motion:
    def __init__(self, x: float = 0.0, y: float = 0.0):
        self.x = self.tx = float(x)
        self.y = self.ty = float(y)
        self.vx = self.vy = 0.0
        self.mode = "still"                 # still, held, settling, free
        self.lag = HAND_LAG
        self._path: deque = deque(maxlen=24)

    @property
    def moving(self) -> bool:
        return self.mode != "still"

    def hold(self, x: float, y: float, lag: float = HAND_LAG) -> None:
        self.x = self.tx = float(x)
        self.y = self.ty = float(y)
        self.vx = self.vy = 0.0
        self.mode, self.lag = "held", lag
        self._path.clear()

    def drag(self, dx: float, dy: float, t: float) -> None:
        self.to(self.tx + dx, self.ty + dy, t)

    def to(self, x: float, y: float, t: float) -> None:
        self.tx, self.ty = float(x), float(y)
        self._path.append((t, self.tx, self.ty))

    def shift(self, dx: float, dy: float) -> None:
        """The window moved for another reason (it was resized)."""
        self.x += dx; self.tx += dx
        self.y += dy; self.ty += dy
        self._path = deque(((t, x + dx, y + dy) for t, x, y in self._path), maxlen=self._path.maxlen)

    def stop(self) -> None:
        self.mode = "still"
        self.vx = self.vy = 0.0

    def let_go(self, t: float, throw: bool = True) -> None:
        if self.mode != "held":
            return
        vx, vy = self._speed(t) if throw else (0.0, 0.0)
        speed = math.hypot(vx, vy)
        if speed < THROW_MIN:
            self.mode = "settling"
            return
        k = min(1.0, THROW_MAX / speed)
        self.vx, self.vy, self.mode = vx * k, vy * k, "free"

    def _speed(self, t: float) -> tuple[float, float]:
        path = list(self._path)
        if len(path) < 3 or t - path[-1][0] > STALE:
            return 0.0, 0.0
        path = path[:-1]
        last = path[-1]
        first = next(p for p in path if last[0] - p[0] <= THROW_WINDOW)
        dt = last[0] - first[0]
        if dt < 0.008:
            return 0.0, 0.0
        return (last[1] - first[1]) / dt, (last[2] - first[2]) / dt

    def step(self, dt: float, clamp) -> tuple[float, float] | None:
        """Move on by `dt` seconds. `clamp(x, y)` gives the nearest allowed place."""
        dt = max(0.001, min(dt, 0.05))
        if self.mode in ("held", "settling"):
            self.tx, self.ty = clamp(self.tx, self.ty)       # no slack to wind back at an edge
            k = 1 - math.exp(-dt / self.lag)
            nx, ny = self.x + (self.tx - self.x) * k, self.y + (self.ty - self.y) * k
            s = 1 - math.exp(-dt / 0.05)
            self.vx += ((nx - self.x) / dt - self.vx) * s
            self.vy += ((ny - self.y) / dt - self.vy) * s
            self.x, self.y = nx, ny
            if self.mode == "settling" and math.hypot(self.tx - nx, self.ty - ny) < 0.4:
                self.x, self.y = self.tx, self.ty
                self.stop()
            return None
        if self.mode != "free":
            return None
        f = math.exp(-FRICTION * dt)
        x, y = self.x + self.vx * dt, self.y + self.vy * dt
        self.vx *= f
        self.vy *= f
        self.x, self.y = clamp(x, y)
        hit = None
        if abs(self.x - x) > 0.01 or abs(self.y - y) > 0.01:
            hx = self.vx if abs(self.x - x) > 0.01 else 0.0
            hy = self.vy if abs(self.y - y) > 0.01 else 0.0
            if hx:
                self.vx = -self.vx * BOUNCE
            if hy:
                self.vy = -self.vy * BOUNCE
            hit = (hx, hy)
        self.tx, self.ty = self.x, self.y
        if math.hypot(self.vx, self.vy) < STOP:
            self.stop()
        return hit


def keep_on_screens(x: float, y: float, w: float, h: float, screens, margin: float = 12.0) -> tuple[float, float]:
    """The nearest place for a w by h window that stays on the desktop.

    `screens` are (left, top, right, bottom). An edge shared with another
    screen is open, so the orb can be thrown from one to the next.
    """
    if not screens:
        return x, y
    cx, cy = x + w / 2, y + h / 2

    def away(s):
        return max(s[0] - cx, 0, cx - s[2]) ** 2 + max(s[1] - cy, 0, cy - s[3]) ** 2
    s = min(screens, key=away)
    px, py = min(max(cx, s[0]), s[2]), min(max(cy, s[1]), s[3])

    def beyond(qx, qy):                      # 80 px: a taskbar can lie between two screens
        return any(o is not s and o[0] <= qx <= o[2] and o[1] <= qy <= o[3] for o in screens)
    if x < s[0] - margin and not beyond(s[0] - 80, py):
        x = s[0] - margin
    elif x + w > s[2] + margin and not beyond(s[2] + 80, py):
        x = s[2] + margin - w
    if y < s[1] - margin and not beyond(px, s[1] - 80):
        y = s[1] - margin
    elif y + h > s[3] + margin and not beyond(px, s[3] + 80):
        y = s[3] + margin - h
    return x, y
