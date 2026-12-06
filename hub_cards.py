"""Shared pieces for the hub's card-based tabs (Skills, Planner).

GlassCard paints the same glass the heads-up cards use -- gradient body, top
highlight, accent edge -- and eases a glow in on hover. One class-level timer
drives every card's hover fade and stops as soon as no card is fading, so a
page of fifty cards costs nothing at rest.
"""
from __future__ import annotations

import math

from PyQt6.QtCore import QPoint, QPointF, QRect, QRectF, QSize, Qt, QTimer
from PyQt6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath, QPen, QRadialGradient
from PyQt6.QtWidgets import QLabel, QLayout, QLineEdit, QPushButton, QWidget

from hub_fonts import F


def C():
    from ui import C as _C
    return _C


def rgba(hexc: str, a: int) -> str:
    """'#00d4ff', 40 -> 'rgba(0,212,255,0.16)' for stylesheets."""
    c = QColor(hexc)
    return f"rgba({c.red()},{c.green()},{c.blue()},{a / 255:.3f})"


def qc(hexc: str, a: int = 255) -> QColor:
    c = QColor(hexc)
    c.setAlpha(a)
    return c


class GlassCard(QWidget):
    _live: set = set()
    _tick: QTimer | None = None

    def __init__(self, parent=None, accent: str | None = None, radius: float = 12):
        super().__init__(parent)
        self.accent = accent
        self.radius = radius
        self.hover = 0.0
        self._want = 0.0
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)

    # ── hover glow, eased by one shared timer ───────────────────────────────
    @classmethod
    def _step_all(cls) -> None:
        done = []
        for card in list(cls._live):
            try:
                card.hover += (card._want - card.hover) * 0.25
                if abs(card._want - card.hover) < 0.02:
                    card.hover = card._want
                    done.append(card)
                card.update()
            except RuntimeError:                       # deleted under us
                done.append(card)
        for card in done:
            cls._live.discard(card)
        if not cls._live and cls._tick is not None:
            cls._tick.stop()

    def _animate(self, want: float) -> None:
        self._want = want
        GlassCard._live.add(self)
        if GlassCard._tick is None:
            GlassCard._tick = QTimer()
            GlassCard._tick.timeout.connect(GlassCard._step_all)
        if not GlassCard._tick.isActive():
            GlassCard._tick.start(16)

    def enterEvent(self, e):
        self._animate(1.0)
        super().enterEvent(e)

    def leaveEvent(self, e):
        self._animate(0.0)
        super().leaveEvent(e)

    def paintEvent(self, _):
        c = C()
        col = QColor(self.accent or c.PRI)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(3, 3, -3, -3)
        h = self.hover
        if h > 0.01:                                      # soft outer glow
            for k in range(3):
                g = QColor(col); g.setAlpha(int(40 * h * (1 - k / 3)))
                p.setPen(QPen(g, 2)); p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawRoundedRect(r.adjusted(-k, -k, k, k), self.radius + k, self.radius + k)
        path = QPainterPath(); path.addRoundedRect(r, self.radius, self.radius)
        body = QLinearGradient(r.topLeft(), r.bottomRight())
        body.setColorAt(0, QColor(10, 30, 44, 215 + int(25 * h)))
        body.setColorAt(1, QColor(2, 10, 16, 228))
        p.fillPath(path, body)
        wash = QRadialGradient(QPointF(r.left() + 30, r.top() + 24), max(r.width(), 60) * 0.8)
        wash.setColorAt(0, qc(col.name(), int(22 + 30 * h))); wash.setColorAt(1, qc(col.name(), 0))
        p.fillPath(path, wash)
        hl = QLinearGradient(r.left(), 0, r.right(), 0)
        for x, a in ((0, 0), (0.3, 55), (0.7, 20), (1, 0)):
            hl.setColorAt(x, QColor(255, 255, 255, a))
        p.setPen(QPen(hl, 1))
        p.drawLine(QPointF(r.left() + self.radius, r.top() + 0.5), QPointF(r.right() - self.radius, r.top() + 0.5))
        p.setPen(QPen(qc(col.name(), int(60 + 120 * h)), 1)); p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(path)
        p.end()                                   # subclasses paint on top with their own painter


# ── small styled building blocks ─────────────────────────────────────────────
def label(text: str, size: float = 9, color: str | None = None, display: bool = False, mono: bool = False,
          wrap: bool = False) -> QLabel:
    w = QLabel(text)
    w.setFont(F(size, display=display, mono=mono))
    w.setWordWrap(wrap)
    w.setStyleSheet(f"color: {color or C().TEXT}; background: transparent;")
    return w


