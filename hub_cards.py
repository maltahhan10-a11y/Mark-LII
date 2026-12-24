"""Shared pieces of the interface: cards, panels, buttons, fields.

Everything is flat: one surface, one hairline border, colour only where it
means something. Styles are built from the tokens of the class `C` in ui.py
so a change of theme can rewrite them in place (see theme.swapper).
"""
from __future__ import annotations

from PyQt6.QtCore import QPoint, QRect, QRectF, QSize, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QPainter, QPen
from PyQt6.QtWidgets import (QAbstractButton, QButtonGroup, QHBoxLayout, QLabel, QLayout, QLineEdit, QPushButton,
                             QScrollArea, QVBoxLayout, QWidget)

import theme
from hub_fonts import F
from hub_theme import css

RADIUS = 10


def C():
    return theme.C


def rgba(hexc: str, a: int) -> str:
    """'#00d4ff', 40 -> 'rgba(0,212,255,0.157)' for stylesheets."""
    c = QColor(hexc)
    return f"rgba({c.red()},{c.green()},{c.blue()},{a / 255:.3f})"


def qc(hexc: str, a: int = 255) -> QColor:
    c = QColor(hexc)
    c.setAlpha(a)
    return c


class GlassCard(QWidget):
    """A card. The border eases towards the accent under the pointer; one
    shared timer drives every card and stops when none is changing."""
    _live: set = set()
    _tick: QTimer | None = None

    def __init__(self, parent=None, accent: str | None = None, radius: float = RADIUS):
        super().__init__(parent)
        self.accent = accent
        self.radius = radius
        self.hover = 0.0
        self._want = 0.0
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)

    @classmethod
    def _step_all(cls) -> None:
        done = []
        for card in list(cls._live):
            try:
                card.hover += (card._want - card.hover) * 0.3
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
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        p.setBrush(QColor(c.PANEL))
        p.setPen(QPen(QColor(theme.mix(c.BORDER, c.BORDER_B, self.hover)), 1))
        p.drawRoundedRect(r, self.radius, self.radius)
        p.end()                                   # subclasses paint on top with their own painter


# ── small styled building blocks ─────────────────────────────────────────────
def label(text: str, size: float = 9, color: str | None = None, display: bool = False, mono: bool = False,
          wrap: bool = False, weight=None) -> QLabel:
    """`color` is a palette name ("TEXT_DIM") or a hex colour."""
    w = QLabel(text)
    w.setFont(F(size, weight, display=display, mono=mono))
    w.setWordWrap(wrap)
    w.setStyleSheet(f"color: {getattr(C(), color or 'TEXT', color)}; background: transparent; border: none;")
    return w


def button_qss(kind: str = "ghost", radius: int = 7, align: str = "center") -> str:
    """solid: the one thing to do here. ghost: everything else. quiet: no
    frame until pointed at. danger: takes something away. on: a switch that is on."""
    c = C()
    base = f"border-radius: {radius}px; padding: 0 12px; text-align: {align};"
    look = {
        "solid": (c.FILL, c.ON_FILL, c.FILL, theme.mix(c.FILL, c.ON_FILL, 0.12), c.ON_FILL),
        "ghost": (c.PANEL, c.TEXT, c.BORDER_A, c.HOVER, c.WHITE),
        "quiet": ("transparent", c.TEXT_MED, "transparent", c.HOVER, c.WHITE),
        "danger": (c.PANEL, c.RED, c.BORDER_A, theme.mix(c.PANEL, c.RED, 0.12), c.RED),
        "on": (c.PRI_GHO, c.PRI, c.PRI_DIM, c.PRI_GHO, c.PRI),
    }[kind]
    bg, fg, line, bg_h, fg_h = look
    return (f"QPushButton {{ color: {fg}; background: {bg}; border: 1px solid {line}; {base} }}"
            f"QPushButton:hover {{ color: {fg_h}; background: {bg_h}; }}"
            f"QPushButton:focus {{ border: 1px solid {c.PRI}; }}"
            f"QPushButton:checked {{ color: {c.PRI}; background: {c.PRI_GHO}; border-color: {c.PRI_DIM}; }}"
            f"QPushButton:disabled {{ color: {c.TEXT_DIM}; background: {c.PANEL2}; border-color: {c.BORDER}; }}")


def button(text: str, kind: str = "ghost", accent: str | None = None, h: int = 30, icon: str = "",
           align: str = "center") -> QPushButton:
    b = QPushButton(text)
    b.setFont(F(9, QFont.Weight.Medium))
    b.setFixedHeight(h)
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    b.setStyleSheet(button_qss(kind, align=align))
    if icon:
        theme.set_icon(b, icon, {"solid": "ON_FILL", "danger": "RED", "on": "PRI"}.get(kind, "TEXT_MED"), 15)
    return b


