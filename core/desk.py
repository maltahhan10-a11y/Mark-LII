"""The hand's grip on the desktop: the mouse, the wheel, and windows that are carried, thrown and laid out.

The camera sees a hand 30 times a second; the screen is redrawn 60 times or more.
One thread closes that gap. It sleeps while nothing moves, and otherwise runs a
short list of jobs 120 times a second:

    Cursor     the mouse pointer easing after the hand
    Wheel      scrolling that rolls on after a flick
    Carry      a window in the hand: held, thrown, bouncing, landing
    Glide      windows travelling to a layout, together

Nothing here knows about cameras or Qt, and everything Windows does sits behind
one small driver (core/win/hand_driver.py), so all of it is tested without a desktop.
"""
from __future__ import annotations

import math
import threading
import time
from collections import deque

from orb_motion import Motion, keep_on_screens

HZ = 120
CURSOR_LAG = 0.014
YIELD_S = 1.2                # a real mouse that moves has the pointer for this long
WINDOW_LAG = 0.030
HARD = 1.35                  # screen widths a second: thrown this hard, a window goes to that side
LAND_S = 0.20
ZONES = {
    "left": (0, 0, 1 / 2, 1), "right": (1 / 2, 0, 1 / 2, 1), "top": (0, 0, 1, 1 / 2), "bottom": (0, 1 / 2, 1, 1 / 2),
    "top_left": (0, 0, 1 / 2, 1 / 2), "top_right": (1 / 2, 0, 1 / 2, 1 / 2),
    "bottom_left": (0, 1 / 2, 1 / 2, 1 / 2), "bottom_right": (1 / 2, 1 / 2, 1 / 2, 1 / 2),
    "left_third": (0, 0, 1 / 3, 1), "middle_third": (1 / 3, 0, 1 / 3, 1), "right_third": (2 / 3, 0, 1 / 3, 1),
    "left_two_thirds": (0, 0, 2 / 3, 1), "right_two_thirds": (1 / 3, 0, 2 / 3, 1),
    "centre": (.18, .1, .64, .8), "small": (.32, .25, .36, .5), "tall": (.3, 0, .4, 1), "full": (0, 0, 1, 1),
    "corner": (.72, .68, .27, .3),
}


def zone(name: str, work) -> tuple[int, int, int, int]:
    x, y, w, h = work
    fx, fy, fw, fh = ZONES[name]
    left, top = round(x + fx * w), round(y + fy * h)
    return left, top, round(x + (fx + fw) * w) - left, round(y + (fy + fh) * h) - top


def home(rect, screens) -> int:
    """Which screen a rectangle is mostly on."""
    x, y, w, h = rect
    cx, cy = x + w / 2, y + h / 2

    def away(s):
        a = s["work"]
        return max(a[0] - cx, 0, cx - a[0] - a[2]) ** 2 + max(a[1] - cy, 0, cy - a[1] - a[3]) ** 2
    return min(range(len(screens)), key=lambda i: away(screens[i]))


def beside(i: int, dx: int, dy: int, screens) -> int | None:
    """The screen next to number `i` that way."""
    a = screens[i]["full"]
    cx, cy = a[0] + a[2] / 2, a[1] + a[3] / 2
    best = None
    for j, s in enumerate(screens):
        b = s["full"]
        ox, oy = b[0] + b[2] / 2 - cx, b[1] + b[3] / 2 - cy
        along = ox * dx + oy * dy
        if j != i and along > 0 and along >= abs(ox * dy) + abs(oy * dx):
            if best is None or along < best[0]:
                best = (along, j)
    return None if best is None else best[1]


def moved_to(rect, a, b) -> tuple[int, int, int, int]:
    """The same place and share of the screen, on another screen."""
    x, y, w, h = rect
    fx, fy = b[2] / a[2], b[3] / a[3]
    w2, h2 = min(b[2], round(w * fx)), min(b[3], round(h * fy))
    x2, y2 = b[0] + (x - a[0]) * fx, b[1] + (y - a[1]) * fy
    return round(max(b[0], min(x2, b[0] + b[2] - w2))), round(max(b[1], min(y2, b[1] + b[3] - h2))), w2, h2


