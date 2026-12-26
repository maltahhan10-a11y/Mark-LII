"""The Gestures panel: what the camera reads right now, and the user's own gestures.

On the left the hand itself, drawn from the 21 points the tracker finds, with
the readings that belong to it. On the right the list of gestures, and the form
that adds one: pick a sign Jarvis knows or record a new one, then pick what it
does from core/gesture_actions.py or say it in plain words. Every number shown is measured from the picture on
screen; with no hand in view there are none.
"""
from __future__ import annotations

import math
import threading
import time

import numpy as np
from PyQt6.QtCore import QPointF, QRectF, QSize, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QImage, QLinearGradient, QPainter, QPainterPath, QPen
from PyQt6.QtWidgets import (QCompleter, QHBoxLayout, QLabel, QScrollArea, QSizePolicy, QSlider, QStackedWidget,
                             QVBoxLayout, QWidget)

import hub_theme as T
import hub_frame
import theme
from core import gesture_actions, hand_moves, hand_shapes, my_gestures
from hub_cards import FlowLayout, Segments, Switch, button, icon_button, label, line_edit, rule, scroll_qss
from hub_fonts import F

BONES = ((0, 1), (1, 2), (2, 3), (3, 4), (0, 5), (5, 6), (6, 7), (7, 8), (5, 9), (9, 10), (10, 11), (11, 12), (9, 13), (13, 14),
         (14, 15), (15, 16), (13, 17), (17, 18), (18, 19), (19, 20), (0, 17))
PALM = (0, 1, 5, 9, 13, 17)
TIPS = (4, 8, 12, 16, 20)
ICON = {k: i for k, _n, i in gesture_actions.GROUPS}
SIDE = 372
NARROW = 760


def _c(hexc: str, a: int = 255) -> QColor:
    c = QColor(hexc)
    c.setAlpha(a)
    return c