def icon_button(icon: str, tip: str, size: int = 30, kind: str = "quiet", token: str = "TEXT_MED") -> QPushButton:
    b = QPushButton()
    b.setFixedSize(size, size)
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    b.setToolTip(tip)
    b.setAccessibleName(tip)
    b.setStyleSheet(button_qss(kind).replace("padding: 0 12px", "padding: 0"))
    theme.set_icon(b, icon, "ON_FILL" if kind == "solid" else token, 16)
    return b


def field_qss(cls: str = "QLineEdit", radius: int = 7) -> str:
    c = C()
    return (f"{cls} {{ background: {c.PANEL2}; color: {c.WHITE}; border: 1px solid {c.BORDER_A}; border-radius: {radius}px;"
            f" padding: 0 10px; selection-background-color: {c.FILL}; selection-color: {c.ON_FILL}; }}"
            f"{cls}:hover {{ border-color: {c.BORDER_B}; }} {cls}:focus {{ border-color: {c.PRI}; }}")


def line_edit(placeholder: str, h: int = 34) -> QLineEdit:
    e = QLineEdit()
    e.setPlaceholderText(placeholder)
    e.setFont(F(9.5))
    e.setFixedHeight(h)
    e.setStyleSheet(field_qss())
    return e


def dialog_qss(name: str) -> str:
    """The surface of a floating dialog. `name` is the widget's class."""
    c = C()
    return (f"{name} {{ background: {c.PANEL}; border: 1px solid {c.BORDER_B}; border-radius: 12px; }}"
            f"{name} QWidget {{ background: transparent; }}")          # rows show the dialog, not the page behind it


def dialog_head(lay, title: str, icon: str, on_close=None) -> QHBoxLayout:
    """Icon, title and a close button: the same first row on every dialog."""
    row = QHBoxLayout()
    row.setSpacing(10)
    mark = QLabel()
    mark.setStyleSheet("background: transparent; border: none;")
    theme.set_icon(mark, icon, "PRI", 18)
    row.addWidget(mark)
    row.addWidget(label(title, 12, C().WHITE, display=True))
    row.addStretch()
    if on_close is not None:
        x = icon_button("x", "Close", 28)
        x.clicked.connect(on_close)
        row.addWidget(x)
    lay.addLayout(row)
    lay.addSpacing(6)
    return row


def scroll_qss() -> str:
    c = C()
    return ("QScrollArea { background: transparent; border: none; } QScrollArea > QWidget > QWidget { background: transparent; }"
            "QScrollBar:vertical { background: transparent; width: 8px; margin: 2px; }"
            f"QScrollBar::handle:vertical {{ background: {c.BORDER_B}; border-radius: 2px; min-height: 30px; }}"
            "QScrollBar::add-line, QScrollBar::sub-line { height: 0; } QScrollBar::add-page, QScrollBar::sub-page { background: none; }")


class Switch(QAbstractButton):
    """On or off. The knob slides across rather than jumping."""

    def __init__(self, on: bool = False, name: str = "", parent=None):
        super().__init__(parent)
        self.setCheckable(True)
        self.setChecked(on)
        self.setFixedSize(38, 22)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAccessibleName(name)
        self._at = float(on)
        self._tmr = QTimer(self)
        self._tmr.setInterval(16)
        self._tmr.timeout.connect(self._step)
        self.toggled.connect(lambda _on: self._tmr.start() if self.isVisible() else self._land())

    def _land(self) -> None:
        self._at = float(self.isChecked())
        self._tmr.stop()
        self.update()

    def _step(self) -> None:
        want = float(self.isChecked())
        self._at += (want - self._at) * 0.35
        if abs(want - self._at) < 0.02:
            return self._land()
        self.update()

    def paintEvent(self, _):
        c, t = C(), self._at
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        p.setPen(QPen(QColor(c.PRI if self.hasFocus() else theme.mix(c.BORDER_B, c.FILL, t)), 1))
        p.setBrush(QColor(theme.mix(c.BAR_BG, c.FILL, t)))
        p.drawRoundedRect(r, r.height() / 2, r.height() / 2)
        d = r.height() - 6
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(theme.mix(c.TEXT_MED, c.ON_FILL, t)))
        p.drawEllipse(QRectF(r.left() + 3 + (r.width() - d - 6) * t, r.top() + 3, d, d))
        p.end()


class Segments(QWidget):
    """One choice out of a few, all in view."""
    picked = pyqtSignal(object)

    def __init__(self, options, value, parent=None):
        super().__init__(parent)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(3, 3, 3, 3)
        lay.setSpacing(2)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        css(self, lambda: f"Segments {{ background: {C().DARK}; border: 1px solid {C().BORDER}; border-radius: 8px; }}")
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)
        self.values = []
        for i, (v, text) in enumerate(options):
            b = QPushButton(text)
            b.setCheckable(True)
            b.setFont(F(8.5, QFont.Weight.Medium))
            b.setFixedHeight(24)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setChecked(v == value)
            css(b, lambda: f"QPushButton {{ color: {C().TEXT_MED}; background: transparent; border: none; border-radius: 6px; padding: 0 12px; }}"
                           f"QPushButton:hover {{ color: {C().WHITE}; }} QPushButton:checked {{ color: {C().WHITE}; background: {C().HOVER}; }}")
            self._group.addButton(b, i)
            self.values.append(v)
            lay.addWidget(b)
        self._group.idClicked.connect(lambda i: self.picked.emit(self.values[i]))

    def set_value(self, v) -> None:
        if v in self.values:
            self._group.button(self.values.index(v)).setChecked(True)