def landing(rect, vx: float, vy: float, screens) -> tuple[str, tuple | None]:
    """What letting go means: ("stay" | "glide" | "minimise" | "maximise" | "to", rectangle or None)."""
    i = home(rect, screens)
    x, y, w, h = rect
    wx, wy, ww, wh = screens[i]["work"]
    speed = math.hypot(vx, vy) / ww
    if speed < HARD:
        # let go while hanging well over an edge: the same as pushing it there
        if speed < HARD / 4:
            if y < wy - h * .12 and y < wy - 30:
                return "maximise", zone("full", screens[i]["work"])
            for side, over, d in (("left", wx - x, -1), ("right", x + w - wx - ww, 1)):
                if over > w * .3 and beside(i, d, 0, screens) is None:
                    return "to", zone(side, screens[i]["work"])
        return ("glide" if math.hypot(vx, vy) > 420 else "stay"), None
    way = round(math.degrees(math.atan2(-vy, vx)) / 45) % 8          # 0 right, 2 up, 4 left, 6 down
    if way == 2:
        up = beside(i, 0, -1, screens)
        return ("maximise", zone("full", screens[i]["work"])) if up is None else ("to", moved_to(rect, screens[i]["work"], screens[up]["work"]))
    if way == 6:
        down = beside(i, 0, 1, screens)
        return ("minimise", None) if down is None else ("to", moved_to(rect, screens[i]["work"], screens[down]["work"]))
    if way in (0, 4):
        d = 1 if way == 0 else -1
        there = beside(i, d, 0, screens)
        already = (x + w / 2 - wx) / ww > .6 if d > 0 else (x + w / 2 - wx) / ww < .4
        if there is not None and already:                             # thrown on from this side: over to the next screen
            return "to", moved_to(rect, screens[i]["work"], screens[there]["work"])
        return "to", zone("right" if d > 0 else "left", screens[i]["work"])
    return "to", zone({1: "top_right", 3: "top_left", 5: "bottom_left", 7: "bottom_right"}[way], screens[i]["work"])


def grid(n: int, work, gap: int = 10) -> list[tuple[int, int, int, int]]:
    """`n` places side by side, as square as the screen allows."""
    if n < 1:
        return []
    x, y, w, h = work
    cols = max(1, min(n, round(math.sqrt(n * w / h / 1.45))))
    rows = math.ceil(n / cols)
    out = []
    for r in range(rows):
        here = min(cols, n - r * cols)
        cw, ch = (w - gap * (here + 1)) / here, (h - gap * (rows + 1)) / rows
        out += [(round(x + gap + c * (cw + gap)), round(y + gap + r * (ch + gap)), round(cw), round(ch)) for c in range(here)]
    return out


def staircase(n: int, work) -> list[tuple[int, int, int, int]]:
    x, y, w, h = work
    step = min(46, round(h * .4 / max(1, n)))
    ww, hh = round(w * .6), round(h * .66)
    return [(x + 24 + i * step, y + 20 + i * step, ww, hh) for i in range(n)]


def ease(k: float) -> float:
    return 1 - (1 - max(0.0, min(1.0, k))) ** 3


# ── the thread ───────────────────────────────────────────────────────────────