def button(text: str, kind: str = "ghost", accent: str | None = None, h: int = 26) -> QPushButton:
    c = C()
    a = accent or c.PRI
    b = QPushButton(text)
    b.setFont(F(8))
    b.setFixedHeight(h)
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    if kind == "solid":
        b.setStyleSheet(f"QPushButton {{ color: #ffffff; background: {rgba(a, 70)};"
                        f" border: 1px solid {a}; border-radius: {h // 2}px; padding: 0 12px; }}"
                        f"QPushButton:hover {{ background: {rgba(a, 120)}; }}")
    else:
        b.setStyleSheet(f"QPushButton {{ color: {c.TEXT}; background: rgba(255,255,255,0.04);"
                        f" border: 1px solid {c.BORDER_B}; border-radius: {h // 2}px; padding: 0 10px; }}"
                        f"QPushButton:hover {{ color: #ffffff; border-color: {a}; background: {rgba(a, 40)}; }}"
                        f"QPushButton:checked {{ color: #ffffff; border-color: {a}; background: {rgba(a, 60)}; }}")
    return b


def line_edit(placeholder: str) -> QLineEdit:
    c = C()
    e = QLineEdit()
    e.setPlaceholderText(placeholder)
    e.setFont(F(9.5))
    e.setFixedHeight(32)
    e.setStyleSheet(f"QLineEdit {{ background: rgba(0,0,0,0.35); color: {c.WHITE}; border: 1px solid {c.BORDER_B};"
                    f" border-radius: 9px; padding: 0 12px; }} QLineEdit:focus {{ border-color: {c.PRI}; }}")
    return e


def scroll_qss() -> str:
    c = C()
    return ("QScrollArea { background: transparent; border: none; } QScrollArea > QWidget > QWidget { background: transparent; }"
            f"QScrollBar:vertical {{ background: transparent; width: 6px; margin: 2px; }}"
            f"QScrollBar::handle:vertical {{ background: {c.BORDER_B}; border-radius: 3px; min-height: 30px; }}"
            "QScrollBar::add-line, QScrollBar::sub-line { height: 0; } QScrollBar::add-page, QScrollBar::sub-page { background: none; }")


class FlowLayout(QLayout):
    """Lays widgets left to right and wraps to a new line when out of room
    (chips that must never be squeezed until their text is clipped)."""

    def __init__(self, parent=None, spacing: int = 6):
        super().__init__(parent)
        self._items: list = []
        self._sp = spacing
        self.setContentsMargins(0, 0, 0, 0)

    def addItem(self, item):
        self._items.append(item)

    def count(self):
        return len(self._items)

    def itemAt(self, i):
        return self._items[i] if 0 <= i < len(self._items) else None

    def takeAt(self, i):
        return self._items.pop(i) if 0 <= i < len(self._items) else None

    def expandingDirections(self):
        return Qt.Orientation(0)

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, w):
        return self._lay(QRect(0, 0, w, 0), dry=True)

    def setGeometry(self, rect):
        super().setGeometry(rect)
        self._lay(rect, dry=False)

    def sizeHint(self):
        return self.minimumSize()

    def minimumSize(self):
        s = QSize()
        for it in self._items:
            s = s.expandedTo(it.minimumSize())
        return s

    def _lay(self, rect, dry: bool) -> int:
        x, y, line = rect.x(), rect.y(), 0
        for it in self._items:
            hint = it.sizeHint()
            if x + hint.width() > rect.right() + 1 and line > 0:
                x, y, line = rect.x(), y + line + self._sp, 0
            if not dry:
                it.setGeometry(QRect(QPoint(x, y), hint))
            x += hint.width() + self._sp
            line = max(line, hint.height())
        return y + line - rect.y()


