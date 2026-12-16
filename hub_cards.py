"""Shared pieces for the hub's panels: a card, labels, buttons, fields, switches.

Everything here reads hub_theme, so a change of theme, accent, corners or
density reaches it at once. Cards are flat surfaces with a hairline border; the
only movement is the border easing in under the pointer, driven by one timer
for every card that stops as soon as none is fading.
"""
from __future__ import annotations

from PyQt6.QtCore import QPoint, QRect, QRectF, QSize, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QPainter, QPen
from PyQt6.QtWidgets import (QAbstractButton, QButtonGroup, QHBoxLayout, QLabel, QLayout, QLineEdit, QPushButton, QScrollArea,
                             QSlider, QVBoxLayout, QWidget)

import hub_theme as T
from hub_fonts import fit
from hub_theme import css, rgba as _rgba


def C():
    return T.C


def rgba(hexc: str, a: int) -> str:
    """'#6cb2eb', 40 -> 'rgba(108,178,235,0.157)' for stylesheets."""
    return _rgba(hexc, a / 255)


def qc(hexc: str, a: int = 255) -> QColor:
    return T.q(hexc, a)


class Card(QWidget):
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
        Card._live.add(self)
        if Card._tick is None:
            Card._tick = QTimer()
            Card._tick.timeout.connect(Card._step_all)
        if not Card._tick.isActive():
            Card._tick.start(16)

    def enterEvent(self, e):
        self._animate(1.0)
        super().enterEvent(e)

    def leaveEvent(self, e):
        self._animate(0.0)
        super().leaveEvent(e)

    def paintEvent(self, _):
        c, h = T.C, self.hover
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(.5, .5, -.5, -.5)
        rad = T.radius("m")
        p.setBrush(QColor(T.mix(c.PANEL, c.PANEL2, h)))
        p.setPen(QPen(QColor(T.mix(c.BORDER, c.BORDER_B, h)), 1))
        p.drawRoundedRect(r, rad, rad)
        p.end()                                   # subclasses paint on top with their own painter


# ── small styled building blocks ─────────────────────────────────────────────
def label(text: str, size: float = 9, color: str | None = None, display: bool = False, mono: bool = False,
          wrap: bool = False, weight=None) -> QLabel:
    """`color` is a palette name ("TEXT_DIM", follows the theme) or a hex colour (does not)."""
    w = QLabel(text)
    fit(w, size, weight if weight is not None else 600 if display else None, mono=mono)
    w.setWordWrap(wrap)
    css(w, lambda: f"color: {getattr(T.C, color or 'TEXT', color)}; background: transparent; border: none;")
    return w


def button(text: str, kind: str = "ghost", accent: str | None = None, h: int = 30, icon: str = "") -> QPushButton:
    """kind: solid (the one main action), ghost (everything else), quiet (no border), danger."""
    b = QPushButton(f" {text}" if icon else text)
    fit(b, 8.5, 500)
    b.setFixedHeight(T.pad(h))
    b.setCursor(Qt.CursorShape.PointingHandCursor)

    def make():
        c, rad = T.C, T.radius("s")
        base = f"border-radius: {rad}px; padding: 0 {T.pad(13)}px;"
        if kind == "solid":
            a = c.PRI if accent is None else accent
            return (f"QPushButton {{ color: {c.ON_PRI}; background: {a}; border: none; {base} }}"
                    f"QPushButton:hover {{ background: {T.mix(a, c.WHITE, .16)}; }} QPushButton:pressed {{ background: {T.mix(a, c.BG, .18)}; }}"
                    f"QPushButton:disabled {{ color: {c.TEXT_DIM}; background: {c.PANEL2}; }}")
        if kind == "danger":
            return (f"QPushButton {{ color: {c.RED}; background: transparent; border: 1px solid {_rgba(c.RED, .45)}; {base} }}"
                    f"QPushButton:hover {{ background: {_rgba(c.RED, .12)}; border-color: {c.RED}; }}")
        line = "border: 1px solid transparent;" if kind == "quiet" else f"border: 1px solid {c.BORDER_B};"
        return (f"QPushButton {{ color: {c.TEXT if kind != 'quiet' else c.TEXT_MED}; background: transparent; {line} {base} }}"
                f"QPushButton:hover {{ color: {c.TEXT}; background: {c.PANEL2}; }} QPushButton:pressed {{ background: {c.BORDER}; }}"
                f"QPushButton:checked {{ color: {c.PRI}; border-color: {_rgba(c.PRI, .55)}; background: {c.PRI_GHO}; }}"
                f"QPushButton:disabled {{ color: {c.TEXT_DIM}; border-color: {c.BORDER}; }}")
    css(b, make)
    if icon:
        set_icon(b, icon, "ON_PRI" if kind == "solid" else "RED" if kind == "danger" else "TEXT_MED")
    return b