class Desk:
    def __init__(self, driver, clock=time.monotonic, thread: bool = True):
        self.os, self.clock = driver, clock
        self._jobs: list = []
        self._lock = threading.RLock()
        self._work = threading.Event()
        self._thread = None
        self._threaded = thread
        self.preview = lambda rect: None            # where a carried window is about to land, or None
        self.said = lambda text: None               # something the user should know
        self.cursor = Cursor(self)
        self.wheel = Wheel(self)
        self.carrying: Carry | None = None

    def add(self, job) -> None:
        with self._lock:
            if job not in self._jobs:
                self._jobs.append(job)
            if self._threaded and self._thread is None:
                self._thread = threading.Thread(target=self._run, name="desk", daemon=True)
                self._thread.start()
        self._work.set()

    def drop(self, job) -> None:
        with self._lock:
            if job in self._jobs:
                self._jobs.remove(job)

    def step(self, dt: float) -> bool:
        """One round. True while there is more to do."""
        with self._lock:
            jobs = list(self._jobs)
        for j in jobs:
            try:
                going = j.step(dt, self.clock())
            except Exception as exc:                 # one window that will not move must not stop the rest
                print(f"[Desk] {type(j).__name__}: {type(exc).__name__}: {exc}")
                going = False
            if not going:
                self.drop(j)
        return bool(self._jobs)

    def _run(self) -> None:
        last = self.clock()
        while True:
            if not self._jobs:
                self._work.clear()
                if not self._jobs:
                    self._work.wait()
                last = self.clock() - 1 / HZ
            now = self.clock()
            self.step(min(.05, max(.001, now - last)))
            last = now
            time.sleep(max(0.0, 1 / HZ - (self.clock() - now)))

    # windows -----------------------------------------------------------------
    def carry(self, hwnd: int, lag: float = WINDOW_LAG) -> "Carry":
        """Take hold of a window."""
        self.let_go(throw=False)
        self.settle(hwnd)
        self.carrying = c = Carry(self, hwnd, lag)
        self.add(c)
        return c

    def let_go(self, throw: bool = True) -> str:
        c, self.carrying = self.carrying, None
        return c.let_go(throw) if c is not None else ""

    def settle(self, hwnd: int | None = None) -> None:
        """Stop whatever is still travelling (that window, or all of them)."""
        with self._lock:
            jobs = list(self._jobs)
        for j in jobs:
            if isinstance(j, Glide):
                j.drop(hwnd)
            elif isinstance(j, Carry) and j is not self.carrying and hwnd in (None, j.hwnd):
                self.drop(j)

    def send(self, places, took: float = LAND_S, then=None, remember: bool = True) -> "Glide | None":
        """Windows on their way to new places, all at once. `places`: [(window, rectangle)]."""
        places = [(h, r) for h, r in places if r is not None]
        if not places:
            return None
        if remember:
            self.os.remember([h for h, _r in places])
        for h, _r in places:
            self.settle(h)
        g = Glide(self, places, took, then)
        self.add(g)
        return g

    def place(self, hwnd: int, name: str) -> None:
        screens = self.os.screens()
        self.send([(hwnd, zone(name, screens[home(self.os.rect(hwnd), screens)]["work"]))])

    def close(self) -> None:
        """Nothing may stay held."""
        self.let_go(throw=False)
        self.cursor.release()
        self.wheel.stop()


class Cursor:
    """The mouse pointer following the hand. A real mouse that moves takes it back."""

    def __init__(self, desk: Desk):
        self.desk = desk
        self.x = self.y = self.tx = self.ty = 0.0
        self.sent: tuple[int, int] | None = None
        self._trail: deque = deque(maxlen=8)          # Windows may be a frame or two behind what it was told
        self.held: str | None = None
        self.yielded = -1e9
        self._odd = 0
        self._screens: list = []
        self._looked = -1e9

    def here(self) -> tuple[float, float]:
        """Start from where the pointer is now."""
        x, y = self.desk.os.where()
        self.x, self.y = self.tx, self.ty = float(x), float(y)
        self.sent, self._odd = None, 0
        self._trail.clear()
        return self.x, self.y

    @property
    def away(self) -> bool:
        return self.desk.clock() - self.yielded < YIELD_S

    def watch(self) -> None:
        """While the real mouse has the pointer: it keeps it for as long as it moves."""
        x, y = self.desk.os.where()
        if max(abs(x - self.x), abs(y - self.y)) > 2:
            self.yielded = self.desk.clock()
            self.here()

    def _inside(self, x: float, y: float) -> tuple[float, float]:
        now = self.desk.clock()
        if now - self._looked > 2:                    # a screen may be plugged in meanwhile
            self._screens, self._looked = [s["full"] for s in self.desk.os.screens()], now
        best = None
        for l, t, w, h in self._screens:
            px, py = min(max(x, l), l + w - 1), min(max(y, t), t + h - 1)
            d = (px - x) ** 2 + (py - y) ** 2
            if best is None or d < best[0]:
                best = (d, px, py)
        return (best[1], best[2]) if best else (x, y)

    def by(self, dx: float, dy: float) -> None:
        self.to(self.tx + dx, self.ty + dy)

    def to(self, x: float, y: float) -> None:
        self.tx, self.ty = self._inside(x, y)
        self.desk.add(self)

    def jump(self, x: float, y: float) -> None:
        """At once, not eased: before a button goes down it has to be there."""
        self.x, self.y = self.tx, self.ty = self._inside(x, y)
        self._send()

    def _send(self) -> None:
        at = (round(self.x), round(self.y))
        if at != self.sent:
            self.desk.os.pointer(*at)
            self.sent = at
            self._trail.append(at)

    def step(self, dt: float, now: float) -> bool:
        if self.sent is not None:
            got = self.desk.os.where()
            off = min(max(abs(got[0] - x), abs(got[1] - y)) for x, y in self._trail)
            self._odd = self._odd + 1 if off > 2 else 0
            if self._odd >= 3:                        # somebody has a hand on the real mouse
                self.yielded = now
                self.release()
                self.here()
                return False
            if self._odd:                             # do not pull against it while that is being made sure of
                return True
        k = 1 - math.exp(-dt / CURSOR_LAG)
        self.x += (self.tx - self.x) * k
        self.y += (self.ty - self.y) * k
        near = abs(self.tx - self.x) < .5 and abs(self.ty - self.y) < .5
        if near:
            self.x, self.y = self.tx, self.ty
        self._send()
        return not near

    def press(self, which: str = "left") -> None:
        if self.held is None:
            self.jump(self.tx, self.ty)
            self.held = which
            self.desk.os.button(which, True)

    def release(self) -> None:
        which, self.held = self.held, None
        if which is not None:
            if self.sent is not None and (round(self.tx), round(self.ty)) != self.sent and not self.away:
                self.jump(self.tx, self.ty)
            self.desk.os.button(which, False)

    def click(self, which: str = "left", times: int = 1) -> None:
        if self.held is None:
            self.jump(self.tx, self.ty)
            for _ in range(times):
                self.desk.os.button(which, True)
                self.desk.os.button(which, False)


