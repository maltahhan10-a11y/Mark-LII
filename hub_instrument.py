"""The instrument round the reactor on the overview. Everything on it is a reading; nothing is there to look busy.

    the voice           moves with what is being heard or said, right now
    processor, memory   the two gauges, with their figures beside them
    the seconds         the brass mark, once round (or across) a minute
    how fast it turns   what Jarvis is doing: still when asleep or out of use, slow when listening, quick when thinking

One instrument for each voice, sharing the readings:

    jarvis   a chronograph: fine graduated rings turning against each other
    edith    a sight: corner brackets, two ladders and a level line
    ultron   armour: six plates that part when he speaks and turn in steps
"""
from __future__ import annotations

import math
import time

from PyQt6.QtCore import QLineF, QPointF, QRectF, Qt
from PyQt6.QtGui import QColor, QFont, QPainter, QPen, QPolygonF
from PyQt6.QtWidgets import QWidget

import theme
from hub_fonts import F
from hub_frame import ink

REACH = 1.46                       # how far out it goes, in radii of the reactor
SPEED = {"LISTENING": 5.0, "SPEAKING": 9.0, "THINKING": 46.0, "PROCESSING": 46.0, "INITIALISING": 30.0, "CONNECTING": 30.0}
_BARS = 48


def radius(width: float, height: float) -> float:
    """The reactor's radius for a page this size: smaller when that leaves room for the figures at its sides."""
    r = min((width - 24) / 2 / REACH, (height - 16) / 2 / REACH, 236.0)
    beside = (width / 2 - 142) / (REACH + .1)
    return max(52.0, beside if .8 * r <= beside < r else r)


def _ease(k: float) -> float:
    k = max(0.0, min(1.0, k))
    return 1 - (1 - k) ** 3


def _at(c: QPointF, r: float, deg: float) -> QPointF:
    """0 is the top, clockwise."""
    a = math.radians(deg - 90)
    return QPointF(c.x() + r * math.cos(a), c.y() + r * math.sin(a))


def _arc(p: QPainter, c: QPointF, r: float, start: float, span: float) -> None:
    p.drawArc(QRectF(c.x() - r, c.y() - r, 2 * r, 2 * r), round((90 - start) * 16), round(-span * 16))


def _ticks(c: QPointF, turn: float, count: int, inner: float, outer: float, every: int = 0, long: float = 0.0, k: float = 1.0) -> list[QLineF]:
    out = []
    for i in range(int(count * k)):
        a = turn + i * 360 / count
        out.append(QLineF(_at(c, inner, a), _at(c, long if every and i % every == 0 else outer, a)))
    return out


