"""What a held sign can do for as long as it is held: things that follow the hand.

Each class is one of them: `start(at)`, `move(at)`, `end()`, with `at` the hand's
place in camera widths. They run on the camera's thread, so none of them waits for
anything; what is slow (the volume, looking up a tab) goes to a helper thread that
only ever does the newest thing it was told.
"""
from __future__ import annotations

import math
import threading
import time

from core import desk as D
from core.one_euro import OneEuro

ACROSS = 0.42                # share of the camera's width that crosses the screen


class Newest:
    """Runs `fn(value)` elsewhere, for the latest value only."""

    def __init__(self, fn):
        self.fn, self._v, self._go, self._stop = fn, None, threading.Event(), False
        threading.Thread(target=self._run, daemon=True, name="newest").start()

    def __call__(self, v) -> None:
        self._v = v
        self._go.set()

    def close(self) -> None:
        self._stop = True
        self._go.set()

    def _run(self) -> None:
        last = None
        while True:
            self._go.wait()
            self._go.clear()
            v = self._v
            if v is not None and v != last:
                try:
                    self.fn(v)
                except Exception as exc:
                    print(f"[Gestures] {type(exc).__name__}: {exc}")
                last = v
            if self._stop and self._v == last:
                return


class Live:
    """`c.desk` moves things, `c.ui(name, value)` reaches the orb and the screen effects, `c.say(text)` shows a word."""

    def __init__(self, c):
        self.c, self.desk, self.os = c, c.desk, c.desk.os
        self._f = OneEuro(1.6, 12.0), OneEuro(1.6, 12.0)
        self.x0 = self.y0 = self.x = self.y = 0.0

    def begin(self, at) -> None:
        t = time.monotonic()
        self.x0, self.y0 = self.x, self.y = self._f[0](at[0], t), self._f[1](at[1], t)
        self.start()

    def follow(self, at) -> None:
        t = time.monotonic()
        x, y = self._f[0](at[0], t), self._f[1](at[1], t)
        dx, dy, self.x, self.y = x - self.x, y - self.y, x, y
        self.move(dx, dy)

    def width(self) -> float:
        return self.os.screens()[0]["full"][2] / ACROSS

    def start(self): ...
    def move(self, dx, dy): ...
    def end(self): ...


# ── windows ──────────────────────────────────────────────────────────────────

class CarryWindow(Live):
    def start(self):
        hwnd = self.os.front()
        self.carry = self.desk.carry(hwnd) if hwnd else None

    def move(self, dx, dy):
        if self.carry is not None:
            self.carry.by(dx * self.width(), dy * self.width())

    def end(self):
        if self.carry is not None and self.desk.carrying is self.carry:
            self.desk.let_go()


class StretchWindow(CarryWindow):
    def move(self, dx, dy):
        if self.carry is not None:
            self.carry.grow(dx * self.width(), dy * self.width())

    def end(self):
        if self.carry is not None and self.desk.carrying is self.carry:
            self.desk.let_go(throw=False)


class FadeWindow(Live):
    def start(self):
        self.hwnd = self.os.front()
        self.at = self.os.opacity(self.hwnd) if self.hwnd else 1.0

    def move(self, dx, dy):
        if self.hwnd:
            self.at = max(.2, min(1.0, self.at - dy * 3))
            self.os.set_opacity(self.hwnd, self.at)


class SpreadWindows(Live):
    """Lift the hand and every window slides apart until all are in view; lower it and they slide back."""

    def start(self):
        self.k = self.shown = 0.0
        self.glide = None
        open_ = self.os.open_windows()
        if len(open_) > 1:
            screens = self.os.screens()
            by: dict[int, list] = {}
            for h in open_:
                by.setdefault(D.home(self.os.rect(h), screens), []).append(h)
            places = [p for i, hs in by.items() for p in zip(hs, D.grid(len(hs), screens[i]["work"]))]
            self.os.remember(open_)
            self.glide = D.Glide(self.desk, places, 1.0)
            self.desk.add(self)

    def move(self, dx, dy):
        self.k = max(0.0, min(1.0, (self.y0 - self.y) / .16))
        if self.glide is not None:
            self.desk.add(self)

    def step(self, dt, now):                          # as one of the desk's jobs
        self.shown += (self.k - self.shown) * (1 - math.exp(-dt / .06))
        near = abs(self.k - self.shown) < .003
        self.shown = self.k if near else self.shown
        self.glide.at(D.ease(self.shown), sure=near and self.k in (0.0, 1.0))
        return not near

    def end(self):
        if self.glide is not None:
            self.k = 1.0 if self.k > .5 else 0.0
            self.desk.add(self)