def set_icon(b: QAbstractButton, name: str, role: str = "TEXT_MED", size: int = 15) -> None:
    """An icon in a palette colour, redrawn when the theme changes."""
    from hub_icons import icon
    b._icon = (name, role, size)

    def draw(btn=b):
        n, r, s = btn._icon
        btn.setIcon(icon(n, getattr(T.C, r, r), s)); btn.setIconSize(QSize(s, s))
    draw()
    if not getattr(b, "_icon_wired", False):
        b._icon_wired = True
        T.bus.changed.connect(draw)
        b.destroyed.connect(lambda *_: _unwire(draw))


def _unwire(fn) -> None:
    try:
        T.bus.changed.disconnect(fn)
    except (TypeError, RuntimeError):
        pass


def icon_button(name: str, tip: str = "", size: int = 30, role: str = "TEXT_MED", checkable: bool = False) -> QPushButton:
    b = QPushButton()
    b.setFixedSize(size, size); b.setToolTip(tip); b.setCheckable(checkable)
    b.setAccessibleName(tip.split("  (")[0])
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    css(b, lambda: f"QPushButton {{ background: transparent; border: none; border-radius: {T.radius('s')}px; padding: 0; }}"
                   f"QPushButton:hover {{ background: {T.C.PANEL2}; }} QPushButton:pressed, QPushButton:checked {{ background: {T.C.BORDER}; }}")
    set_icon(b, name, role, 16)
    return b


def line_edit(placeholder: str, h: int = 34) -> QLineEdit:
    e = QLineEdit()
    e.setPlaceholderText(placeholder)
    fit(e, 9)
    e.setFixedHeight(T.pad(h))
    css(e, lambda: f"QLineEdit {{ background: {T.C.DARK}; color: {T.C.TEXT}; border: 1px solid {T.C.BORDER}; border-radius: {T.radius('s')}px;"
                   f" padding: 0 11px; selection-background-color: {T.C.PRI_DIM}; placeholder-text-color: {T.C.TEXT_DIM}; }}"
                   f"QLineEdit:focus {{ border-color: {T.C.PRI}; }}")
    return e


def scroll_qss() -> str:
    c = T.C
    return ("QScrollArea { background: transparent; border: none; } QScrollArea > QWidget > QWidget { background: transparent; }"
            "QScrollBar:vertical { background: transparent; width: 8px; margin: 2px; }"
            f"QScrollBar::handle:vertical {{ background: {c.BORDER_B}; border-radius: 2px; min-height: 30px; }}"
            f"QScrollBar::handle:vertical:hover {{ background: {c.TEXT_DIM}; }}"
            "QScrollBar::add-line, QScrollBar::sub-line { height: 0; } QScrollBar::add-page, QScrollBar::sub-page { background: none; }")


class Switch(QAbstractButton):
    """On or off. Painted, so it follows the theme and needs no images."""

    def __init__(self, on: bool = False, name: str = "", parent=None):
        super().__init__(parent)
        self.setCheckable(True); self.setChecked(on)
        self.setFixedSize(38, 22); self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAccessibleName(name)

    def paintEvent(self, _):
        c, on = T.C, self.isChecked()
        p = QPainter(self); p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        p.setPen(QPen(QColor(c.PRI if self.hasFocus() else c.PRI if on else c.BORDER_B), 1))
        p.setBrush(QColor(c.PRI if on else c.BAR_BG)); p.drawRoundedRect(r, r.height() / 2, r.height() / 2)
        d = r.height() - 6
        p.setPen(Qt.PenStyle.NoPen); p.setBrush(QColor(c.ON_PRI if on else c.TEXT_MED))
        p.drawEllipse(QRectF(r.right() - d - 3 if on else r.left() + 3, r.top() + 3, d, d))
        p.end()


