"""What the hand shows on the screen: the ring round the pointer, where a window will land, and light.

All of it is drawn in windows that let every click through and never take the
keyboard. They exist only while there is something to show, and draw only the part
that changed: a 4K picture sixty times a second would cost more than the camera does.
"""
from __future__ import annotations

import math
import time
from collections import deque

from PyQt6.QtCore import QPointF, QRect, QRectF, Qt, QTimer
from PyQt6.QtGui import QColor, QPainter, QPainterPath, QPen, QRadialGradient, QRegion
from PyQt6.QtWidgets import QApplication, QWidget

import theme

RING = 72


def _colour(alpha: int = 255, token: str = "PRI") -> QColor:
    c = QColor(getattr(theme.C, token))
    c.setAlpha(alpha)
    return c


def screen_at(x: float, y: float):
    """The screen a pixel is on. Qt keeps each screen's corner in real pixels and divides only its size."""
    screens = QApplication.screens()
    for s in screens:
        g, d = s.geometry(), s.devicePixelRatio()
        if g.x() <= x < g.x() + g.width() * d and g.y() <= y < g.y() + g.height() * d:
            return s
    return QApplication.primaryScreen()


def local(s, x: float, y: float) -> tuple[float, float]:
    """A real pixel, in the units of a window that fills screen `s`."""
    g, d = s.geometry(), s.devicePixelRatio()
    return (x - g.x()) / d, (y - g.y()) / d


class _Glass(QWidget):
    def __init__(self):
        super().__init__(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.Tool
                         | Qt.WindowType.WindowTransparentForInput | Qt.WindowType.NoDropShadowWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)