class Steps(Live):
    """A key (or anything else) for every so much travel."""

    def __init__(self, c, less, more, every: float = .045, upright: bool = False):
        super().__init__(c)
        self.less, self.more, self.every, self.upright = less, more, every, upright
        self.owed = 0.0

    def move(self, dx, dy):
        self.owed += -dy if self.upright else dx
        while abs(self.owed) >= self.every:
            up = self.owed > 0
            self.owed -= self.every if up else -self.every
            do = self.more if up else self.less
            self.os.tap(*do) if isinstance(do, tuple) else do()


class Switcher(Live):
    """The Alt+Tab list stays open while the sign is held; letting go picks."""

    def start(self):
        self.owed = 0.0
        self.os.hold(("alt",), True)
        self.os.tap("tab")

    def move(self, dx, dy):
        self.owed += dx
        while abs(self.owed) >= .05:
            self.os.tap("right" if self.owed > 0 else "left")
            self.owed -= math.copysign(.05, self.owed)

    def end(self):
        self.os.hold(("alt",), False)


class CarryTab(Live):
    """Takes the open tab by its handle with the real mouse, so the browser itself shows it moving, tears it off
    into its own window, or drops it into another one."""

    def start(self):
        self.on, self.over, self.owed = False, False, [0.0, 0.0]
        hwnd = self.os.front()
        threading.Thread(target=self._take, args=(hwnd,), daemon=True, name="tab").start()

    def _take(self, hwnd):
        r = self.os.tab(hwnd) if hwnd else None
        if self.over:
            return
        if r is None:
            self.c.say("no tab here")
            return
        cur = self.desk.cursor
        cur.here()
        cur.jump(r[0] + min(60, r[2] / 2), r[1] + r[3] / 2)
        time.sleep(.02)
        cur.press("left")
        cur.by(14, 0)                                 # past the point where a press becomes a drag
        self.on = True
        if self.over:                                 # let go while it was being taken
            self._drop()

    def move(self, dx, dy):
        self.owed[0] += dx * self.width()
        self.owed[1] += dy * self.width()
        if self.on:
            self.desk.cursor.by(*self.owed)
            self.owed = [0.0, 0.0]

    def _drop(self):
        self.on = False
        self.desk.cursor.release()

    def end(self):
        self.over = True
        if self.on:
            self._drop()


# ── the page, the text, the pointer ──────────────────────────────────────────

class ScrollPage(Live):
    def start(self):
        self.desk.wheel.touch()

    def move(self, dx, dy):
        self.desk.wheel.by(-dx * 5200, dy * 5200)

    def end(self):
        self.desk.wheel.lift()


class ZoomPage(Live):
    def start(self):
        self.owed = 0.0

    def move(self, dx, dy):
        self.owed -= dy
        while abs(self.owed) >= .035:
            up = self.owed > 0
            self.owed -= math.copysign(.035, self.owed)
            self.os.hold(("ctrl",), True)
            self.os.wheel(120 if up else -120)
            self.os.hold(("ctrl",), False)


class TextCursor(Live):
    def __init__(self, c, select: bool = False):
        super().__init__(c)
        self.select, self.owed = select, [0.0, 0.0]

    def move(self, dx, dy):
        self.owed[0] += dx
        self.owed[1] += dy
        extra = ("shift",) if self.select else ()
        for i, every, less, more in ((0, .012, "left", "right"), (1, .03, "up", "down")):
            while abs(self.owed[i]) >= every:
                self.os.tap(*extra, more if self.owed[i] > 0 else less)
                self.owed[i] -= math.copysign(every, self.owed[i])


class Pointer(Live):
    """The mouse pointer, while the sign is held. Fine: a third of the speed. Holding: with the button down."""

    def __init__(self, c, gain: float = 1.0, button: str = ""):
        super().__init__(c)
        self.gain, self.button = gain, button

    def start(self):
        self.desk.cursor.here()
        if self.button:
            self.desk.cursor.press(self.button)

    def move(self, dx, dy):
        self.desk.cursor.by(dx * self.width() * self.gain, dy * self.width() * self.gain)

    def end(self):
        if self.button:
            self.desk.cursor.release()


# ── levels ───────────────────────────────────────────────────────────────────