class Segments(QWidget):
    """One choice out of a few, all in view."""
    picked = pyqtSignal(object)

    def __init__(self, options, value, parent=None):
        super().__init__(parent)
        lay = QHBoxLayout(self); lay.setContentsMargins(3, 3, 3, 3); lay.setSpacing(2)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        css(self, lambda: f"Segments {{ background: {T.C.DARK}; border: 1px solid {T.C.BORDER}; border-radius: {T.radius('s') + 2}px; }}")
        self._group = QButtonGroup(self); self._group.setExclusive(True)
        self.values = []
        for i, (v, text) in enumerate(options):
            b = QPushButton(text); b.setCheckable(True); fit(b, 8, 500); b.setFixedHeight(24)
            b.setCursor(Qt.CursorShape.PointingHandCursor); b.setChecked(v == value)
            css(b, lambda: f"QPushButton {{ color: {T.C.TEXT_MED}; background: transparent; border: none; border-radius: {T.radius('s')}px; padding: 0 12px; }}"
                           f"QPushButton:hover {{ color: {T.C.TEXT}; }} QPushButton:checked {{ color: {T.C.TEXT}; background: {T.C.BORDER_B}; }}")
            self._group.addButton(b, i); self.values.append(v); lay.addWidget(b)
        self._group.idClicked.connect(lambda i: self.picked.emit(self.values[i]))

    def set_value(self, v) -> None:
        if v in self.values:
            self._group.button(self.values.index(v)).setChecked(True)


def slider(lo: int, hi: int, value: int, width: int = 180) -> QSlider:
    s = QSlider(Qt.Orientation.Horizontal)
    s.setRange(lo, hi); s.setValue(value); s.setFixedSize(width, 22)
    css(s, lambda: f"QSlider {{ background: transparent; }} QSlider::groove:horizontal {{ height: 4px; background: {T.C.BAR_BG}; border-radius: 2px; }}"
                   f"QSlider::sub-page:horizontal {{ background: {T.C.PRI}; border-radius: 2px; }}"
                   f"QSlider::handle:horizontal {{ width: 14px; height: 14px; margin: -5px 0; border-radius: 7px; background: {T.C.TEXT}; border: none; }}")
    return s


def rule() -> QWidget:
    w = QWidget(); w.setFixedHeight(1)
    w.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
    css(w, lambda: f"background: {T.C.BORDER};")
    return w


def row(title: str, detail: str, control: QWidget | None) -> QWidget:
    """A setting: what it is on the left, the control on the right."""
    w = QWidget(); w.setStyleSheet("background: transparent;")
    h = QHBoxLayout(w); h.setContentsMargins(0, T.pad(9), 0, T.pad(9)); h.setSpacing(18)
    v = QVBoxLayout(); v.setSpacing(2)
    v.addWidget(label(title, 9, weight=500))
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
        css(self, lambda: f"QWidget#Page {{ background: {T.C.BG}; }}")
        out = QVBoxLayout(self); out.setContentsMargins(0, 0, 0, 0)
        area = QScrollArea(); area.setWidgetResizable(True); css(area, scroll_qss)
        inner = QWidget(); inner.setStyleSheet("background: transparent;")
        h = QHBoxLayout(inner); h.setContentsMargins(T.pad(36), T.pad(28), T.pad(36), T.pad(28))
        col = QWidget(); col.setMaximumWidth(width); col.setStyleSheet("background: transparent;")
        self.col = QVBoxLayout(col); self.col.setContentsMargins(0, 0, 0, 0); self.col.setSpacing(T.pad(8))
        h.addStretch(1); h.addWidget(col, 20); h.addStretch(1)
        area.setWidget(inner); out.addWidget(area)
        self.head = QHBoxLayout(); self.head.setSpacing(10)
        t = QVBoxLayout(); t.setSpacing(3)
        t.addWidget(label(title, 15, weight=600))
        self.detail = label(detail, 8.5, "TEXT_MED", wrap=True); self.detail.setVisible(bool(detail))
        t.addWidget(self.detail)
        self.head.addLayout(t, 1)
        self.col.addLayout(self.head)
        self.col.addSpacing(T.pad(10))

    def section(self, text: str, detail: str = "") -> None:
        self.col.addSpacing(T.pad(12))
        self.col.addWidget(label(text, 10, weight=600))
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