class Ring(_Glass):
    """Round the pointer while the hand is the mouse. It closes as the fingers do, so a click can be felt coming."""

    def __init__(self, where):
        super().__init__()
        self.where = where
        self.setFixedSize(RING, RING)
        self.what, self.near, self.finger = "off", 0.0, 0
        self._r, self._fill = 21.0, 0.0
        self._t = QTimer(self)
        self._t.setTimerType(Qt.TimerType.PreciseTimer)
        self._t.timeout.connect(self._tick)

    def set_state(self, s) -> None:
        self.what, self.near, self.finger = s.what, s.near, s.finger
        if s.what in ("off", "ready", "away"):
            self._t.stop()
            self.hide()
        elif not self._t.isActive():
            self._tick()
            self.show()
            self._t.start(8)

    def _tick(self) -> None:
        x, y = self.where()
        s = screen_at(x, y)
        lx, ly = local(s, x, y)
        at = (round(s.geometry().x() + lx - RING / 2), round(s.geometry().y() + ly - RING / 2))
        if (self.x(), self.y()) != at:
            self.move(*at)
        held = self.what in ("click", "right", "window", "middle")
        want_r, want_f = (11.0 if held else 21.0 - 9.0 * self.near), 1.0 if held else 0.0
        r, f = self._r + (want_r - self._r) * .35, self._fill + (want_f - self._fill) * .4
        if abs(r - self._r) > .05 or abs(f - self._fill) > .01 or self.what != getattr(self, "_drawn", ""):
            self._r, self._fill, self._drawn = r, f, self.what
            self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        try:
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            c = QPointF(RING / 2, RING / 2)
            token = "ACC" if self.what == "right" else "PRI"
            if self._fill > .02:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(_colour(int(70 * self._fill), token))
                p.drawEllipse(c, self._r, self._r)
            p.setBrush(Qt.BrushStyle.NoBrush)
            box = QRectF(c.x() - self._r, c.y() - self._r, 2 * self._r, 2 * self._r)
            for colour, wide in ((QColor(0, 0, 0, 110), 3.6), (_colour(235, token), 1.7)):       # dark edge: it has to be seen on white too
                p.setPen(QPen(colour, wide, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                if self.what == "scroll":
                    for d in (-1, 1):
                        y = c.y() + d * 15
                        p.drawPolyline([QPointF(c.x() - 6, y - d * 5), QPointF(c.x(), y), QPointF(c.x() + 6, y - d * 5)])
                elif self.what == "window":
                    for sx in (-1, 1):
                        for sy in (-1, 1):
                            q = QPointF(c.x() + sx * 15, c.y() + sy * 15)
                            p.drawPolyline([QPointF(q.x() - sx * 6, q.y()), q, QPointF(q.x(), q.y() - sy * 6)])
                else:
                    for k in range(3):                # three arcs, like the reactor's
                        p.drawArc(box, int((k * 120 + 100) * 16), 92 * 16)
        finally:
            p.end()


class Light(_Glass):
    """One screen's worth of effects."""
    ONCE = {"pulse": 1.1, "scan": 1.0, "ripple": .75, "flash": .3}

    def __init__(self, focus_rect=lambda: None):
        super().__init__()
        self.focus_rect = focus_rect                  # where the window in front is, for "focus"
        self._s = None
        self._zone: QRectF | None = None
        self._zone_a = 0.0
        self._once: list = []                         # [name, began, x, y]
        self._follow: dict[str, tuple[float, float]] = {}
        self._size: dict[str, float] = {}
        self._trail: deque = deque()
        self._ink: list[list[QPointF]] = []
        self._ink_over = 0.0
        self._focus, self._hole = False, None
        self._was = QRegion()
        self._t = QTimer(self)
        self._t.setTimerType(Qt.TimerType.PreciseTimer)
        self._t.timeout.connect(self._tick)

    # what may be asked for
    def preview(self, rect) -> None:
        """Where a window is about to land: (left, top, width, height) in real pixels, or None."""
        if rect is None:
            self._zone_on = False
        else:
            self._on(rect[0] + rect[2] / 2, rect[1] + rect[3] / 2)
            x, y = local(self._s, rect[0], rect[1])
            d = self._s.devicePixelRatio()
            self._zone, self._zone_on = QRectF(x + 5, y + 5, rect[2] / d - 10, rect[3] / d - 10), True
        self._go()

    def effect(self, name: str, phase: str, x: float, y: float) -> None:
        if phase == "once":
            if name in ("pulse", "scan", "flash"):
                g = (screen_at(x, y) if name == "flash" else QApplication.primaryScreen()).geometry()
                x, y = g.x() + 1, g.y() + 1
            self._on(x, y)
            self._once.append([name, time.monotonic(), *local(self._s, x, y)])
        elif name == "focus":
            self._focus = not self._focus
            self._on(*self._middle())
        elif phase == "end":
            self._follow.pop(name, None)
            if name == "draw" and self._ink:
                self._ink_over = time.monotonic()
        else:
            if phase == "start" and not self.busy:
                self._on(x, y)
            at = local(self._s or QApplication.primaryScreen(), x, y)
            self._follow[name] = at
            now = time.monotonic()
            if name == "laser":
                self._trail.append((now, *at))
            elif name == "draw":
                if phase == "start":
                    self._ink.append([])
                    self._ink_over = 0.0
                self._ink[-1].append(QPointF(*at)) if self._ink else None
        self._go()

    def wipe(self) -> None:
        self._ink.clear()
        self._go()

    @property
    def busy(self) -> bool:
        return bool(self._follow or self._once or self._trail or self._ink or self._focus or self._zone_a > .01)

    _zone_on = False

    def _middle(self):
        r = self.focus_rect()
        return (r[0] + r[2] / 2, r[1] + r[3] / 2) if r else (0, 0)

    def _on(self, x, y) -> None:
        s = screen_at(x, y)
        if s is not self._s or self.geometry() != s.geometry():
            self._s = s
            self.setGeometry(s.geometry())

    def _go(self) -> None:
        if not self.isVisible():
            self._was = QRegion()
            self.show()
            self.raise_()
        if not self._t.isActive():
            self._t.start(15)

    def _tick(self) -> None:
        now = time.monotonic()
        self._zone_a += ((1.0 if self._zone_on else 0.0) - self._zone_a) * .3
        self._once = [o for o in self._once if now - o[1] < self.ONCE.get(o[0], 1.0)]
        while self._trail and now - self._trail[0][0] > .42:
            self._trail.popleft()
        if self._ink_over and now - self._ink_over > 8:                 # a drawing stays for a while, then goes
            self._ink.clear()
            self._ink_over = 0.0
        if self._focus:
            r = self.focus_rect()
            if r is not None and self._s is not None:
                d = self._s.devicePixelRatio()
                self._hole = QRectF(*local(self._s, r[0], r[1]), r[2] / d, r[3] / d)
        if not self.busy and not self._zone_on:
            self._t.stop()
            self.hide()
            return
        area = self._touched(now)
        self.update(area.united(self._was))
        self._was = area
        want = 60 if self._focus and not (self._follow or self._once) else 15
        if self._t.interval() != want:
            self._t.setInterval(want)

    def _touched(self, now: float) -> QRegion:
        """The part of the screen that differs from an empty one now."""
        if self._focus or "spotlight" in self._follow or any(o[0] != "ripple" for o in self._once):
            return QRegion(self.rect())
        r = QRegion()
        if self._zone is not None and (self._zone_a > .01 or self._zone_on):
            r = r.united(self._zone.adjusted(-4, -4, 4, 4).toAlignedRect())
        for _n, _t, x, y in self._once:
            r = r.united(QRect(int(x) - 130, int(y) - 130, 260, 260))
        pts = [(x, y) for _t, x, y in self._trail] + [self._follow[k] for k in ("laser", "draw") if k in self._follow]
        for line in self._ink:
            pts += [(q.x(), q.y()) for q in line]
        if pts:
            xs, ys = [q[0] for q in pts], [q[1] for q in pts]
            r = r.united(QRect(int(min(xs)) - 24, int(min(ys)) - 24, int(max(xs) - min(xs)) + 48, int(max(ys) - min(ys)) + 48))
        return r

    def paintEvent(self, _):
        p = QPainter(self)
        try:
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            self._paint(p, time.monotonic())
        finally:
            p.end()

    def _paint(self, p: QPainter, now: float) -> None:
        w, h = self.width(), self.height()
        if self._focus and self._hole is not None:
            path = QPainterPath()
            path.addRect(QRectF(self.rect()))
            hole = QPainterPath()
            hole.addRoundedRect(self._hole, 8, 8)
            p.fillPath(path.subtracted(hole), QColor(0, 0, 0, 165))
        if "spotlight" in self._follow:
            x, y = self._follow["spotlight"]
            r = h * .2
            path = QPainterPath()
            path.addRect(QRectF(self.rect()))
            hole = QPainterPath()
            hole.addEllipse(QPointF(x, y), r, r)
            p.fillPath(path.subtracted(hole), QColor(0, 0, 0, 170))
            p.setPen(QPen(_colour(200), 1.6))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(QPointF(x, y), r, r)
        if self._zone is not None and self._zone_a > .01:
            p.setPen(QPen(_colour(int(230 * self._zone_a)), 1.8))
            p.setBrush(_colour(int(34 * self._zone_a)))
            p.drawRoundedRect(self._zone, 9, 9)
        for name, began, x, y in self._once:
            k = min(1.0, (now - began) / self.ONCE.get(name, 1.0))
            e = 1 - (1 - k) ** 3
            p.setBrush(Qt.BrushStyle.NoBrush)
            if name == "ripple":
                for lag in (0, .22):
                    q = max(0.0, e - lag)
                    p.setPen(QPen(_colour(int(230 * (1 - k))), 2.2))
                    p.drawEllipse(QPointF(x, y), 8 + 104 * q, 8 + 104 * q)
            elif name == "pulse":
                r = math.hypot(w, h) * .56 * e
                g = QRadialGradient(QPointF(w / 2, h / 2), max(1.0, r))
                g.setColorAt(max(0.0, 1 - 90 / max(91.0, r)), _colour(0))
                g.setColorAt(.985, _colour(int(120 * (1 - k))))
                g.setColorAt(1.0, _colour(0))
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(g)
                p.drawEllipse(QPointF(w / 2, h / 2), r, r)
            elif name == "scan":
                at = h * e
                p.fillRect(QRectF(0, at - 70, w, 70), _colour(int(20 * (1 - k * .6))))
                p.fillRect(QRectF(0, at - 1.2, w, 2.4), _colour(int(220 * (1 - k * .6))))
            elif name == "flash":
                p.fillRect(self.rect(), QColor(255, 255, 255, int(90 * (1 - k))))
        for line in self._ink:
            if len(line) > 1:
                fade = 1.0 if not self._ink_over else max(0.0, min(1.0, 8 - (now - self._ink_over)))
                path = QPainterPath(line[0])
                for a, b in zip(line[1:], line[2:]):
                    path.quadTo(a, (a + b) / 2)
                path.lineTo(line[-1])
                for c, t in ((QColor(0, 0, 0, int(90 * fade)), 7.5), (_colour(int(245 * fade)), 4.2)):
                    p.setPen(QPen(c, t, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
                    p.drawPath(path)
        pts = list(self._trail)
        for a, b in zip(pts, pts[1:]):
            k = max(0.0, 1 - (now - b[0]) / .42)
            p.setPen(QPen(_colour(int(200 * k), "RED"), 1 + 6 * k, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawLine(QPointF(a[1], a[2]), QPointF(b[1], b[2]))
        if "laser" in self._follow:
            x, y = self._follow["laser"]
            g = QRadialGradient(QPointF(x, y), 17)
            g.setColorAt(0, QColor(255, 255, 255, 255))
            g.setColorAt(.28, _colour(240, "RED"))
            g.setColorAt(1, _colour(0, "RED"))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(g)
            p.drawEllipse(QPointF(x, y), 17, 17)