class Level(Live):
    """A number from 0 to 100 that goes up and down with the hand."""

    def __init__(self, c, name: str, get, put):
        super().__init__(c)
        self.name, self.get, self.put = name, get, put

    def start(self):
        self.at, self.over = None, False

        def look():
            try:
                self.at = float(self.get() or 0)
            except Exception:
                self.c.say(f"{self.name.lower()} cannot be changed here")
        threading.Thread(target=look, daemon=True).start()
        self.to = Newest(self.put)

    def move(self, dx, dy):
        if self.at is None:
            return
        self.at = max(0.0, min(100.0, self.at - dy * 260))
        self.to(round(self.at))
        self.c.ui("level", (self.name, round(self.at)))

    def end(self):
        self.to.close()


# ── the screen and the orb ───────────────────────────────────────────────────

class Effect(Live):
    """A light, a pen or a lens on the screen that goes where the hand goes."""

    def __init__(self, c, name: str):
        super().__init__(c)
        self.name = name

    def start(self):
        self.px, self.py = self.os.where()
        self.c.ui("effect", (self.name, "start", self.px, self.py))

    def move(self, dx, dy):
        l, t, w, h = self.os.screens()[D.home((self.px, self.py, 0, 0), self.os.screens())]["full"]
        self.px += dx * self.width()
        self.py += dy * self.width()
        if len(self.os.screens()) == 1:
            self.px, self.py = max(l, min(l + w - 1, self.px)), max(t, min(t + h - 1, self.py))
        self.c.ui("effect", (self.name, "move", self.px, self.py))

    def end(self):
        self.c.ui("effect", (self.name, "end", self.px, self.py))


class Orb(Live):
    def __init__(self, c, how: str):
        super().__init__(c)
        self.how = how

    def start(self):
        if self.how == "carry":
            self.c.ui("orb_grip", True)

    def move(self, dx, dy):
        if self.how == "carry":
            self.c.ui("orb_move", (dx * self.width(), dy * self.width(), time.monotonic()))
        elif self.how == "turn":
            self.c.ui("orb_turn", dx * 9)
        else:
            self.c.ui("orb_size", math.exp(-dy * 4))

    def end(self):
        if self.how == "carry":
            self.c.ui("orb_grip", False)


# ── motion for its own sake ──────────────────────────────────────────────────

class Dance:
    """Every open window goes for a short trip and comes back to where it was: `path(i, n, k) -> (dx, dy)`, in screen heights."""

    def __init__(self, desk, hwnds, path, took: float = 1.4):
        self.desk, self.path, self.took, self.t = desk, path, took, 0.0
        self.own = [(h, desk.os.rect(h), desk.os.edges(h)) for h in hwnds if not desk.os.maximised(h)]
        self.tall = desk.os.screens()[0]["work"][3]

    def step(self, dt, now):
        self.t += dt
        k = min(1.0, self.t / self.took)
        for i, (h, r, e) in enumerate(self.own):
            dx, dy = (0, 0) if k >= 1 else self.path(i, len(self.own), k)
            self.desk.os.put(h, r[0] + dx * self.tall, r[1] + dy * self.tall, edge=e)
        return k < 1 and bool(self.own)


class Fall:
    """Windows drop, bounce on the bottom of the screen and lie there."""

    def __init__(self, desk, hwnds):
        self.desk, o = desk, desk.os
        o.remember(hwnds)
        screens = o.screens()
        self.own = []
        for i, h in enumerate(hwnds):
            if not o.maximised(h):
                r = o.rect(h)
                a = screens[D.home(r, screens)]["work"]
                self.own.append([h, r, o.edges(h), float(r[1]), 0.0, a[1] + a[3] - min(r[3], a[3] * .5), i * .06, False])

    def step(self, dt, now):
        going = False
        for w in self.own:
            h, r, e, y, v, floor, wait, rest = w
            if rest:
                continue
            going = True
            if wait > 0:
                w[6] -= dt
                continue
            v += 5200 * dt
            y += v * dt
            if y >= floor:
                y, v = floor, -v * .42
                if abs(v) < 160:
                    w[7] = True
            w[3], w[4] = y, v
            self.desk.os.put(h, r[0], y, edge=e)
        return going


def orbit(i, n, k):
    a = 2 * math.pi * D.ease(k)
    return math.sin(a) * .22, (1 - math.cos(a)) * .14


def ripple(i, n, k):
    a = max(0.0, min(1.0, k * 1.6 - i * .6 / max(1, n)))
    return 0.0, -math.sin(a * math.pi) * .09


def shiver(i, n, k):
    return math.sin(k * 44) * .012 * (1 - k), 0.0
