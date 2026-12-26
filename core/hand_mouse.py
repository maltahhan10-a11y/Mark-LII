"""A hand in the air as a mouse.

The knuckles steer, because they hardly move when the fingers pinch, so a click
lands on what was pointed at. The four fingers are the buttons, each against the thumb:

    index    left button: a pinch clicks, two pinches double-click, held it drags
    middle   right click
    ring     takes hold of the window under the pointer: carry it, throw it
    little   middle click (opens a link in a new tab, closes a tab)

Index and middle finger up, thumb tucked: the page under the pointer goes with the
hand, and rolls on when flicked. While a window is held, a pinch of the other hand
stretches it.

Slow movements are fine and fast ones reach far, like a good touchpad, so a small
button and the far corner of a 4K screen are both one easy movement. Nothing jumps:
a hand that comes back into view carries on from where the pointer is.
"""
from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass, field

ACROSS = 0.40                # share of the camera's width that crosses the screen, at a normal pace
FINE, FAST = 0.26, 1.35      # the pointer's gain for a creeping and for a sweeping hand
CREEP, SWEEP = 0.05, 0.85    # those hands' speeds, in camera widths a second
ENGAGE_MS = 110
LOST_MS = 260                # a hand missing for longer has gone
REWIND_MS = 85               # fingers start closing before they touch: the click belongs to where the hand was then
SLOP = 0.011                 # a pinch that moves less than this is a click
WINDOW_SLOP = 0.006
DOUBLE_MS, DOUBLE_NEAR = 520, 0.028
CLOSE, OPEN, CLEAR = 0.31, 0.50, 0.09      # a finger touches the thumb, has left it, and is plainly nearer than the next
SURE = 2                     # pictures in a row before the right button, a window or the middle button counts
MISSED = 2                   # pictures a pinch may be lost for
BOTH_MS = 90                 # with a second hand closing too, wait this long: it may be a pinch with both
GLITCH = 0.22                # no hand moves this far between two pictures
SCROLL_ARM = 3
SCROLL = 5200.0              # wheel units for one camera width
NAMES = ("Click", "Right click", "Window", "Middle click")
BUTTON = {0: "left", 3: "middle"}


@dataclass
class View:
    """One hand in one picture, as the engine read it."""
    x: float                         # knuckles, in camera widths, mirrored
    y: float
    near: tuple                      # thumb to each fingertip, over the hand's size
    arch: tuple                      # how far out each finger is
    pinched: bool = False            # the engine's own, well-tried reading of thumb and index
    usable: bool = True              # not at rest, not too far away
    raised: bool = True
    fist: bool = False
    scroll: bool = False             # two fingers up, thumb tucked
    dial: bool = False               # turning the volume
    both: bool = False               # half of a pinch with two hands


def smooth(x: float, lo: float, hi: float) -> float:
    k = max(0.0, min(1.0, (x - lo) / (hi - lo)))
    return k * k * (3 - 2 * k)


def touching(v: View) -> int | None:
    """Which finger meets the thumb: 0 index .. 3 little, or None."""
    order = sorted(range(4), key=lambda i: v.near[i])
    k = order[0]
    if k == 0 or v.near[k] > CLOSE:
        return 0 if v.pinched else None
    if v.near[order[1]] - v.near[k] < CLEAR:
        return 0 if v.pinched else None
    others = {1: (2, 3), 2: (0, 1), 3: (0, 1)}[k]
    if sum(v.arch[i] for i in others) / 2 - v.arch[k] < .10 or max(v.arch[i] for i in others) < 1.25:
        return 0 if v.pinched else None               # the whole hand is closing: a fist on its way
    return k


@dataclass
class State:
    """What the ring round the pointer shows."""
    what: str = "off"                # off, ready, point, click, right, window, middle, scroll, away
    near: float = 0.0                # how nearly the fingers touch, 0 to 1
    finger: int = 0