class Wheel:
    """A page under the hand: it goes with it, and rolls on when flicked. In wheel units, 120 to a notch."""
    LAG, FRICTION, FINE, STOP = .045, 2.6, 12, 90.0

    def __init__(self, desk: Desk):
        self.desk = desk
        self.stop()

    def stop(self) -> None:
        self._due = [0.0, 0.0]
        self._left = [0.0, 0.0]
        self._v = [0.0, 0.0]
        self.touching = False

    def touch(self) -> None:
        self.stop()
        self.touching = True

    def by(self, dx: float, dy: float) -> None:
        self._due[0] += dx
        self._due[1] += dy
        self.desk.add(self)

    def lift(self) -> None:
        self.touching = False
        for i in (0, 1):
            now = self._due[i] / self.LAG
            v = max(now, self._v[i], key=abs)
            if abs(v) >= 700:                         # flicked: it rolls on as fast as it was going
                self._v[i], self._due[i] = v, 0.0
            else:
                self._v[i] = 0.0
        self.desk.add(self)

    def step(self, dt: float, now: float) -> bool:
        for i in (0, 1):
            if self.touching or self._due[i]:
                part = self._due[i] * (1 - math.exp(-dt / self.LAG))
                if abs(self._due[i]) < 1:
                    part = self._due[i]
                self._due[i] -= part
                if self.touching:
                    self._v[i] += (part / dt - self._v[i]) * (1 - math.exp(-dt / .05))
            else:
                part = self._v[i] * dt
                self._v[i] *= math.exp(-self.FRICTION * dt)
                if abs(self._v[i]) < self.STOP:
                    self._v[i] = 0.0
            self._left[i] += part
            if abs(self._left[i]) >= self.FINE:
                n = int(self._left[i])
                self._left[i] -= n
                self.desk.os.wheel(n, sideways=i == 0)
        return self.touching or any(self._due) or any(self._v)