class HoloFrame(QWidget):
    """An instrument frame for a hub panel: glass, glowing corner brackets, a
    title strip with a live pip, and a glint that sweeps the top edge.

    One class timer serves every frame; it repaints only each frame's title
    strip, at 20 fps, and only while a frame is on screen.
    """
    HEAD = 24
    _frames: set = set()
    _tick: QTimer | None = None

    def __init__(self, title: str, glyph: str = "◆", parent=None, accent: str | None = None):
        super().__init__(parent)
        from PyQt6.QtWidgets import QVBoxLayout
        import time as _t
        self.title, self.glyph, self.accent = title, glyph, accent
        self._t0 = _t.monotonic() + (hash(title) % 1000) / 300.0     # frames glint out of step
        self.body = QVBoxLayout(self)
        self.body.setContentsMargins(10, self.HEAD + 6, 10, 10)
        self.body.setSpacing(6)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)

    @classmethod
    def _step(cls) -> None:
        live = [f for f in list(cls._frames) if f.isVisible()]
        for f in live:
            try:
                f.update(QRect(0, 0, f.width(), cls.HEAD + 2))
            except RuntimeError:
                cls._frames.discard(f)
        if not live and cls._tick is not None:
            cls._tick.stop()

    def showEvent(self, e):
        HoloFrame._frames.add(self)
        if HoloFrame._tick is None:
            HoloFrame._tick = QTimer()
            HoloFrame._tick.timeout.connect(HoloFrame._step)
        if not HoloFrame._tick.isActive():
            HoloFrame._tick.start(50)
        super().showEvent(e)

    def hideEvent(self, e):
        HoloFrame._frames.discard(self)
        super().hideEvent(e)

    def paintEvent(self, ev):
        import time as _t
        c = C()
        col = QColor(self.accent or c.PRI)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        full = ev.rect().height() > self.HEAD + 4                   # a strip repaint skips the body
        if full:
            path = QPainterPath(); path.addRoundedRect(r, 8, 8)
            body = QLinearGradient(r.topLeft(), r.bottomLeft())
            body.setColorAt(0, QColor(8, 24, 34, 200)); body.setColorAt(1, QColor(2, 9, 14, 210))
            p.fillPath(path, body)
            p.setPen(QPen(qc(col.name(), 55), 1)); p.setBrush(Qt.BrushStyle.NoBrush); p.drawPath(path)
            arm = 14                                                   # corner brackets
            p.setPen(QPen(qc(col.name(), 210), 1.6))
            for (x, y, dx, dy) in ((r.left(), r.top(), 1, 1), (r.right(), r.top(), -1, 1),
                                   (r.left(), r.bottom(), 1, -1), (r.right(), r.bottom(), -1, -1)):
                p.drawLine(QPointF(x, y + dy * 6), QPointF(x, y + dy * arm))
                p.drawLine(QPointF(x + dx * 6, y), QPointF(x + dx * arm, y))
        # title strip
        hr = QRectF(r.left() + 1, r.top() + 1, r.width() - 2, self.HEAD)
        strip = QLinearGradient(hr.left(), 0, hr.right(), 0)
        strip.setColorAt(0, qc(col.name(), 46)); strip.setColorAt(0.6, qc(col.name(), 8)); strip.setColorAt(1, qc(col.name(), 0))
        p.fillRect(hr.adjusted(0, 0, 0, -1), QColor(5, 16, 24))
        p.fillRect(hr.adjusted(0, 0, 0, -1), strip)
        under = QLinearGradient(hr.left(), 0, hr.right(), 0)
        under.setColorAt(0, qc(col.name(), 200)); under.setColorAt(0.5, qc(col.name(), 60)); under.setColorAt(1, qc(col.name(), 0))
        p.setPen(QPen(under, 1)); p.drawLine(QPointF(hr.left() + 6, hr.bottom()), QPointF(hr.right() - 6, hr.bottom()))
        p.setFont(F(7.5, mono=True)); p.setPen(qc(col.name(), 235))
        p.drawText(hr.adjusted(12, 0, -30, 0), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                   f"{self.glyph}  {self.title}")
        now = _t.monotonic() - self._t0
        pip = 0.5 + 0.5 * math.sin(now * 3.0)                          # live pip
        g = QRadialGradient(QPointF(hr.right() - 14, hr.center().y()), 7)
        g.setColorAt(0, qc(col.name(), int(140 + 115 * pip))); g.setColorAt(1, qc(col.name(), 0))
        p.setPen(Qt.PenStyle.NoPen); p.setBrush(g); p.drawEllipse(QPointF(hr.right() - 14, hr.center().y()), 7, 7)
        ph = (now % 4.5) / 1.4                                         # a glint every 4.5 s, 1.4 s long
        if ph < 1.0:
            gx = hr.left() + (hr.width() + 120) * ph - 60
            gl = QLinearGradient(gx - 60, 0, gx + 60, 0)
            gl.setColorAt(0, qc("#ffffff", 0)); gl.setColorAt(0.5, qc("#ffffff", 150)); gl.setColorAt(1, qc("#ffffff", 0))
            p.setPen(QPen(gl, 1.4)); p.drawLine(QPointF(max(hr.left() + 6, gx - 60), hr.bottom()),
                                                 QPointF(min(hr.right() - 6, gx + 60), hr.bottom()))
        p.end()