@dataclass
class _Track:
    x: float
    y: float
    t: float
    seen: float
    since: float
    path: deque = field(default_factory=lambda: deque(maxlen=8))       # (t, pointer x, pointer y)
    speed: float = 0.0


class HandMouse:
    """Fed every picture by the engine; moves things through a Desk."""

    def __init__(self, desk, on_state=None, on_press=None, allowed=lambda: True):
        self.desk, self.on_state, self.on_press = desk, on_state, on_press
        self.allowed, self._may, self._asked = allowed, True, -1e9     # not while the PC is locked
        self.on = False
        self.sensitivity = 1.0
        self.natural = True                           # the page goes with the hand
        self.state = State()
        self.hand: int | None = None                  # which of the engine's hands is steering
        self._t: _Track | None = None
        self._reset()

    def _reset(self) -> None:
        self._down: int | None = None                 # the finger holding something
        self._want, self._want_n, self._want_t = None, 0, 0.0
        self._miss = 0
        self._start = (0.0, 0.0)
        self._moved = False
        self._scrolling = 0
        self._last_click = (-1e9, 0.0, 0.0, 0.0, 0.0)
        self._stretch: float | None = None
        self._still_until = -1e9
        self._block = False                           # wait for an open hand
        self._fx = self._fy = None

    @property
    def busy(self) -> bool:
        """Is it holding, pressing or scrolling?"""
        return self._down is not None or self._scrolling >= SCROLL_ARM

    # ── on and off ───────────────────────────────────────────────────────────
    def set_on(self, on: bool) -> None:
        if on == self.on:
            return
        self.on = on
        if on:
            self._reset()
            self.desk.cursor.here()
            self._say("ready")
        else:
            self.drop()
            self._say("off")

    def drop(self, throw: bool = False) -> None:
        """Let go of everything. Safe to call at any time."""
        if self._down == 2:
            self.desk.let_go(throw)
        self.desk.cursor.release()
        if self._scrolling >= SCROLL_ARM:
            self.desk.wheel.lift()
        self._reset()
        self.hand = self._t = None

    def _say(self, what: str, near: float = 0.0, finger: int = 0) -> None:
        s = State(what, round(near * 12) / 12, finger)
        if s != self.state:
            self.state = s
            if self.on_state is not None:
                self.on_state(s)

    # ── every picture ────────────────────────────────────────────────────────
    def update(self, now: float, hands: dict[int, View]) -> int | None:
        """`now` in ms. Returns the hand that is steering, which then belongs to the mouse and drives nothing else."""
        if not self.on:
            return None
        if now - self._asked > 400:
            self._may, self._asked = self.allowed(), now
        if not self._may:
            if self._t is not None:
                self.drop()
                self._say("ready")
            return None
        i = self._mine(now, hands)
        if i is None:
            t = self._t
            flung = self._down == 2 and t is not None and t.speed > .8 and now - t.seen > 60
            if t is not None and (flung or now - t.seen > LOST_MS):
                self.drop(throw=True)                 # a fast throw often takes the hand out of the picture
                self._say("ready")
            return None
        v, t = hands[i], self._t
        self.hand = i
        cur = self.desk.cursor
        if cur.away:                                  # the real mouse is in use
            cur.watch()
            self._down, self._block = None, True
            self._scrolling = 0
            self._follow(t, v, now)
            self._say("away")
            return i
        if v.both:
            if self._down is not None:
                self._release(now, quiet=True)
            self._block = True
        dx, dy = self._follow(t, v, now)
        if now - t.since < ENGAGE_MS:
            return i
        other = next((h for j, h in hands.items() if j != i and h.usable), None)
        if self._down is None:
            self._free(v, other, dx, dy, now)
        else:
            self._holding(v, other, dx, dy, now)
        return i

    def _mine(self, now: float, hands: dict[int, View]) -> int | None:
        """The hand that is steering: the same one as before, wherever the tracker lists it now."""
        t = self._t
        if t is not None:
            near = [(math.hypot(h.x - t.x, h.y - t.y), i) for i, h in hands.items() if h.usable or self._down is not None]
            if near and min(near)[0] < GLITCH + (now - t.seen) / 1000 * .8:
                return min(near)[1]
            if near and now - t.seen > LOST_MS:
                self.drop(throw=True)
            return None
        ready = [(h.x, i) for i, h in hands.items() if h.usable and h.raised and not h.fist and not h.dial]
        if not ready:
            return None
        i = max(ready)[1]                             # two at once: the right hand
        h = hands[i]
        self._t = _Track(h.x, h.y, now, now, now)
        from core.one_euro import OneEuro
        self._fx, self._fy = OneEuro(1.6, 14.0), OneEuro(1.6, 14.0)
        self._fx(h.x, now / 1000), self._fy(h.y, now / 1000)
        self.desk.cursor.here()
        return i

    def _follow(self, t: _Track, v: View, now: float) -> tuple[float, float]:
        """How far the hand has gone since the last picture, steadied."""
        gap = now - t.seen
        jump = math.hypot(v.x - t.x, v.y - t.y) > GLITCH or gap > 150
        t.seen = now
        if jump:                                      # it was away for a moment, or the tracker slipped: no leap
            self._fx.reset(), self._fy.reset()
        x, y = self._fx(v.x, now / 1000), self._fy(v.y, now / 1000)
        if jump:
            t.x, t.y, t.t = x, y, now
            return 0.0, 0.0
        dt = max(.004, (now - t.t) / 1000)
        dx, dy = x - t.x, y - t.y
        t.x, t.y, t.t = x, y, now
        t.speed += (math.hypot(dx, dy) / dt - t.speed) * .5
        return dx, dy

    def _pixels(self, dx: float, dy: float, v: View) -> tuple[float, float]:
        """Hand to pointer: slow is fine, fast is far, and the last stretch before the picture's edge is longer."""
        t = self._t
        width = self.desk.os.screens()[0]["full"][2]
        g = width / ACROSS * self.sensitivity * (FINE + (FAST - FINE) * smooth(t.speed, CREEP, SWEEP))

        def out(at: float, d: float, lo: float, hi: float) -> float:
            past = smooth(at, hi, hi + .15) if d > 0 else smooth(-at, -lo, -lo + .15)
            return 1 + 1.4 * past
        return dx * g * out(v.x, dx, .2, .8), dy * g * out(v.y, dy, .14, .42)

    # ── nothing held ─────────────────────────────────────────────────────────
    def _free(self, v: View, other: View | None, dx: float, dy: float, now: float) -> None:
        cur, t = self.desk.cursor, self._t
        k = touching(v)
        if self._block:
            self._block = v.both or k is not None or min(v.near) < CLOSE + .06
            k = None
        if v.dial or v.fist:                          # the volume, or the microphone: the pointer waits
            self._want = None
            self._say("point")
            return
        # scrolling
        if v.scroll and k is None:
            self._scrolling += 1
            if self._scrolling == SCROLL_ARM:
                self.desk.wheel.touch()
            if self._scrolling >= SCROLL_ARM:
                sign = 1 if self.natural else -1
                self.desk.wheel.by(-dx * SCROLL * sign, dy * SCROLL * sign)
                self._say("scroll")
            return
        if self._scrolling:
            if self._scrolling >= SCROLL_ARM:
                self.desk.wheel.lift()
                self._still_until = now + 140         # the end of a flick is not a movement of the pointer
            self._scrolling = 0
        if now < self._still_until:
            dx = dy = 0.0
        if k is None:
            self._want = None
            t.path.append((now, cur.tx, cur.ty))
            px, py = self._pixels(dx, dy, v)
            if px or py:
                cur.by(px, py)
            i = min(range(4), key=lambda j: v.near[j])
            self._say("point", 1 - smooth(v.near[i], CLOSE, .75), i)
            return
        # a finger has met the thumb
        if k != self._want:
            self._want, self._want_n, self._want_t = k, 0, now
        self._want_n += 1
        if k != 0 and self._want_n < SURE:
            return
        if k == 0 and other is not None and min(other.near) < .6 and now - self._want_t < BOTH_MS:
            return
        self._press(k, v, now)

    def _aim(self, now: float) -> tuple[float, float]:
        """Where the pointer was just before the fingers began to close."""
        cur, t = self.desk.cursor, self._t
        if t.speed > .35 or not t.path:
            return cur.tx, cur.ty
        old = next(((x, y) for at, x, y in t.path if now - at <= REWIND_MS + 34), (cur.tx, cur.ty))
        width = self.desk.os.screens()[0]["full"][2]
        return old if math.hypot(old[0] - cur.tx, old[1] - cur.ty) < width * .03 else (cur.tx, cur.ty)

    def _press(self, k: int, v: View, now: float) -> None:
        cur, t = self.desk.cursor, self._t
        x, y = self._aim(now)
        at, lx, ly, hx, hy = self._last_click
        if k == 0 and now - at < DOUBLE_MS and math.hypot(t.x - hx, t.y - hy) < DOUBLE_NEAR:
            x, y = lx, ly                             # a double click has to land twice on the same spot
        cur.jump(x, y)
        self._want, self._miss, self._moved = None, 0, False
        self._start = (t.x, t.y)
        if self.on_press is not None:
            self.on_press(k, round(x), round(y))
        if k == 1:
            self._down = 1
            cur.click("right")
        elif k == 2:
            hwnd = self.desk.os.under(round(x), round(y))
            self._down = 2
            if hwnd is not None:
                self.desk.carry(hwnd)
                self.desk.os.focus(hwnd)
        else:
            self._down = k
            cur.press(BUTTON[k])
        self._say(("click", "right", "window", "middle")[k], 1.0, k)

    # ── something held ───────────────────────────────────────────────────────
    def _holding(self, v: View, other: View | None, dx: float, dy: float, now: float) -> None:
        k, cur, t = self._down, self.desk.cursor, self._t
        held = (v.pinched or v.near[0] < CLOSE) if k == 0 else v.near[k] < OPEN
        self._miss = 0 if held else self._miss + 1
        if self._miss >= MISSED or (self._miss and not v.usable):
            self._release(now)
            return
        if self._miss:                                # opening fingers drag the hand along: not part of the movement
            return
        if not self._moved:
            if math.hypot(t.x - self._start[0], t.y - self._start[1]) < (WINDOW_SLOP if k == 2 else SLOP):
                return
            self._moved = True
        px, py = self._pixels(dx, dy, v)
        if k == 2:
            c = self.desk.carrying
            if c is not None:
                was = cur.tx, cur.ty
                cur.by(px, py)
                c.by(cur.tx - was[0], cur.ty - was[1])
                self._pull(c, other)
            return
        if k != 1:
            cur.by(px, py)

    def _pull(self, c, other: View | None) -> None:
        if other is None or not other.pinched:
            self._stretch = None
            return
        apart = math.hypot(other.x - self._t.x, other.y - self._t.y)
        if self._stretch and apart > .05:
            c.scale(max(.8, min(1.25, apart / self._stretch)))
        self._stretch = max(.05, apart)

    def _release(self, now: float, quiet: bool = False) -> None:
        k, self._down = self._down, None
        cur, t = self.desk.cursor, self._t
        if k == 2:
            self.desk.let_go(throw=not quiet)
        else:
            cur.release()
            if k == 0 and not self._moved:
                again = now - self._last_click[0] < DOUBLE_MS
                self._last_click = (-1e9 if again else now, cur.tx, cur.ty, t.x, t.y)
        self._stretch = None
        t.path.clear()
        self._say("point")