def draw_hand(p: QPainter, pts, scale: float, bone: QColor, joint: QColor, palm: QColor) -> None:
    """A hand from its points, already in widget pixels. `scale` is its size in pixels."""
    path = QPainterPath(QPointF(*pts[PALM[0]]))
    for i in PALM[1:]:
        path.lineTo(QPointF(*pts[i]))
    path.closeSubpath()
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(palm)
    p.drawPath(path)
    p.setBrush(Qt.BrushStyle.NoBrush)
    w = max(1.4, min(7.0, scale * .05))
    p.setPen(QPen(bone, w, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
    for a, b in BONES:
        p.drawLine(QPointF(*pts[a]), QPointF(*pts[b]))
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(joint)
    for i, (x, y) in enumerate(pts):
        r = w * (.95 if i in TIPS else .62)
        p.drawEllipse(QPointF(x, y), r, r)


class Glyph(QWidget):
    """A small drawing of a gesture: the hand for a shape, the path for a movement."""

    def __init__(self, g=None, known: str = "", size: int = 40, parent=None):
        super().__init__(parent)
        self.setFixedSize(size, size)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.lit = False
        self._hand = self._path = None
        known = known or (g.known if g is not None else "")
        if known in hand_moves.NAMES:
            self._path = self._route(known)
        elif known:
            self._hand = hand_shapes.typical(known)
        elif g is not None and g.takes:
            if g.kind == "shape":
                self._hand = np.asarray(g.takes[0], np.float32)
            else:
                self._path = np.asarray(g.takes[0], np.float32)

    @staticmethod
    def _route(name: str) -> np.ndarray:
        a = np.linspace(-math.pi / 2, math.pi * 1.3, 40)
        return {"swipe_up": np.array([[0, 1], [0, 0]]), "swipe_down": np.array([[0, 0], [0, 1]]),
                "wave": np.stack([np.sin(np.linspace(0, 4 * math.pi, 50)) * .5, np.linspace(0, .5, 50)], 1),
                "circle_right": np.stack([np.cos(a), np.sin(a)], 1), "circle_left": np.stack([-np.cos(a), np.sin(a)], 1),
                "check": np.array([[0, .5], [.35, .9], [1.1, 0]]), "zed": np.array([[0, 0], [1, 0], [0, 1], [1, 1]]),
                "triangle": np.array([[.5, 0], [1, .9], [0, .9], [.42, .14]])}[name].astype(float)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        pts = self._hand if self._hand is not None else self._path
        if pts is None:
            return
        C, m = T.C, 5.0
        lo, hi = pts.min(0), pts.max(0)
        k = (self.width() - 2 * m) / max(1e-6, float((hi - lo).max()))
        at = (pts - (lo + hi) / 2) * k + self.width() / 2
        ink = _c(C.PRI if self.lit else C.TEXT)
        if self._hand is not None:
            draw_hand(p, at.tolist(), 26, ink, ink, _c(C.PRI if self.lit else C.TEXT_DIM, 46))
            return
        path = QPainterPath(QPointF(*at[0]))
        for q in at[1:]:
            path.lineTo(QPointF(*q))
        p.setPen(QPen(ink, 2.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.drawPath(path)
        d = at[-1] - at[-2]                              # an arrow head where it ends
        a = math.atan2(d[1], d[0])
        for off in (2.5, -2.5):
            p.drawLine(QPointF(*at[-1]), QPointF(at[-1][0] + 6 * math.cos(a + off), at[-1][1] + 6 * math.sin(a + off)))


# ── the live view ────────────────────────────────────────────────────────────

class Stage(QWidget):
    """The hand as it is tracked, what it is read as, and the numbers behind that."""
    _seen = pyqtSignal(object, object, object, object, float)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(280, 220)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self._engine = None
        self._hands, self._reading, self._img, self._stats, self._aspect = [], None, None, {}, .5625
        self._at = 0.0                                   # when the last picture came
        self._said = ("", "", 0.0)                       # (what was just done, its command, when)
        self._level = [0.0] * 5                          # the finger bars, eased
        self._pan = 0.0                                  # how far the picture has slid sideways
        self.recording = None                            # a my_gestures.Recorder while one is under way
        self._seen.connect(self._on_seen)
        self._tick = QTimer(self)
        self._tick.timeout.connect(self._settle)

    def attach(self, engine, picture: bool) -> None:
        self.detach()
        self._engine = engine
        if engine is not None:
            engine.set_stage_sink(self._seen.emit, picture)
        self._tick.start(200)
        self.update()

    def detach(self) -> None:
        self._tick.stop()
        if self._engine is not None:
            self._engine.set_stage_sink(None)
        self._hands, self._reading, self._img, self._at = [], None, None, 0.0

    def _on_seen(self, hands, reading, picture, stats, aspect: float) -> None:
        self._hands, self._reading, self._stats, self._aspect, self._at = hands, reading, stats, aspect, time.monotonic()
        if picture is not None:
            rgb = np.ascontiguousarray(picture[:, :, ::-1])
            self._img = QImage(rgb.data, rgb.shape[1], rgb.shape[0], 3 * rgb.shape[1], QImage.Format.Format_RGB888).copy()
        else:
            self._img = None
        self.update()

    def did(self, name: str, command: str) -> None:
        self._said = (name, command, time.monotonic())
        self.update()

    def _settle(self) -> None:
        """With no hand the camera rests, so the last picture must not stay up as if it were live."""
        if self._hands and time.monotonic() - self._at > .8:
            self._hands, self._reading = [], None
            self.update()
        elif not self._hands:
            self.update()

    def _state(self) -> tuple[str, str]:
        """What to say when there is nothing to read."""
        e = self._engine
        if e is None or not getattr(e, "running", False):
            why = getattr(e, "last_error", None)
            return "Hand gestures are off", why or "Turn them on under Settings, Controls and shortcuts."
        if e.last_error:
            return "No picture from the camera", e.last_error
        if not self._at:
            return "Starting the camera", ""
        return "Show your hand", "Hold it up where the camera can see it."

    def paintEvent(self, _):
        C = T.C
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        W, H = float(self.width()), float(self.height())
        box = QRectF(.5, .5, W - 1, H - 1)
        clip = QPainterPath()
        clip.addPolygon(hub_frame.outline(box))
        p.setClipPath(clip)
        p.fillRect(box, _c(C.DARK))
        beside = W > H * 1.5                             # a low, wide panel reads beside the picture, not under it
        foot = 210.0 if beside else 128.0
        view = QRectF(0, 0, W - foot, H) if beside else QRectF(0, 0, W, H - foot)
        r = self._fit(view)
        if self._img is not None:
            p.drawImage(r, self._img)
            p.fillRect(view, _c(C.DARK, 120))
        for hand in self._hands:
            self._paint_hand(p, r, hand)
        rec, read = self.recording, self._reading
        if not self._hands and rec is None:
            head, more = self._state()
            theme.paint_icon(p, QRectF(view.center().x() - 16, view.center().y() - 44, 32, 32), "hand", C.TEXT_DIM)
            p.setPen(_c(C.TEXT)); p.setFont(F(12, QFont.Weight.Medium))
            p.drawText(QRectF(24, view.center().y(), view.width() - 48, 24), Qt.AlignmentFlag.AlignCenter, head)
            p.setPen(_c(C.TEXT_DIM)); p.setFont(F(9))
            p.drawText(QRectF(24, view.center().y() + 26, view.width() - 48, 40), Qt.AlignmentFlag.AlignHCenter | Qt.TextFlag.TextWordWrap, more)
        self._paint_numbers(p, view.width())
        self._paint_foot(p, QRectF(W - foot, 0, foot, H) if beside else QRectF(0, H - foot, W, foot), read, rec, beside)
        p.setClipping(False)
        hub_frame.plate(p, QRectF(self.rect()), solid=False)

    def _fit(self, view: QRectF) -> QRectF:
        """The camera's picture as large as fits. In a tall panel its sides are cut a little, and it slides
        over just enough that the hand is never in the part that is cut."""
        whole = min(view.width(), view.height() / max(.1, self._aspect))
        w = max(whole, min(view.height() / max(.1, self._aspect), whole * 1.5))
        xs = [x for hand in self._hands for x, _y, _z in hand]
        most = (w - view.width()) / 2
        want = self._pan
        if xs and (max(xs) - min(xs)) * w > view.width() - 60:
            w, most, want = whole, 0.0, 0.0              # two hands far apart: all of it
        elif xs:
            left, right = view.width() / 2 + (min(xs) - .5) * w, view.width() / 2 + (max(xs) - .5) * w
            want = max(30 - left, min(view.width() - 30 - right, self._pan))
        self._pan += (max(-most, min(most, want)) - self._pan) * .35 if most > 0 else -self._pan
        h = w * self._aspect
        return QRectF(view.center().x() - w / 2 + self._pan, view.center().y() - h / 2, w, h)

    def _paint_hand(self, p: QPainter, r: QRectF, hand) -> None:
        C, read = T.C, self._reading
        pts = [(r.x() + x * r.width(), r.y() + y * r.height()) for x, y, _z in hand]
        size = float(np.linalg.norm(np.array(pts)[[5, 9, 13, 17]] - np.array(pts[0]), axis=1).mean())
        named = bool(read is not None and read.key) or self.recording is not None
        ink = C.PRI if named else C.TEXT_MED
        if read is not None and read.moving and len(read.path) > 2 and len(self._hands) == 1:
            path = [QPointF(r.x() + x * r.width(), r.y() + y / self._aspect * r.height()) for x, y in read.path]
            for i in range(1, len(path)):                # where the hand has just been, fading behind it
                p.setPen(QPen(_c(C.PRI, int(200 * i / len(path))), 3, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                p.drawLine(path[i - 1], path[i])
        draw_hand(p, pts, size, _c(ink), _c(C.WHITE), _c(ink, 40))
        full = self.recording.progress if self.recording is not None else (read.held if read is not None else 0.0)
        if full > 0 and len(self._hands) == 1:           # how much of the hold, or the recording, is done
            c = np.mean([pts[i] for i in (0, 5, 17)], axis=0)
            k = size * .5
            ring = QRectF(c[0] - k, c[1] - k, 2 * k, 2 * k)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(_c(C.BORDER_B, 150), 4)); p.drawEllipse(ring)
            p.setPen(QPen(_c(C.GREEN if full >= 1 else C.PRI), 4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawArc(ring, 90 * 16, -int(360 * 16 * min(1.0, full)))

    def _paint_numbers(self, p: QPainter, W: float) -> None:
        C, s, read = T.C, self._stats, self._reading
        if not self._at:
            return
        n = len(self._hands)
        bits = [f"{n} hand{'' if n == 1 else 's'}", f"{s.get('fps', 0):.0f} pictures a second", f"{s.get('ms', 0):.0f} ms to read one"]
        if read is not None and n:
            bits += [f"{read.speed:.1f} hands a second" if read.speed >= .3 else "still"]
        p.setFont(F(8.5)); p.setPen(_c(C.TEXT if self._img is not None else C.TEXT_DIM))   # it can lie over the picture
        while len(bits) > 1 and p.fontMetrics().horizontalAdvance("     ".join(bits)) > W - 32:
            bits.pop()
        p.drawText(QRectF(16, 12, W - 32, 18), Qt.AlignmentFlag.AlignVCenter, "     ".join(bits))

    def _paint_foot(self, p: QPainter, r: QRectF, read, rec, beside=False) -> None:
        C = T.C
        p.fillRect(r, _c(C.PANEL))
        p.setPen(QPen(_c(C.BORDER), 1)); p.drawLine(r.topLeft(), r.bottomLeft() if beside else r.topRight())
        name, sub, sure = self._words(read, rec)
        x, w = r.x() + 18, r.width() - 36
        bars = w if beside else min(230.0, w * .42)
        room = w if beside else w - bars - 20
        low = r.y() + (max(104.0, r.height() - 122) if beside else 0)      # where the fingers start
        p.setFont(F(17, QFont.Weight.DemiBold, display=True)); p.setPen(_c(C.WHITE if name else C.TEXT_DIM))
        p.drawText(QRectF(x, r.y() + 16, room, 30), Qt.AlignmentFlag.AlignVCenter,
                   p.fontMetrics().elidedText(name or "Nothing yet", Qt.TextElideMode.ElideRight, int(room)))
        p.setFont(F(9)); p.setPen(_c(C.TEXT_MED))
        p.drawText(QRectF(x, r.y() + 48, room, 20), Qt.AlignmentFlag.AlignVCenter,
                   p.fontMetrics().elidedText(sub, Qt.TextElideMode.ElideRight, int(room)))
        if sure > 0:
            bar = QRectF(x, r.y() + 88, room - 48, 4)
            p.setPen(Qt.PenStyle.NoPen); p.setBrush(_c(C.BAR_BG)); p.drawRoundedRect(bar, 2, 2)
            p.setBrush(_c(C.PRI)); p.drawRoundedRect(QRectF(bar.x(), bar.y(), max(4.0, bar.width() * sure), 4), 2, 2)
            p.setPen(_c(C.TEXT)); p.setFont(F(9, QFont.Weight.Medium))
            p.drawText(QRectF(bar.right() + 8, bar.y() - 9, 44, 20), Qt.AlignmentFlag.AlignVCenter, f"{sure:.0%}")
        # how straight each finger is
        fingers = read.fingers if read is not None and read.fingers else (0.0,) * 5
        gap = bars / 5
        for i, (v, title) in enumerate(zip(fingers, hand_shapes.FINGERS)):
            self._level[i] += (v - self._level[i]) * .5
            cx = r.right() - 18 - bars + gap * (i + .5)
            tube = QRectF(cx - 4, low + 18, 8, 66)
            p.setPen(Qt.PenStyle.NoPen); p.setBrush(_c(C.BAR_BG)); p.drawRect(tube)
            h = max(0.0, tube.height() * self._level[i])
            if h > 3:
                p.setBrush(_c(C.PRI if v > .6 else C.TEXT_DIM))
                p.drawRoundedRect(QRectF(tube.x(), tube.bottom() - h, 8, h), 0, 0)
            p.setPen(_c(C.TEXT_DIM)); p.setFont(F(8))
            p.drawText(QRectF(cx - gap / 2 - 4, low + 92, gap + 8, 16), Qt.AlignmentFlag.AlignCenter, title)

    def _words(self, read, rec) -> tuple[str, str, float]:
        if rec is not None:
            return ("Recorded" if rec.done else "Recording"), rec.note, rec.progress
        name, command, when = self._said
        if time.monotonic() - when < 1.8:
            return name, f"Done: {command}", 0.0
        if read is None or not self._hands:
            return "", "", 0.0
        w = getattr(self._engine, "mine", None)
        if w is not None and w.last_move[0] and time.monotonic() * 1000 - w.last_move[2] < 1500:
            return w.last_move[0], "Movement", w.last_move[1]
        if read.key:
            what = read.command or next((d for n, _h, d in my_gestures.BUILT_IN if n == read.label), "")
            if not what:
                what = "Moving" if read.moving else "Does nothing yet"
                if read.key in my_gestures.TAKEN:
                    what = f"Used by {my_gestures.TAKEN[read.key]}"
            return read.label, what, read.sure
        return ("Moving" if read.moving else "Not sure"), "" if read.moving else "No sign I know. Record it to teach me", 0.0


# ── the list and the form ────────────────────────────────────────────────────

class Line(QWidget):
    """One gesture in the list."""
    edit = pyqtSignal(object)

    def __init__(self, g, on_switch, parent=None):
        super().__init__(parent)
        self.g = g
        self.setObjectName("Line")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setFixedHeight(64)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        T.css(self, lambda: f"#Line {{ background: {T.C.PANEL}; border: 1px solid {T.C.BORDER}; border-radius: 2px; }}"
                            f"#Line:hover {{ border-color: {T.C.BORDER_B}; }}")
        h = QHBoxLayout(self)
        h.setContentsMargins(12, 0, 12, 0)
        h.setSpacing(12)
        h.addWidget(Glyph(g))
        v = QVBoxLayout()
        v.setSpacing(1)
        v.addStretch()
        v.addWidget(_short(g.name, 9.5, "WHITE", QFont.Weight.Medium))
        v.addWidget(_short(g.command + (f" (in {g.where})" if g.where else ""), 8.5, "TEXT_MED"))
        v.addStretch()
        h.addLayout(v, 1)
        sw = Switch(g.on)
        sw.setAccessibleName(f"{g.name} on or off")
        sw.toggled.connect(lambda on: on_switch(g, on))
        h.addWidget(sw)

    def mouseReleaseEvent(self, e):
        if self.rect().contains(e.position().toPoint()):
            self.edit.emit(self.g)


class _Short(QLabel):
    """One line that ends in "…" when there is no room for it."""

    def minimumSizeHint(self):
        return QSize(20, super().minimumSizeHint().height())

    def paintEvent(self, _):
        p = QPainter(self)
        p.setFont(self.font())
        p.setPen(self.palette().color(self.foregroundRole()))
        p.drawText(self.rect(), Qt.AlignmentFlag.AlignVCenter,
                   p.fontMetrics().elidedText(self.text(), Qt.TextElideMode.ElideRight, self.width()))


def _short(text: str, size: float, token: str, weight=None) -> QLabel:
    w = _Short(text)
    w.setFont(F(size, weight))
    w.setToolTip(text)
    T.css(w, lambda: f"color: {getattr(T.C, token)}; background: transparent; border: none;")
    return w


class Tile(QWidget):
    """A sign Jarvis already knows, to pick from."""
    picked = pyqtSignal(str)

    def __init__(self, key: str, parent=None):
        super().__init__(parent)
        self.key = key
        self.setObjectName("Tile")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setFixedSize(104, 92)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName(my_gestures.FREE[key])
        v = QVBoxLayout(self)
        v.setContentsMargins(4, 8, 4, 6)
        v.setSpacing(4)
        self._glyph = Glyph(known=key, size=42)
        v.addWidget(self._glyph, 0, Qt.AlignmentFlag.AlignHCenter)
        t = label(my_gestures.FREE[key], 8, "TEXT_MED", wrap=True)
        t.setAlignment(Qt.AlignmentFlag.AlignCenter)
        v.addWidget(t, 1)
        self.set_on(False)

    def set_on(self, on: bool) -> None:
        self._glyph.lit = on
        self._glyph.update()
        T.css(self, lambda: f"#Tile {{ background: {T.C.PRI_GHO if on else T.C.PANEL}; border: 1px solid {T.C.PRI if on else T.C.BORDER};"
                            f" border-radius: 2px; }} #Tile:hover, #Tile:focus {{ border-color: {T.C.PRI if on else T.C.BORDER_B}; }}")

    def mouseReleaseEvent(self, e):
        self.picked.emit(self.key)

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key.Key_Space, Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.picked.emit(self.key)
        else:
            super().keyPressEvent(e)


class Choices(QWidget):
    """A list to pick from, drawn as one widget: it is made anew with every letter typed. Rows are (icon, text, note, value)."""
    picked = pyqtSignal(object)
    TALL = 34

    def __init__(self, parent=None):
        super().__init__(parent)
        self.rows: list[tuple] = []
        self._at = -1
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def show_rows(self, rows) -> None:
        self.rows, self._at = list(rows), -1
        self.setFixedHeight(max(1, len(self.rows)) * self.TALL)
        self.setAccessibleName(", ".join(r[1] for r in self.rows[:12]))
        self.update()

    def _over(self, i: int) -> None:
        if i != self._at:
            self._at = i
            self.update()

    def mouseMoveEvent(self, e):
        i = int(e.position().y() // self.TALL)
        self._over(i if 0 <= i < len(self.rows) else -1)

    def leaveEvent(self, _e):
        self._over(-1)

    def mouseReleaseEvent(self, e):
        i = int(e.position().y() // self.TALL)
        if 0 <= i < len(self.rows) and self.rect().contains(e.position().toPoint()):
            self.picked.emit(self.rows[i][3])

    def keyPressEvent(self, e):
        k = e.key()
        if k in (Qt.Key.Key_Down, Qt.Key.Key_Up) and self.rows:
            self._over(max(0, min(len(self.rows) - 1, self._at + (1 if k == Qt.Key.Key_Down else -1))))
            area = self.parent().parent() if self.parent() is not None else None
            if isinstance(area, QScrollArea):
                area.ensureVisible(0, self._at * self.TALL + self.TALL // 2, 0, self.TALL)
        elif k in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space) and 0 <= self._at < len(self.rows):
            self.picked.emit(self.rows[self._at][3])
        else:
            super().keyPressEvent(e)

    def paintEvent(self, e):
        p = QPainter(self)
        first = max(0, e.rect().top() // self.TALL)
        for i in range(first, min(len(self.rows), e.rect().bottom() // self.TALL + 1)):
            icon, text, note, _v = self.rows[i]
            box = QRectF(0, i * self.TALL, self.width(), self.TALL)
            on = i == self._at
            if on:
                p.fillRect(box, _c(T.C.HOVER))
            theme.paint_icon(p, QRectF(10, box.y() + 9, 16, 16), icon, T.C.PRI if on else T.C.TEXT_MED)
            p.setFont(F(8.5))
            wide = p.fontMetrics().horizontalAdvance(note) + 12 if note else 0
            if note:
                p.setPen(_c(T.C.TEXT_DIM))
                p.drawText(box.adjusted(0, 0, -10, 0), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, note)
            p.setFont(F(9.5))
            p.setPen(_c(T.C.WHITE if on else T.C.TEXT))
            room = box.adjusted(36, 0, -wide - 10, 0)
            p.drawText(room, Qt.AlignmentFlag.AlignVCenter, p.fontMetrics().elidedText(text, Qt.TextElideMode.ElideRight, int(room.width())))
        p.end()


class Job(QWidget):
    """What a gesture does: found by searching or by group, or written in words. `changed` whenever the answer does."""
    changed = pyqtSignal()

    def __init__(self, try_it, step: bool = False, parent=None):
        super().__init__(parent)
        self.setStyleSheet("background: transparent;")
        self.key, self._group, self._step = "", "", step
        self._chain: list[list[str]] = []
        self._adding: Job | None = None
        out = QVBoxLayout(self)
        out.setContentsMargins(0, 0, 0, 0)
        out.setSpacing(8)

        # finding one
        self._find = QWidget()
        f = QVBoxLayout(self._find)
        f.setContentsMargins(0, 0, 0, 0)
        f.setSpacing(6)
        self.words = line_edit("Search, or say it in words")
        self.words.setAccessibleName("What it does: search, or say it in words")
        self.words.textChanged.connect(self._typed)
        self.words.returnPressed.connect(self._first)
        row = QHBoxLayout()
        row.setSpacing(8)
        self._back = icon_button("chevron-left", "All groups")
        self._back.clicked.connect(lambda: self._open(""))
        row.addWidget(self._back)
        row.addWidget(self.words, 1)
        self._say = button("Try it", icon="play", h=34)
        self._say.clicked.connect(lambda: try_it("", self.words.text().strip()))
        row.addWidget(self._say)
        f.addLayout(row)
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        area.setFixedHeight(Choices.TALL * 7)
        T.css(area, scroll_qss)
        self.list = Choices()
        self.list.picked.connect(self._picked)
        area.setWidget(self.list)
        area.setAlignment(Qt.AlignmentFlag.AlignTop)
        self._area = area
        f.addWidget(area)
        out.addWidget(self._find)

        # the one that was picked
        self._got = QWidget()
        self._got.setObjectName("Got")
        self._got.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        T.css(self._got, lambda: f"#Got {{ background: {T.C.PRI_GHO}; border: 1px solid {T.C.PRI_DIM}; border-radius: 2px; }}")
        g = QVBoxLayout(self._got)
        g.setContentsMargins(12, 8, 8, 10)
        g.setSpacing(6)
        row = QHBoxLayout()
        row.setSpacing(8)
        self._title = label("", 10, "WHITE", wrap=True, weight=QFont.Weight.Medium)
        row.addWidget(self._title, 1)
        self._try = button("Try it", icon="play", h=30)
        self._try.clicked.connect(lambda: try_it(self.key, self.value))
        row.addWidget(self._try)
        away = icon_button("x", "Pick something else")
        away.clicked.connect(lambda: self.put("", ""))
        row.addWidget(away)
        g.addLayout(row)
        self._note = label("", 8.5, "TEXT_MED", wrap=True)
        g.addWidget(self._note)
        self._value = line_edit("")
        self._value.textChanged.connect(self._valued)
        g.addWidget(self._value)
        self._steps = QVBoxLayout()
        self._steps.setSpacing(4)
        g.addLayout(self._steps)
        out.addWidget(self._got)
        self.put("", "")

    # what it is now
    @property
    def value(self) -> str:
        return "\n".join("=".join(s) for s in self._chain) if self.key == "chain" else self._value.text().strip()

    @property
    def text(self) -> str:
        """In words, for the list and the orb. "" while it is not finished."""
        if not self.key:
            return self.words.text().strip()
        a = gesture_actions.get(self.key)
        if a.needs and not self.value:
            return ""
        if self.key == "press_keys" and self._bad_keys():
            return ""
        return gesture_actions.title(self.key, self.value)

    def _bad_keys(self) -> str:
        try:
            gesture_actions.shortcut(self.value)
        except ValueError as exc:
            return str(exc)
        return ""

    def put(self, key: str, value: str = "", said: str = "") -> None:
        a = gesture_actions.get(key)
        self.key = key if a is not None else ""
        self._find.setVisible(a is None)
        self._got.setVisible(a is not None)
        if a is None:
            self.words.setText(said)
            self._open("")
        else:
            self._title.setText(a.name)
            self._note.setText("Goes on for as long as you hold the sign, and follows your hand." if a.live else
                               f"{a.asks} Jarvis asks you first." if a.asks else a.needs + ":" if a.needs and key != "chain" else "")
            self._note.setVisible(bool(self._note.text()))
            self._try.setVisible(not a.live)
            self._chain = [list(s) for s in gesture_actions.steps(value)] if key == "chain" else []
            self._value.setVisible(bool(a.needs) and key != "chain")
            self._value.setPlaceholderText(a.hint)
            self._value.setText("" if key == "chain" else value)
            self._suggest(key)
            self._show_steps()
        self.changed.emit()

    def _suggest(self, key: str) -> None:
        """Program names complete themselves from what is installed."""
        self._value.setCompleter(None)
        if key not in ("open_app", "toggle_app", "close_app"):
            return
        try:
            from core.win import apps
            names = sorted({n for n, _t in apps.installed()}, key=str.lower)
        except Exception:
            return
        done = QCompleter(names, self._value)
        done.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        done.setFilterMode(Qt.MatchFlag.MatchContains)
        self._value.setCompleter(done)

    def _valued(self) -> None:
        if self.key == "press_keys":
            wrong = self._bad_keys() if self.value else ""
            self._note.setText(wrong or "Which keys:")
        self.changed.emit()

    # searching
    def _rows(self, actions) -> list[tuple]:
        return [(ICON[a.group], a.name, "follows your hand" if a.live and self._group != "live" else "", a.key) for a in actions
                if not (self._step and (a.live or a.key == "chain" or a.asks))]

    def _open(self, group: str) -> None:
        self._group = group
        self._back.setVisible(bool(group))
        if group:
            self.words.blockSignals(True)
            self.words.clear()
            self.words.blockSignals(False)
            self.list.show_rows(self._rows(a for a in gesture_actions.ACTIONS.values() if a.group == group))
            self._area.verticalScrollBar().setValue(0)
            self._say.setEnabled(False)
            self.changed.emit()
        else:
            self._typed()

    def _typed(self) -> None:
        text = self.words.text().strip()
        if self._group and text:
            self._group = ""
            self._back.setVisible(False)
        self._say.setEnabled(bool(text))
        if text:
            rows = self._rows(gesture_actions.search(text, 40))
            if not self._step:
                rows.insert(min(3, len(rows)), ("message-square", f"Say to Jarvis: “{text}”", "", None))
        else:
            many = {}
            for a in gesture_actions.ACTIONS.values():
                many[a.group] = many.get(a.group, 0) + 1
            rows = [(icon, name, str(many[k]), "/" + k) for k, name, icon in gesture_actions.GROUPS
                    if not (self._step and k == "live")]
        self.list.show_rows(rows)
        self._area.verticalScrollBar().setValue(0)
        self.changed.emit()

    def _first(self) -> None:
        if self.list.rows and self.words.text().strip():
            self._picked(self.list.rows[0][3])

    def _picked(self, what) -> None:
        if what is None:                              # in words: it is said already
            self.list.show_rows([("message-square", f"Jarvis is told: “{self.words.text().strip()}”", "", None)])
            self.changed.emit()
        elif what.startswith("/"):
            self._open(what[1:])
        else:
            self.put(what)
            if self._value.isVisible():
                self._value.setFocus()

    # several in a row
    def _show_steps(self) -> None:
        while self._steps.count():
            w = self._steps.takeAt(0).widget()
            if w is not None:
                w.hide()
                w.deleteLater()
        self._adding = None
        if self.key != "chain":
            return
        for i, (k, v) in enumerate(self._chain):
            w = QWidget()
            w.setStyleSheet("background: transparent;")
            h = QHBoxLayout(w)
            h.setContentsMargins(0, 0, 0, 0)
            h.setSpacing(6)
            h.addWidget(label(f"{i + 1}.", 9, "TEXT_DIM"))
            h.addWidget(_short(gesture_actions.title(k, v), 9.5, "TEXT"), 1)
            if i:
                up = icon_button("arrow-up", "Move up", size=26)
                up.clicked.connect(lambda _=False, n=i: self._shift(n))
                h.addWidget(up)
            off = icon_button("x", "Take it out", size=26)
            off.clicked.connect(lambda _=False, n=i: (self._chain.pop(n), self._show_steps(), self.changed.emit()))
            h.addWidget(off)
            self._steps.addWidget(w)
        self._adding = Job(lambda *_a: None, step=True)
        self._adding._say.setText("Add")
        self._adding._say.hide()
        self._adding.changed.connect(self._step_ready)
        self._steps.addWidget(self._adding)
        self._add = button("Add this step", icon="plus", h=30)
        self._add.clicked.connect(self._take_step)
        self._add.hide()
        self._steps.addWidget(self._add)

    def _shift(self, n: int) -> None:
        self._chain[n - 1], self._chain[n] = self._chain[n], self._chain[n - 1]
        self._show_steps()
        self.changed.emit()

    def _step_ready(self) -> None:
        a = self._adding
        if a is None or not a.key:
            return
        if not gesture_actions.get(a.key).needs:
            QTimer.singleShot(0, self._take_step)     # nothing more to ask: it is a step already
        else:
            self._add.setVisible(bool(a.text))

    def _take_step(self) -> None:
        a = self._adding
        if a is not None and a.key and a.text:
            self._chain.append([a.key, a.value])
            self._show_steps()
            self.changed.emit()


def _column() -> tuple[QScrollArea, QVBoxLayout]:
    area = QScrollArea()
    area.setWidgetResizable(True)
    area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    T.css(area, scroll_qss)
    inner = QWidget()
    inner.setStyleSheet("background: transparent;")
    v = QVBoxLayout(inner)
    v.setContentsMargins(0, 0, 10, 0)
    v.setSpacing(8)
    area.setWidget(inner)
    return area, v


class Form(QWidget):
    """Add a gesture, or change one."""
    done = pyqtSignal()

    def __init__(self, page, g=None):
        super().__init__()
        self.page, self.old = page, g
        self._known = g.known if g is not None else ""
        self._made = None                                # a finished Recorder
        self._named = g is not None
        out = QVBoxLayout(self)
        out.setContentsMargins(0, 0, 0, 0)
        out.setSpacing(10)
        head = QHBoxLayout()
        back = icon_button("chevron-left", "Back to the list")
        back.clicked.connect(self._leave)
        head.addWidget(back)
        head.addWidget(label("Change gesture" if g else "New gesture", 13, "WHITE", display=True), 1)
        if g is not None:
            bin_ = icon_button("trash-2", "Delete this gesture", token="RED")
            bin_.clicked.connect(self._delete)
            head.addWidget(bin_)
        out.addLayout(head)
        area, v = _column()
        out.addWidget(area, 1)

        v.addWidget(label("1. The gesture", 9.5, "WHITE", weight=QFont.Weight.Medium))
        self._ways = Segments((("known", "One Jarvis knows"), ("own", "Record my own")), "own" if g is not None and not g.known else "known")
        self._ways.picked.connect(self._way)
        v.addWidget(self._ways, 0, Qt.AlignmentFlag.AlignLeft)
        self._tiles_box = QWidget()
        self._tiles_box.setStyleSheet("background: transparent;")
        flow = FlowLayout(self._tiles_box, 8)
        self._tiles = {}
        for key in my_gestures.FREE:
            t = Tile(key)
            t.picked.connect(self._pick)
            self._tiles[key] = t
            flow.addWidget(t)
        v.addWidget(self._tiles_box)
        self._rec_box = QWidget()
        self._rec_box.setStyleSheet("background: transparent;")
        r = QVBoxLayout(self._rec_box)
        r.setContentsMargins(0, 2, 0, 2)
        r.setSpacing(8)
        self._rec_note = label("", 9, "TEXT_MED", wrap=True)
        r.addWidget(self._rec_note)
        row = QHBoxLayout()
        row.setSpacing(8)
        self._rec_shape = button("Record a shape", icon="hand", h=34)
        self._rec_move = button("Record a movement", icon="activity", h=34)
        self._rec_stop = button("Stop", icon="square", h=34)
        self._rec_shape.clicked.connect(lambda: self._record("shape"))
        self._rec_move.clicked.connect(lambda: self._record("move"))
        self._rec_stop.clicked.connect(self._stop)
        for b in (self._rec_shape, self._rec_move, self._rec_stop):
            row.addWidget(b)
        row.addStretch()
        r.addLayout(row)
        v.addWidget(self._rec_box)
        self._warn = label("", 9, "ACC", wrap=True)
        v.addWidget(self._warn)

        v.addSpacing(8)
        v.addWidget(label("2. What it does", 9.5, "WHITE", weight=QFont.Weight.Medium))
        self._job = Job(self.page.try_it)
        self._command = self._job.words
        v.addWidget(self._job)
        self._follows = label("This one follows your hand, so it needs a sign you can hold, not a movement.", 9, "ACC", wrap=True)
        v.addWidget(self._follows)
        self._repeat = Switch(bool(g and g.repeat))
        self._repeat.setAccessibleName("Again and again while held")
        self._repeat_row = self._option(v, "Again and again while held", self._repeat)
        self._where = line_edit("Every program", h=30)
        self._where.setFixedWidth(170)
        self._where.setAccessibleName("Only in this program")
        self._where.setToolTip("The same sign can do something else in each program. Empty: everywhere.")
        self._where_row = self._option(v, "Only in", self._where)

        v.addSpacing(8)
        v.addWidget(label("3. Its name", 9.5, "WHITE", weight=QFont.Weight.Medium))
        self._name = line_edit("What to call it")
        self._job.changed.connect(self._check)
        self._where.textChanged.connect(self._paint)
        self._name.textEdited.connect(lambda _t: setattr(self, "_named", True))
        self._name.textChanged.connect(self._check)
        v.addWidget(self._name)
        self._hold = self._slider(v, "Hold for", 200, 1500, g.hold_ms if g else my_gestures.HOLD_MS, lambda x: f"{x / 1000:.1f} s")
        self._slack = self._slider(v, "How exact", 70, 140, round((g.slack if g else 1.0) * 100),
                                   lambda x: "Strict" if x < 88 else "Normal" if x <= 112 else "Forgiving")
        v.addStretch()

        row = QHBoxLayout()
        row.addStretch()
        cancel = button("Cancel", h=34)
        cancel.clicked.connect(self._leave)
        row.addWidget(cancel)
        self._save = button("Save gesture", "solid", h=34)
        self._save.clicked.connect(self._keep)
        row.addWidget(self._save)
        out.addLayout(row)
        self._poll = QTimer(self)
        self._poll.timeout.connect(self._watch)
        if g is not None:
            self._name.setText(g.name)
            self._where.setText(g.where)
            self._job.put(g.action, g.value, said=g.command)
        self._way(self._ways_now())

    def _option(self, v, title: str, control: QWidget) -> QWidget:
        box = QWidget()
        box.setStyleSheet("background: transparent;")
        h = QHBoxLayout(box)
        h.setContentsMargins(0, 2, 0, 0)
        h.addWidget(label(title, 9), 1)
        h.addWidget(control)
        v.addWidget(box)
        return box

    def _slider(self, v, title, lo, hi, at, words) -> QSlider:
        from ui import _slider_qss
        box = QWidget()
        box.setStyleSheet("background: transparent;")
        h = QHBoxLayout(box)
        h.setContentsMargins(0, 4, 0, 0)
        h.setSpacing(12)
        name = label(title, 9)
        name.setFixedWidth(70)
        h.addWidget(name)
        s = QSlider(Qt.Orientation.Horizontal)
        s.setFixedHeight(20)
        s.setRange(lo, hi)
        s.setAccessibleName(title)
        T.css(s, _slider_qss)
        val = label("", 9, "TEXT_MED")
        val.setFixedWidth(64)
        s.valueChanged.connect(lambda x: val.setText(words(x)))
        s.setValue(at)
        val.setText(words(s.value()))
        h.addWidget(s, 1)
        h.addWidget(val)
        v.addWidget(box)
        s.box = box
        return s

    # ── the gesture ──────────────────────────────────────────────────────
    def _ways_now(self) -> str:
        return self._ways.values[self._ways._group.checkedId()]

    def _way(self, which: str) -> None:
        self._stop()
        self._tiles_box.setVisible(which == "known")
        self._rec_box.setVisible(which == "own")
        if which == "own" and self._made is None:
            self._rec_note.setText("This one is recorded already. Record again to replace it." if self.old is not None and not self.old.known else
                                   "Hold any shape for a few seconds, or make a movement three times. The picture on the left shows what I see.")
        self._paint()

    def _pick(self, key: str) -> None:
        self._known = key
        if not self._named:
            self._name.setText(my_gestures.FREE[key])
        self._paint()

    def _paint(self) -> None:
        for k, t in self._tiles.items():
            t.set_on(k == self._known)
        g = self._draft()
        own = self._ways_now() == "own"
        self._hold.box.setVisible(g is None or g.kind == "shape")
        self._slack.box.setVisible(own)
        taken = next((x for x in self.page.things.items if not own and self._known and x.known == self._known
                      and x.where.lower() == self._where.text().strip().lower()
                      and (self.old is None or x.id != self.old.id)), None)
        text = f"{taken.name} does this now: {taken.command}. Saving replaces it." if taken else ""
        if own and self._made is not None:
            text = self._made.looks_like(self._others())
        self._warn.setText(text)
        self._warn.setVisible(bool(text))
        self._check()

    def _others(self):
        class Rest:
            items = [x for x in self.page.things.items if self.old is None or x.id != self.old.id]
        return Rest

    def _record(self, kind: str) -> None:
        e = self.page.engine
        if e is None or not getattr(e, "running", False):
            self._rec_note.setText("The camera is not running, so there is nothing to record from.")
            return
        self._made = None
        self._rec = my_gestures.Recorder(kind)
        self.page.stage.recording = self._rec
        e.arm_capture(self._rec.feed)
        self._poll.start(80)
        self._buttons(True)

    def _buttons(self, busy: bool) -> None:
        self._rec_shape.setVisible(not busy)
        self._rec_move.setVisible(not busy)
        self._rec_stop.setVisible(busy)

    def _watch(self) -> None:
        r = self._rec
        self._rec_note.setText(r.note)
        self.page.stage.update()
        if not r.done:
            return
        self._made = r
        self._stop()
        self._rec_note.setText(f"Recorded a {'shape' if r.kind == 'shape' else 'movement'}. Record again if it does not feel right.")
        if not self._named:
            self._name.setText("My shape" if r.kind == "shape" else "My movement")
        self._paint()

    def _stop(self) -> None:
        self._poll.stop()
        if self.page.stage.recording is not None:
            self.page.stage.recording = None
            if self.page.engine is not None:
                self.page.engine.disarm_capture()
        self._buttons(False)

    # ── keeping it ───────────────────────────────────────────────────────
    def _draft(self):
        """The gesture as the form describes it, or None while it has none."""
        G = my_gestures.Gesture
        name, command = self._name.text().strip(), self._job.text
        if self._ways_now() == "known":
            g = G(name, command, known=self._known) if self._known else None
        elif self._made is not None:
            g = self._made.gesture(name, command)
        else:
            o = self.old
            g = G(name, command, kind=o.kind, takes=o.takes, drawing=o.drawing) if o is not None and not o.known else None
        if g is not None:
            g.hold_ms, g.slack = self._hold.value(), self._slack.value() / 100
            g.action, g.value, g.where = self._job.key, self._job.value if self._job.key else "", self._where.text().strip()
            g.repeat = self._repeat.isChecked() and g.kind == "shape" and not g.live
            if self.old is not None:
                g.id, g.on = self.old.id, self.old.on
        return g

    def _check(self) -> None:
        g = self._draft()
        live = gesture_actions.is_live(self._job.key)
        wrong = live and g is not None and g.kind == "move"
        self._follows.setVisible(wrong)
        self._repeat_row.setVisible(not live and (g is None or g.kind == "shape"))
        self._save.setEnabled(g is not None and bool(g.name) and bool(g.command) and not wrong)

    def _keep(self) -> None:
        self.page.things.put(self._draft())
        self._leave()

    def _delete(self) -> None:
        self.page.things.remove(self.old.id)
        self._leave()

    def _leave(self) -> None:
        self._stop()
        self.done.emit()


class GesturesPage(QWidget):
    """`engine()` gives the running gesture engine or None; `run(text)` does what the text says."""

    def __init__(self, engine, run, parent=None, things=None, do=None, mouse=None, keep=None):
        super().__init__(parent)
        self._engine_of, self._run = engine, run
        self._do, self._mouse, self._keep = do, mouse, keep or (lambda key, value: None)
        self.things = things or my_gestures.store()
        self._shown = -1
        self.setObjectName("Gestures")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        T.css(self, lambda: f"#Gestures {{ background: {T.C.BG}; }}")
        out = QVBoxLayout(self)
        out.setContentsMargins(T.pad(28), T.pad(22), T.pad(28), T.pad(22))
        out.setSpacing(14)
        head = QHBoxLayout()
        head.setSpacing(12)
        head.addWidget(label("Gestures", 15, "WHITE", display=True))
        head.addStretch()
        head.addWidget(label("Camera picture", 9, "TEXT_MED"))
        self._picture = Switch(True)
        self._picture.setAccessibleName("Show the camera picture behind the hand")
        self._picture.toggled.connect(lambda _on: self._attach())
        head.addWidget(self._picture)
        out.addLayout(head)
        self._body = body = QHBoxLayout()
        body.setSpacing(20)
        self.stage = Stage()
        body.addWidget(self.stage, 1)
        self._side = QStackedWidget()
        self._side.setFixedWidth(SIDE)
        self._list = QWidget()
        self._side.addWidget(self._list)
        v = QVBoxLayout(self._list)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(10)
        row = QHBoxLayout()
        row.addWidget(label("Yours", 11, "WHITE", display=True), 1)
        add = button("Add gesture", "solid", h=34, icon="plus")
        add.clicked.connect(lambda: self.open_form())
        row.addWidget(add)
        v.addLayout(row)
        area, inner = _column()
        inner.addWidget(self._mouse_card())
        self._rows = QVBoxLayout()
        self._rows.setSpacing(8)
        inner.addLayout(self._rows, 1)
        v.addWidget(area, 1)
        body.addWidget(self._side)
        out.addLayout(body, 1)
        self._tmr = QTimer(self)
        self._tmr.timeout.connect(self._refresh)
        self._refresh()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        narrow = self.width() < NARROW                   # no room side by side: the camera goes above the list
        if narrow != (self._body.direction() == QHBoxLayout.Direction.TopToBottom):
            self._body.setDirection(QHBoxLayout.Direction.TopToBottom if narrow else QHBoxLayout.Direction.LeftToRight)
            self._side.setMinimumWidth(0 if narrow else SIDE)
            self._side.setMaximumWidth(16777215 if narrow else SIDE)
            self._body.setStretch(1, 1 if narrow else 0)

    @property
    def engine(self):
        return self._engine_of()

    def _attach(self) -> None:
        self.stage.attach(self.engine, self._picture.isChecked())

    def showEvent(self, e):
        super().showEvent(e)
        self._refresh()
        self._attach()
        self._practise(isinstance(self._side.currentWidget(), Form))
        self._tmr.start(1000)

    def hideEvent(self, e):
        super().hideEvent(e)
        self._tmr.stop()
        form = self._side.currentWidget()
        if isinstance(form, Form):
            form._stop()
        self._practise(False)
        self.stage.detach()

    # ── the hand mouse ───────────────────────────────────────────────────
    MOUSE = (("Point", "An open hand. Slow is fine, fast goes far"), ("Click and drag", "Thumb and index finger. Twice to double-click"),
             ("Right click", "Thumb and middle finger"), ("Hold the window", "Thumb and ring finger. Let go mid-swing to throw it"),
             ("Stretch the window", "Hold it, and pinch and pull with the other hand"), ("Middle click", "Thumb and little finger"),
             ("Scroll", "Two fingers up, thumb in. Flick to roll on"))

    def _mouse_card(self) -> QWidget:
        w = QWidget()
        w.setObjectName("Mouse")
        w.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        T.css(w, lambda: f"#Mouse {{ background: {T.C.PANEL}; border: 1px solid {T.C.BORDER}; border-radius: 2px; }}")
        v = QVBoxLayout(w)
        v.setContentsMargins(12, 10, 12, 12)
        v.setSpacing(8)
        h = QHBoxLayout()
        text = QVBoxLayout()
        text.setSpacing(1)
        text.addWidget(label("Hand mouse", 11, "WHITE", display=True))
        self._mouse_note = label("", 8.5, "TEXT_MED", wrap=True)
        text.addWidget(self._mouse_note)
        h.addLayout(text, 1)
        self._mouse_on = Switch(False)
        self._mouse_on.setAccessibleName("Hand mouse on or off")
        self._mouse_on.toggled.connect(self._set_mouse)
        h.addWidget(self._mouse_on)
        v.addLayout(h)
        self._mouse_more = QWidget()
        self._mouse_more.setStyleSheet("background: transparent;")
        m = QVBoxLayout(self._mouse_more)
        m.setContentsMargins(0, 0, 0, 0)
        m.setSpacing(6)
        for name, how in self.MOUSE:
            line = QHBoxLayout()
            line.setSpacing(10)
            t = label(name, 9)
            t.setFixedWidth(112)
            t.setAlignment(Qt.AlignmentFlag.AlignTop)
            line.addWidget(t)
            line.addWidget(label(how, 8.5, "TEXT_MED", wrap=True), 1)
            m.addLayout(line)
        from ui import _slider_qss
        line = QHBoxLayout()
        line.setSpacing(10)
        t = label("Speed", 9)
        t.setFixedWidth(112)
        line.addWidget(t)
        self._pace = QSlider(Qt.Orientation.Horizontal)
        self._pace.setFixedHeight(20)
        self._pace.setRange(40, 250)
        self._pace.setValue(100)
        self._pace.setAccessibleName("Hand mouse speed")
        T.css(self._pace, _slider_qss)
        self._pace.valueChanged.connect(self._tune)
        self._pace.sliderReleased.connect(lambda: self._keep("hand_mouse_speed", self._pace.value() / 100))
        line.addWidget(self._pace, 1)
        m.addLayout(line)
        line = QHBoxLayout()
        line.addWidget(label("The page goes with the hand", 9), 1)
        self._natural = Switch(True)
        self._natural.setAccessibleName("The page goes with the hand when scrolling")
        self._natural.toggled.connect(lambda on: (self._tune(), self._keep("hand_mouse_natural", bool(on))))
        line.addWidget(self._natural)
        m.addLayout(line)
        v.addWidget(self._mouse_more)
        return w

    @property
    def _mouse_of(self):
        return getattr(self.engine, "mouse", None)

    def _tune(self, *_a) -> None:
        m = self._mouse_of
        if m is not None:
            m.sensitivity, m.natural = self._pace.value() / 100, self._natural.isChecked()

    def _set_mouse(self, on: bool) -> None:
        m = self._mouse_of
        if self._mouse is not None and m is not None and m.on != bool(on):
            self._mouse(bool(on))
        self.sync_mouse()

    def sync_mouse(self) -> None:
        """Show what is so: it can be switched by a gesture or by voice too."""
        m = self._mouse_of
        for w, at in ((self._mouse_on, m is not None and m.on), (self._natural, m is None or m.natural)):
            if w.isChecked() != at:
                w.blockSignals(True)
                w.setChecked(at)
                w.blockSignals(False)
                w._land()
        if m is not None and not self._pace.isSliderDown() and self._pace.value() != round(m.sensitivity * 100):
            self._pace.blockSignals(True)
            self._pace.setValue(round(m.sensitivity * 100))
            self._pace.blockSignals(False)
        self._mouse_on.setEnabled(m is not None)
        self._mouse_note.setText("Works on a Windows PC, with the camera on." if m is None else
                                 "Your hand moves the pointer now. Move the real mouse to take over." if m.on else
                                 "Point, click, drag and scroll with your hand in the air.")

    def add_starter(self) -> None:
        """The ready-made set, on the signs that have no job yet."""
        have = {g.known for g in self.things.items if g.known}
        for sign, key, value in gesture_actions.STARTER:
            if sign not in have:
                self.things.put(my_gestures.Gesture(my_gestures.FREE[sign], gesture_actions.title(key, value), known=sign, action=key, value=value))
        self._refresh()

    def try_it(self, key: str, value: str) -> None:
        if not key:
            self.run_text(value)
        elif self._do is not None:
            self._do(key, value)

    def run_text(self, text: str) -> None:
        if text:
            threading.Thread(target=self._run, args=(text,), daemon=True).start()

    def open_form(self, g=None, record: str = "") -> None:
        self._close_form()
        f = Form(self, g)
        f.done.connect(self._close_form)
        self._side.addWidget(f)
        self._side.setCurrentWidget(f)
        self._practise(True)
        if record:
            f._ways.set_value("own")
            f._way("own")

    def _practise(self, on: bool) -> None:
        """While a gesture is being made or changed, the hand is read but nothing is run."""
        w = getattr(self.engine, "mine", None)
        if w is not None:
            w.practice = on

    def _close_form(self) -> None:
        self._practise(False)
        w = self._side.widget(1)
        if w is not None:
            w._stop()
            self._side.removeWidget(w)
            w.deleteLater()
        self._side.setCurrentWidget(self._list)
        self._refresh()

    def _refresh(self) -> None:
        if self.stage._engine is not self.engine and self.isVisible():
            self._attach()                               # gestures were switched on or off while this was open
        self.sync_mouse()
        if self._shown == self.things.version:
            return
        self._shown = self.things.version
        while self._rows.count():
            w = self._rows.takeAt(0).widget()
            if w is not None:
                w.deleteLater()
        for g in self.things.items:
            r = Line(g, self._switch)
            r.edit.connect(self.open_form)
            self._rows.addWidget(r)
        if not self.things.items:
            self._rows.addWidget(label(f"None yet. Add one, or start with the ready-made set. There are {len(gesture_actions.ACTIONS)} things "
                                       "to choose from, and anything you can say to Jarvis works too.", 9, "TEXT_MED", wrap=True))
        have = {g.known for g in self.things.items}
        if any(sign not in have for sign, _k, _v in gesture_actions.STARTER):
            b = button("Add the ready-made set", h=32, icon="sparkles")
            b.setToolTip("\n".join(f"{my_gestures.FREE[s]}: {gesture_actions.title(k, v)}" for s, k, v in gesture_actions.STARTER if s not in have))
            b.clicked.connect(self.add_starter)
            self._rows.addWidget(b)
        self._rows.addSpacing(10)
        self._rows.addWidget(label("Built in", 11, "WHITE", display=True))
        for i, (name, how, does) in enumerate(my_gestures.BUILT_IN):
            if i:
                self._rows.addWidget(rule())
            w = QWidget()
            w.setStyleSheet("background: transparent;")
            v = QVBoxLayout(w)
            v.setContentsMargins(0, 4, 0, 4)
            v.setSpacing(1)
            v.addWidget(label(f"{name}: {does[0].lower() + does[1:]}", 9, "TEXT", wrap=True))
            v.addWidget(label(how, 8.5, "TEXT_DIM", wrap=True))
            self._rows.addWidget(w)
        self._rows.addStretch()

    def _switch(self, g, on: bool) -> None:
        g.on = bool(on)
        self.things.put(g)
        self._shown = self.things.version                # the switch shows it already