def rule() -> QWidget:
    w = QWidget()
    w.setFixedHeight(1)
    w.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
    css(w, lambda: f"background: {C().BORDER};")
    return w


def row(title: str, detail: str, control: QWidget | None) -> QWidget:
    """A setting: what it is on the left, the control on the right."""
    w = QWidget()
    w.setStyleSheet("background: transparent;")
    h = QHBoxLayout(w)
    h.setContentsMargins(0, 8, 0, 8)
    h.setSpacing(18)
    v = QVBoxLayout()
    v.setSpacing(2)
    v.addWidget(label(title, 9, weight=QFont.Weight.Medium))
    if detail:
        v.addWidget(label(detail, 8, "TEXT_DIM", wrap=True))
    h.addLayout(v, 1)
    if control is not None:
        h.addWidget(control, 0, Qt.AlignmentFlag.AlignVCenter)
    return w


class Page(QWidget):
    """A panel made of rows: a title, one line on what it is for, and a scrolling column."""

    def __init__(self, title: str, detail: str = "", width: int = 760, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setObjectName("Page")
        css(self, lambda: f"QWidget#Page {{ background: {C().BG}; }}")
        out = QVBoxLayout(self)
        out.setContentsMargins(0, 0, 0, 0)
        area = QScrollArea()
        area.setWidgetResizable(True)
        css(area, scroll_qss)
        inner = QWidget()
        inner.setStyleSheet("background: transparent;")
        h = QHBoxLayout(inner)
        h.setContentsMargins(32, 24, 32, 24)
        col = QWidget()
        col.setMaximumWidth(width)
        col.setStyleSheet("background: transparent;")
        self.col = QVBoxLayout(col)
        self.col.setContentsMargins(0, 0, 0, 0)
        self.col.setSpacing(8)
        h.addStretch(1)
        h.addWidget(col, 20)
        h.addStretch(1)
        area.setWidget(inner)
        out.addWidget(area)
        self.col.addWidget(label(title, 15, "WHITE", display=True))
        if detail:
            self.col.addWidget(label(detail, 9, "TEXT_MED", wrap=True))
        self.col.addSpacing(8)

    def section(self, text: str, detail: str = "") -> None:
        self.col.addSpacing(12)
        self.col.addWidget(label(text, 10, display=True))
        if detail:
            self.col.addWidget(label(detail, 8, "TEXT_DIM", wrap=True))
        self.col.addWidget(rule())

    def add(self, w: QWidget) -> QWidget:
        self.col.addWidget(w)
        return w

    def finish(self) -> None:
        self.col.addStretch(1)


class FlowLayout(QLayout):
    """Lays widgets left to right and wraps to a new line when out of room
    (chips that must never be squeezed until their text is clipped)."""

    def __init__(self, parent=None, spacing: int = 6, centred: bool = False):
        super().__init__(parent)
        self._items: list = []
        self._centred = centred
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
        rows, row, width = [], [], 0
        for it in self._items:
            w = it.sizeHint().width()
            if row and width + self._sp + w > rect.width():
                rows.append((row, width)); row, width = [], 0
            width += w + (self._sp if row else 0)
            row.append(it)
        if row:
            rows.append((row, width))
        y = rect.y()
        for row, width in rows:
            x = rect.x() + (max(0, (rect.width() - width) // 2) if self._centred else 0)
            line = max(it.sizeHint().height() for it in row)
            for it in row:
                if not dry:
                    it.setGeometry(QRect(QPoint(x, y), it.sizeHint()))
                x += it.sizeHint().width() + self._sp
            y += line + self._sp
        return max(0, y - self._sp - rect.y()) if rows else 0


class HoloFrame(QWidget):
    """A titled section of a side panel: a card with an icon and a heading."""
    HEAD = 40

    def __init__(self, title: str, icon: str = "circle-help", parent=None, accent: str | None = None):
        super().__init__(parent)
        self.title, self.icon, self.accent = title, icon, accent
        self.body = QVBoxLayout(self)
        self.body.setContentsMargins(14, self.HEAD, 14, 14)
        self.body.setSpacing(8)

    def paintEvent(self, _):
        c = C()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        p.setBrush(QColor(c.PANEL)); p.setPen(QPen(QColor(c.BORDER), 1))
        p.drawRoundedRect(r, RADIUS, RADIUS)
        theme.paint_icon(p, QRectF(14, 13, 15, 15), self.icon, c.TEXT_DIM)
        p.setFont(F(9, QFont.Weight.DemiBold)); p.setPen(QColor(c.TEXT))
        p.drawText(QRectF(37, 0, self.width() - 50, self.HEAD + 1), Qt.AlignmentFlag.AlignVCenter, self.title)
        p.end()