class Carry:
    """One window in the hand."""

    def __init__(self, desk: Desk, hwnd: int, lag: float):
        self.desk, self.hwnd = desk, hwnd
        o = desk.os
        o.remember([hwnd])
        self.edge = o.edges(hwnd)
        x, y, w, h = o.rect(hwnd)
        if o.maximised(hwnd):                         # comes off the screen's edges first, under the pointer
            px, py = o.where()
            nw, nh = round(w * .62), round(h * .7)
            fx = min(max((px - x) / max(1, w), .05), .95)
            fy = min(max((py - y) / max(1, h), .02), .95)
            o.restore(hwnd)
            x, y, w, h = px - fx * nw, py - fy * nh, nw, nh
            self.edge = o.edges(hwnd)
            o.put(hwnd, x, y, w, h, self.edge)
        self.w, self.h = float(w), float(h)
        self.motion = Motion(x, y)
        self.motion.hold(x, y, lag)
        self._last = None
        self._sized = False
        self._over = ""

    def by(self, dx: float, dy: float) -> None:
        self.motion.drag(dx, dy, self.desk.clock())
        self.desk.add(self)

    def scale(self, ratio: float) -> None:
        if not self.desk.os.sizable(self.hwnd):
            return
        w, h = max(320.0, self.w * ratio), max(220.0, self.h * ratio)
        self.motion.shift((self.w - w) / 2, (self.h - h) / 2)
        self.w, self.h, self._sized = w, h, True
        self.desk.add(self)

    def grow(self, dw: float, dh: float) -> None:
        """Pull its bottom right corner."""
        if self.desk.os.sizable(self.hwnd):
            self.w, self.h, self._sized = max(320.0, self.w + dw), max(220.0, self.h + dh), True
            self.desk.add(self)

    @property
    def rect(self) -> tuple[float, float, float, float]:
        return self.motion.x, self.motion.y, self.w, self.h

    def step(self, dt: float, now: float) -> bool:
        m, o = self.motion, self.desk.os
        if not o.alive(self.hwnd):
            self.desk.preview(None)
            return False
        screens = o.screens() if m.mode == "free" else None
        if screens:
            areas = [(a[0], a[1], a[0] + a[2], a[1] + a[3]) for a in (s["work"] for s in screens)]
            m.step(dt, lambda x, y: keep_on_screens(x, y, self.w, self.h, areas, max(12.0, self.w * .04)))
        else:
            m.step(dt, lambda x, y: (x, y))
        at = (round(m.x), round(m.y), round(self.w), round(self.h))
        if at != self._last:
            if self._sized:
                o.put(self.hwnd, *at, edge=self.edge)
            else:
                o.put(self.hwnd, at[0], at[1], edge=self.edge)
            self._last = at
        if m.mode == "held":
            what, where = landing((m.tx, m.ty, self.w, self.h), 0, 0, o.screens())
            if what != self._over:                    # shown only while it hangs over an edge
                self._over = what
                self.desk.preview(where)
        return m.moving

    def let_go(self, throw: bool = True) -> str:
        """Returns what became of it: "stay", "glide", "to", "maximise" or "minimise"."""
        m, o = self.motion, self.desk.os
        t = self.desk.clock()
        m.let_go(t, throw)
        # A throw is judged from where the hand was, not from where the window has got to.
        what, where = landing((m.tx, m.ty, self.w, self.h), m.vx if m.mode == "free" else 0, m.vy if m.mode == "free" else 0, o.screens())
        if not throw and what != "stay":
            what, where = "stay", None
        if what in ("stay", "glide"):
            self.desk.preview(None)
            self.desk.add(self)
            return what
        self.desk.drop(self)
        if what == "minimise":
            self.desk.preview(None)
            o.minimise(self.hwnd)
            return what
        self.desk.preview(where)

        def there():
            self.desk.preview(None)
            if what == "maximise":
                o.maximise(self.hwnd)
        if not o.sizable(self.hwnd):
            where = (where[0], where[1], round(self.w), round(self.h))
        self.desk.send([(self.hwnd, where)], then=there, remember=False)
        return what


class Glide:
    """Windows on the way to their places."""

    def __init__(self, desk: Desk, places, took: float, then=None):
        self.desk, self.took, self.then, self.t = desk, took, then, 0.0
        self.moves = []
        o = desk.os
        for hwnd, to in places:
            if o.maximised(hwnd):
                at = o.rect(hwnd)
                o.restore(hwnd)
            else:
                at = o.rect(hwnd)
            self.moves.append((hwnd, at, tuple(to), o.edges(hwnd), o.sizable(hwnd)))

    def drop(self, hwnd: int | None) -> None:
        self.moves = [] if hwnd is None else [m for m in self.moves if m[0] != hwnd]

    def at(self, k: float, sure: bool = False) -> None:
        """Everything this far along (0 to 1)."""
        for hwnd, a, b, edge, sizes in self.moves:
            x, y, w, h = (a[i] + (b[i] - a[i]) * k for i in range(4))
            if sizes and (sure or (a[2], a[3]) != (b[2], b[3])):
                self.desk.os.put(hwnd, x, y, w, h, edge=edge)
            else:
                self.desk.os.put(hwnd, x, y, edge=edge)

    def step(self, dt: float, now: float) -> bool:
        self.t += dt
        k = self.t / self.took if self.took > 0 else 1.0
        self.at(ease(k), sure=k >= 1)
        if k < 1 and self.moves:
            return True
        if self.then is not None:
            self.then()
        return False


_desk: Desk | None = None


def get() -> Desk | None:
    """The one desk of this PC, made on first use. None where there is no driver (a Mac)."""
    global _desk
    if _desk is None:
        from core.win import IS_WIN
        if not IS_WIN:
            return None
        from core.win.hand_driver import Driver
        _desk = Desk(Driver())
    return _desk