class Instrument(QWidget):
    """Lies over the reactor and lets every click through. `place()` says where the reactor is."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self.c, self.r = QPointF(0, 0), 100.0
        self.state, self.muted, self.level, self.calm = "INITIALISING", False, 0.0, False
        self.cpu = self.mem = 0.0
        self.left: tuple = ()                          # (name, figure) beside the gauges
        self.right: tuple = ()
        self._shown = [0.0, 0.0]                       # the gauges, easing towards the readings
        self._voice = [0.0] * _BARS
        self._turn = 0.0
        self._speed = 0.0
        self._open = 0.0
        self._step6 = 0.0                              # Ultron's plates turn a sixth at a time
        self._last = time.monotonic()
        self._born = 0.0                               # when it began to draw itself; 0 = has not
        self._quiet = 0.0
        self._said: tuple = ()                         # the figures last painted

    def place(self, c: QPointF, r: float) -> None:
        if (c, r) != (self.c, self.r):
            self.c, self.r = QPointF(c), r
            self.update()

    def draw_in(self, seconds: float = 1.1) -> None:
        self._born, self._for = time.monotonic(), .001 if self.calm else seconds

    def _intro(self) -> float:
        return 1.0 if not self._born else min(1.0, (time.monotonic() - self._born) / self._for)

    def step(self, active: bool = True) -> bool:
        """Move on by the clock and repaint what changed. False when the next second will look the same but for the seconds."""
        now = time.monotonic()
        dt, self._last = min(.1, now - self._last), now
        asleep = self.muted or self.state == "SLEEPING" or not active or self.calm
        want = 0.0 if asleep else SPEED.get(str(self.state).upper(), 5.0)
        self._speed += (want - self._speed) * min(1.0, dt * 2.5)
        if self._speed < .05 and not want:
            self._speed = 0.0
        self._turn = (self._turn + self._speed * dt) % 3600
        self._step6 += self._speed * dt / 38
        lv = 0.0 if self.muted else self.level
        self._open += (min(1.0, lv * 1.6) - self._open) * min(1.0, dt * 9)
        self._voice.insert(0, max(lv, self._voice[0] * .55))
        self._voice.pop()
        for i, v in enumerate((self.cpu, self.mem)):
            self._shown[i] += (v - self._shown[i]) * min(1.0, dt * 4)
        settled = all(abs(v - s) < .3 for v, s in zip((self.cpu, self.mem), self._shown))
        busy = self._speed > 0 or self._open > .004 or max(self._voice) > .01 or self._intro() < 1 or not settled
        if busy or now - self._quiet >= 1.0:
            self._quiet = now
            side = self.r * (REACH + .06)
            if self._intro() < 1 or not busy or self._said != (self.left, self.right):
                self._said = (self.left, self.right)
                self.update()
            else:                                      # the figures at the sides have not changed
                self.update(QRectF(self.c.x() - side, self.c.y() - side, 2 * side, 2 * side).toAlignedRect())
        return busy

    # ── paint ───────────────────────────────────────────────────────────────
    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setBrush(Qt.BrushStyle.NoBrush)
        k = self._intro()
        {"edith": self._sight, "ultron": self._armour}.get(theme.livery(), self._chronograph)(p, k)
        self._figures(p, _ease((k - .45) / .55))
        p.end()

    def _level_at(self, i: int) -> float:
        return self._voice[min(_BARS - 1, max(0, i))]

    def _heat(self, v: float) -> str:
        return theme.C.RED if v > 92 else theme.C.ACC if v > 80 else theme.C.PRI

    def _chronograph(self, p: QPainter, k: float) -> None:
        C, c, r, turn = theme.C, self.c, self.r, self._turn
        a = _ease(k * 1.5)
        # the voice: it starts at the top and runs down both sides
        lines = [[], []]
        for i in range(_BARS):
            v = self._level_at(i)
            for s in (-1, 1):
                d = s * (i + .5) * 180 / _BARS
                lines[v > .02].append(QLineF(_at(c, r * 1.145, d), _at(c, r * (1.157 + 0.095 * v), d)))
        p.setPen(QPen(ink(C.PRI, 70 * a), 1.2)); p.drawLines(lines[0])
        p.setPen(QPen(ink(C.WHITE, 225 * a), 1.4)); p.drawLines(lines[1])
        # two gauges
        for i, (v, start, way) in enumerate(((self._shown[0], 228, 1), (self._shown[1], 132, -1))):
            span = 84 * way
            flat = Qt.PenCapStyle.FlatCap
            p.setPen(QPen(ink(C.BORDER_B, 150), 4, cap=flat)); _arc(p, c, r * 1.275, start, span * a)
            p.setPen(QPen(ink(self._heat(v)), 4, cap=flat)); _arc(p, c, r * 1.275, start, span * v / 100 * a)
            p.setPen(QPen(ink(C.TEXT_MED, 200 * a), 1))
            p.drawLines([QLineF(_at(c, r * 1.25, start + span * j / 4), _at(c, r * (1.31 if j % 4 == 0 else 1.295), start + span * j / 4)) for j in range(5)])
        # the graduated ring, and the seconds on it
        p.setPen(QPen(ink(C.PRI, 105 * a), 1))
        p.drawLines(_ticks(c, turn * .5, 180, r * 1.345, r * 1.362, 15, r * 1.385, a))
        sec = (time.time() % 60) * 6
        p.setPen(QPen(ink(C.ACC, 255 * a), 2)); p.drawLine(_at(c, r * 1.335, sec), _at(c, r * 1.4, sec))
        # the outer ring turns the other way, in three unequal runs
        for start, span, w, al in ((0, 128, 1, 150), (146, 62, 1, 150), (150, 26, 3, 200), (226, 116, 1, 150)):
            p.setPen(QPen(ink(C.PRI, al * a), w, cap=Qt.PenCapStyle.FlatCap)); _arc(p, c, r * 1.44, start - turn, span * a)
        p.setPen(QPen(ink(C.BORDER_B, 200 * a), 1))
        for d in (0, 90, 180, 270):
            p.drawLine(_at(c, r * 1.41, d), _at(c, r * 1.46, d))

    def _sight(self, p: QPainter, k: float) -> None:
        C, c, r, a = theme.C, self.c, self.r, _ease(k * 1.4)
        thin = QPen(ink(C.PRI, 90 * a), 1)
        p.setPen(thin); _arc(p, c, r * 1.13, -self._turn * .4, 360 * a)
        # three pointers find their way round the ring
        p.setPen(Qt.PenStyle.NoPen); p.setBrush(ink(C.PRI, 220 * a))
        for i in range(3):
            d = self._turn + i * 120
            p.drawPolygon(QPolygonF([_at(c, r * 1.145, d), _at(c, r * 1.185, d - 1.7), _at(c, r * 1.185, d + 1.7)]))
        p.setBrush(Qt.BrushStyle.NoBrush)
        # brackets: they close in while somebody is talking, and arrive from outside
        s = r * (1.4 - .05 * self._open + .25 * (1 - a))
        arm = r * .26
        p.setPen(QPen(ink(C.WHITE, 215 * a), 1.6))
        for sx in (-1, 1):
            for sy in (-1, 1):
                x, y = c.x() + sx * s, c.y() + sy * s
                p.drawPolyline(QPolygonF([QPointF(x - sx * arm, y), QPointF(x, y), QPointF(x, y - sy * arm)]))
        # the ladders
        for v, sx in ((self._shown[0], -1), (self._shown[1], 1)):
            x, top, high = c.x() + sx * r * 1.4, c.y() - r * .8, r * 1.6
            rungs = [QLineF(x, top + high * j / 40, x - sx * (9 if j % 10 == 0 else 5), top + high * j / 40) for j in range(int(41 * a))]
            p.setPen(QPen(ink(C.PRI, 110 * a), 1)); p.drawLines(rungs)
            y = top + high * (1 - v / 100)
            p.setPen(QPen(ink(self._heat(v), 255 * a), 2)); p.drawLine(QPointF(x, top + high), QPointF(x, y))
            p.setPen(Qt.PenStyle.NoPen); p.setBrush(ink(self._heat(v), 255 * a))
            p.drawPolygon(QPolygonF([QPointF(x - sx * 1, y), QPointF(x + sx * 8, y - 4.5), QPointF(x + sx * 8, y + 4.5)]))
            p.setBrush(Qt.BrushStyle.NoBrush)
        # the seconds along the top, the voice along the bottom
        x0, wide = c.x() - r * 1.05, r * 2.1
        y = c.y() - r * 1.4
        p.setPen(QPen(ink(C.PRI, 110 * a), 1))
        p.drawLines([QLineF(x0 + wide * j / 60, y, x0 + wide * j / 60, y + (8 if j % 15 == 0 else 4)) for j in range(int(61 * a))])
        x = x0 + wide * (time.time() % 60) / 60
        p.setPen(QPen(ink(C.ACC, 255 * a), 2)); p.drawLine(QPointF(x, y - 3), QPointF(x, y + 9))
        y, still, live = c.y() + r * 1.4, [], []
        for i in range(-_BARS + 1, _BARS):
            v = self._level_at(abs(i))
            x, h = c.x() + i * wide / 2 / _BARS, 1 + 16 * v
            (live if v > .02 else still).append(QLineF(x, y - h, x, y + h))
        p.setPen(QPen(ink(C.PRI, 90 * a), 1.2)); p.drawLines(still)
        p.setPen(QPen(ink(C.WHITE, 230 * a), 1.4)); p.drawLines(live)

    def _armour(self, p: QPainter, k: float) -> None:
        C, c, r, a = theme.C, self.c, self.r, _ease(k * 1.4)
        n = math.floor(self._step6)
        part = _ease(max(0.0, (self._step6 - n) * 3 - 2) if self._speed < 20 else self._step6 - n)      # wait, then turn
        turn = (n + part) * 60
        out = .05 * self._open + .3 * (1 - a)
        # six plates
        for i in range(6):
            mid = turn + i * 60 + 30
            lo, hi, half = r * (1.12 + out), r * (1.205 + out), 26.0
            pts = [_at(c, lo, mid + d) for d in (-half + 4, -half / 2, 0, half / 2, half - 4)]
            pts += [_at(c, hi, mid + d) for d in (half, half / 2, 0, -half / 2, -half)]
            p.setBrush(ink(theme.mix(C.PANEL2, C.PRI, .05 + .3 * self._open), 255 * a))
            p.setPen(QPen(ink(C.BORDER_B, 255 * a), 1)); p.drawPolygon(QPolygonF(pts))
            p.setPen(QPen(ink(C.PRI, (110 + 145 * self._open) * a), 1.6))
            p.drawPolyline(QPolygonF(pts[5:]))
        p.setBrush(Qt.BrushStyle.NoBrush)
        # the gauges, in blocks
        for v, start, way in ((self._shown[0], 230, 1), (self._shown[1], 130, -1)):
            for j in range(16):
                full = max(0.0, min(1.0, v / 100 * 16 - j))
                p.setPen(QPen(QColor(theme.mix(C.BAR_BG, self._heat(v), full)), r * .045, cap=Qt.PenCapStyle.FlatCap))
                if j < 16 * a:
                    _arc(p, c, r * 1.335, start + way * j * 5, way * 3.6)
        # a frame of twelve sides that turns against the plates, every other side open
        pts = [_at(c, r * 1.46, -turn * .5 + i * 30) for i in range(13)]
        sides = [QLineF(u, w) for u, w in zip(pts, pts[1:])][::2]
        p.setPen(QPen(ink(C.BORDER_B, 235 * a), 1))
        p.drawLines([QLineF(x.p1(), x.pointAt(a)) for x in sides])
        p.setPen(QPen(ink(C.PRI, 200 * a), 1.8))
        p.drawLines([QLineF(x.p1(), x.pointAt(.16)) for x in sides])
        sec = (time.time() % 60) * 6
        p.setPen(Qt.PenStyle.NoPen); p.setBrush(ink(C.ACC, 255 * a))
        p.drawPolygon(QPolygonF([_at(c, r * 1.372, sec), _at(c, r * 1.415, sec - 1.5), _at(c, r * 1.415, sec + 1.5)]))
        p.setBrush(Qt.BrushStyle.NoBrush)

    def _figures(self, p: QPainter, a: float) -> None:
        """Two readings on each side, on a line that leads to the instrument. Left out when there is no room."""
        reach = self.r * (REACH + .1)
        room = min(self.c.x(), self.width() - self.c.x()) - reach
        if a <= 0 or room < 136:
            return
        C, wide = theme.C, min(170.0, room - 46)
        V = Qt.AlignmentFlag.AlignVCenter
        for side, rows in ((-1, self.left), (1, self.right)):
            for (name, figure), up in zip(rows, (-1, 1)):
                y = self.c.y() + up * self.r * .62 + (8 if up > 0 else 0)
                near = self.c.x() + side * reach * (.97 if theme.livery() == "edith" else .93)
                elbow, far = self.c.x() + side * (reach + 14), self.c.x() + side * (reach + 14 + wide * a)
                p.setPen(QPen(ink(C.BORDER_B, 255 * a), 1))
                p.drawPolyline(QPolygonF([QPointF(near, y - up * 14), QPointF(elbow, y), QPointF(far, y)]))
                p.setPen(Qt.PenStyle.NoPen); p.setBrush(ink(C.PRI, 255 * a)); p.drawRect(QRectF(near - 1.5, y - up * 14 - 1.5, 3, 3))
                p.setBrush(Qt.BrushStyle.NoBrush)
                box = QRectF(min(elbow, elbow + side * wide), y - 34, wide, 32)
                to = Qt.AlignmentFlag.AlignLeft if side < 0 else Qt.AlignmentFlag.AlignRight
                p.setPen(ink(C.WHITE, 255 * a)); p.setFont(F(17, QFont.Weight.Light, display=True))
                p.drawText(box, V | to, p.fontMetrics().elidedText(figure, Qt.TextElideMode.ElideRight, int(wide)))
                p.setPen(ink(C.TEXT_DIM, 255 * a)); p.setFont(F(8.5))
                p.drawText(QRectF(box.x(), y + 5, wide, 18), V | to, name)


class VoiceTrace(QWidget):
    """The voice as a line in the header, whichever page is open. Still, and costing nothing, while nobody speaks."""

    def __init__(self, parent=None):
        super().__init__(parent)
        from PyQt6.QtCore import QTimer
        self.setFixedSize(132, 24)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._level, self._bars = 0.0, [0.0] * 33
        self._tmr = QTimer(self)
        self._tmr.timeout.connect(self._step)
        self._tmr.start(200)

    def feed(self, level: float) -> None:
        """From any thread."""
        self._level = max(self._level, level)

    def _step(self) -> None:
        if not self.isVisible():
            self._level = 0.0
            return
        self._bars.append(self._level)
        self._bars.pop(0)
        self._level *= .72
        if self._level < .01:
            self._level = 0.0
        live = max(self._bars) > .01
        want = 33 if live else 200
        if self._tmr.interval() != want:
            self._tmr.setInterval(want)
            self.update()
        elif live:
            self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        C, mid = theme.C, self.height() / 2
        for i, v in enumerate(self._bars):
            h = .8 + (mid - 2) * min(1.0, v * 1.25)
            p.setPen(QPen(ink(C.PRI if v > .02 else C.BORDER_B, 90 + 165 * i / len(self._bars)), 1.4))
            p.drawLine(QPointF(2 + i * 4, mid - h), QPointF(2 + i * 4, mid + h))
        p.end()
