"""Heads-up cards: JARVIS's own notifications, stacked beside the orb.

Timers finishing, alarms, focus breaks, routines, warnings. Each card is a
small frameless window that slides out from the orb: an icon, a title, a line or
two, an optional progress bar and buttons (Snooze, Stop, ...). A thin line along
the foot shows how long it will stay; pointing at it holds it.

Cost: everything but that line is painted once into a pixmap per card. One timer
drives every card, at 60 fps while something slides and 10 fps otherwise, and
stops when no card is showing.
"""
from __future__ import annotations

import time

from PyQt6.QtCore import QObject, QPointF, QRect, QRectF, Qt, QTimer
from PyQt6.QtGui import QColor, QFontMetrics, QGuiApplication, QPainter, QPen, QPixmap
from PyQt6.QtWidgets import QHBoxLayout, QPushButton, QWidget

import hub_theme as T
from hub_fonts import F

KINDS = {  # kind -> (palette name for its colour, glyph)
    "info": ("PRI", "icon:sparkles"), "timer": ("PRI", "icon:timer"), "alarm": ("ACC2", "icon:alarm-clock"),
    "focus": ("PRI", "icon:target"), "break": ("GREEN", "icon:coffee"), "routine": ("PRI", "icon:play"),
    "warn": ("RED", "icon:triangle-alert"), "done": ("GREEN", "icon:check"),
}
W = 340
_PAD = 16
_ICON = 32


def _C():
    return T.C


def chime(name: str = "Glass") -> None:
    """A macOS system sound, fire-and-forget."""
    try:
        from AppKit import NSSound
        s = NSSound.soundNamed_(name)
        if s is not None:
            s.stop()
            s.play()
    except Exception:
        pass


def _ease_out_back(t: float) -> float:
    c1 = 1.25
    return 1 + (c1 + 1) * (t - 1) ** 3 + c1 * (t - 1) ** 2


class Card(QWidget):
    def __init__(self, mgr, title, body, kind, sticky, timeout, buttons, progress, key):
        super().__init__(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
                         | Qt.WindowType.Tool | Qt.WindowType.NoDropShadowWindowHint
                         | Qt.WindowType.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_MacAlwaysShowToolWindow)
        self.mgr, self.key = mgr, key
        self.title, self.body, self.kind = title, body, kind if kind in KINDS else "info"
        self.sticky, self.progress = sticky, progress
        self.born = time.monotonic()
        self.expires = None if sticky else self.born + max(2.0, timeout)
        self.t_in, self.t_out = 0.0, -1.0                  # -1: not leaving
        self.y = self.ty = 0.0                             # eased / target vertical slot
        self.side = 1                                      # +1: slides in from the left (orb on its left)
        self._hover = False
        self.col = QColor(getattr(_C(), KINDS[self.kind][0]))
        self._static: QPixmap | None = None

        self._row = None
        self.buttons = []
        if buttons:
            self._row = QWidget(self)
            lay = QHBoxLayout(self._row); lay.setContentsMargins(0, 0, 0, 0); lay.setSpacing(6)
            lay.addStretch()
            for label, cb in buttons:
                b = QPushButton(label, self._row)
                b.setFont(F(8.5, 500)); b.setFixedHeight(28)
                b.setCursor(Qt.CursorShape.PointingHandCursor)
                b.clicked.connect(lambda _=False, cb=cb: self._press(cb))
                lay.addWidget(b); self.buttons.append(b)
            self._style_buttons()
        self._layout()

    # ── geometry ─────────────────────────────────────────────────────────────
    def _layout(self) -> None:
        tw = W - _PAD * 3 - _ICON
        fm_t, fm_b = QFontMetrics(F(9.5, 600)), QFontMetrics(F(8.5))
        self._title_h = fm_t.height()
        self._body_h = 0
        if self.body:
            r = fm_b.boundingRect(QRect(0, 0, tw, 400), Qt.TextFlag.TextWordWrap, self.body)
            self._body_h = min(r.height(), fm_b.lineSpacing() * 6)
        h = _PAD + self._title_h + (4 + self._body_h if self.body else 0) + _PAD
        h = max(h, _ICON + 2 * _PAD)
        self._bar_y = None                                   # live progress bar, in card coordinates
        if self.progress is not None:
            self._bar_y = h - 4
            h += 8
        if self._row is not None:
            self._row.setGeometry(12 + _PAD, 12 + h - 6, W - 2 * _PAD, 28)
            h += 34
        self.setFixedSize(W + 24, int(h) + 24)               # 12 px of glow on every side
        self._static = None

    def _style_buttons(self) -> None:
        C, rad = _C(), T.radius("s")
        for i, b in enumerate(self.buttons):
            first = i == 0
            b.setStyleSheet(f"QPushButton {{ color: {C.ON_PRI if first else C.TEXT}; background: {C.PRI if first else 'transparent'};"
                            f" border: {'none' if first else '1px solid ' + C.BORDER_B}; border-radius: {rad}px; padding: 0 12px; }}"
                            f"QPushButton:hover {{ background: {T.mix(C.PRI, C.WHITE, .15) if first else C.PANEL2}; }}")

    # ── paint ────────────────────────────────────────────────────────────────
    def _card_rect(self) -> QRectF:
        return QRectF(12, 12, self.width() - 24, self.height() - 24)

    def _bake(self) -> QPixmap:
        """Shadow, card, icon and text: everything that does not move."""
        C = _C()
        dpr = self.devicePixelRatioF() or 1.0
        pm = QPixmap(int(self.width() * dpr), int(self.height() * dpr))
        pm.setDevicePixelRatio(dpr)
        pm.fill(Qt.GlobalColor.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        r, rad = self._card_rect(), T.radius("l")
        p.setPen(Qt.PenStyle.NoPen)
        for k in (9, 6, 3):                                         # a soft shadow below
            p.setBrush(QColor(0, 0, 0, 20)); p.drawRoundedRect(r.adjusted(-k * .5, 0, k * .5, k), rad + k, rad + k)
        p.setPen(QPen(QColor(C.BORDER_B), 1)); p.setBrush(QColor(C.PANEL2)); p.drawRoundedRect(r, rad, rad)
        ic = QRectF(r.left() + _PAD, r.top() + _PAD, _ICON, _ICON)
        tint = QColor(self.col); tint.setAlpha(36)
        p.setPen(Qt.PenStyle.NoPen); p.setBrush(tint); p.drawRoundedRect(ic, 8, 8)
        from hub_icons import draw_glyph
        draw_glyph(p, ic, KINDS[self.kind][1], self.col, size=17)
        tx = ic.right() + 12
        tw = r.right() - _PAD - tx
        p.setFont(F(9.5, 600)); p.setPen(QColor(C.TEXT))
        title = self.title.capitalize() if self.title.isupper() else self.title
        p.drawText(QRectF(tx, r.top() + _PAD - 1, tw, self._title_h), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                   QFontMetrics(F(9.5, 600)).elidedText(title, Qt.TextElideMode.ElideRight, int(tw)))
        if self.body:
            p.setFont(F(8.5)); p.setPen(QColor(C.TEXT_MED))
            p.drawText(QRectF(tx, r.top() + _PAD + self._title_h + 4, tw, self._body_h),
                       Qt.TextFlag.TextWordWrap | Qt.AlignmentFlag.AlignLeft, self.body)
        p.end()
        return pm

    def paintEvent(self, _) -> None:
        p = QPainter(self)              # ended here, always: one left open takes the app down
        try:
            self._paint_all(p)
        finally:
            p.end()

    def _paint_all(self, p: QPainter) -> None:
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        if self._static is None:
            self._static = self._bake()
        p.drawPixmap(0, 0, self._static)
        r = self._card_rect()
        frac = None                                                 # live progress, or the time left before it goes
        if self.progress is not None:
            try:
                frac = max(0.0, min(1.0, float(self.progress())))
            except Exception:
                frac = None
        elif self.expires and not self._hover:
            frac = max(0.0, (self.expires - time.monotonic()) / (self.expires - self.born))
        if frac is None:
            return
        live = self.progress is not None
        y = r.top() + self._bar_y if self._bar_y is not None else r.bottom() - 1.5
        x0, x1 = (r.left() + _PAD, r.right() - _PAD) if live else (r.left() + T.radius("l"), r.right() - T.radius("l"))
        p.setPen(QPen(QColor(_C().BAR_BG), 3 if live else 1.5, cap=Qt.PenCapStyle.RoundCap)); p.drawLine(QPointF(x0, y), QPointF(x1, y))
        c = QColor(self.col); c.setAlpha(255 if live else 120)
        p.setPen(QPen(c, 3 if live else 1.5, cap=Qt.PenCapStyle.RoundCap)); p.drawLine(QPointF(x0, y), QPointF(x0 + (x1 - x0) * frac, y))

    # ── behaviour ────────────────────────────────────────────────────────────
    def _press(self, cb) -> None:
        try:
            if cb:
                cb()
        finally:
            self.mgr.dismiss_card(self)

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton and self._row is None:
            self.mgr.dismiss_card(self)                    # a plain card: click it away
        super().mousePressEvent(e)

    def enterEvent(self, _):
        self._hover = True
        if self.expires:
            self._paused_at = time.monotonic()

    def leaveEvent(self, _):
        self._hover = False
        if self.expires and getattr(self, "_paused_at", None):
            self.expires += time.monotonic() - self._paused_at   # reading it doesn't eat its time
            self.born += time.monotonic() - self._paused_at
            self._paused_at = None


class HeadsUp(QObject):
    """The stack. `anchor()` returns the orb's frame geometry (or None)."""

    GAP = 4

    def __init__(self, anchor=None, parent=None):
        super().__init__(parent)
        self.anchor = anchor or (lambda: None)
        self.cards: list[Card] = []
        self.quiet = lambda: False                         # meeting mode: no sounds
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._step)

    def show(self, title: str, body: str = "", kind: str = "info", sticky: bool = False, timeout: float = 8.0,
             buttons=(), progress=None, key: str | None = None, sound: str | None = None,
             repeat_sound: int = 1) -> Card:
        if key:
            self.dismiss(key)
        live = [c for c in self.cards if c.t_out < 0]      # cards already fading out don't count
        while len(live) >= 4:                              # never a wall of cards
            old = next((c for c in live if not c.sticky), live[0])
            live.remove(old)
            self._drop(old)
        c = Card(self, title, body, kind, sticky, timeout, list(buttons or ()), progress, key)
        self.cards.append(c)
        self._reflow(initial=c)
        c.setWindowOpacity(0.0)
        c.show()
        if sound and not self.quiet():
            chime(sound)
            for k in range(1, max(1, repeat_sound)):
                QTimer.singleShot(int(2300 * k), lambda c=c, s=sound: (c in self.cards and c.t_out < 0) and chime(s))
        self._timer.start(16)
        return c

    def dismiss(self, key: str) -> None:
        for c in list(self.cards):
            if c.key == key:
                self.dismiss_card(c)

    def dismiss_card(self, c: Card) -> None:
        if c in self.cards and c.t_out < 0:
            c.t_out = 0.0
            self._timer.start(16)

    def clear(self) -> None:
        for c in list(self.cards):
            self.dismiss_card(c)

    def _drop(self, c: Card) -> None:
        if c in self.cards:
            self.cards.remove(c)
        c.hide(); c.deleteLater()
        self._reflow()

    # ── layout: a column beside the orb, on whichever side has room ─────────
    def _origin(self) -> tuple[float, float, int, QRect]:
        a = self.anchor()
        scr = (QGuiApplication.screenAt(a.center()) if a is not None else None) or QGuiApplication.primaryScreen()
        g = scr.availableGeometry()
        if a is None or not a.isValid():
            return g.right() - W - 24 - 8, g.top() + 8, 1, g
        if a.center().x() > g.center().x():                  # orb on the right: cards to its left
            return a.left() - W - 24 + 8, a.top(), 1, g
        return a.right() - 8, a.top(), -1, g

    def _reflow(self, initial: Card | None = None) -> None:
        x, y, side, g = self._origin()
        live = [c for c in self.cards if c.t_out < 0]
        total = sum(c.height() + self.GAP for c in live)
        y = min(max(g.top() + 4, y), max(g.top() + 4, g.bottom() - total))
        for c in live:
            c.side = side
            c.ty = y
            c.x0 = min(max(g.left(), x), g.right() - c.width())
            if c is initial:
                c.y = y
            y += c.height() + self.GAP

    def _step(self) -> None:
        if not self.cards:
            self._timer.stop()
            return
        now = time.monotonic()
        moving = False
        for c in list(self.cards):
            if c.expires and not c._hover and now > c.expires and c.t_out < 0:
                c.t_out = 0.0
                self._reflow()
            if c.t_in < 1.0:
                c.t_in = min(1.0, c.t_in + 0.016 / 0.42); moving = True
            if c.t_out >= 0:
                c.t_out = min(1.0, c.t_out + 0.016 / 0.26); moving = True
                if c.t_out >= 1.0:
                    self._drop(c)
                    continue
            if abs(c.ty - c.y) > 0.5:
                c.y += (c.ty - c.y) * 0.22; moving = True
            else:
                c.y = c.ty
            e_in = _ease_out_back(c.t_in)
            dx = (1 - e_in) * 28 * c.side - (c.t_out ** 2 * 18 * c.side if c.t_out >= 0 else 0)
            c.move(int(getattr(c, "x0", 0) + dx), int(c.y))
            op = min(1.0, c.t_in * 1.6) * (1 - c.t_out if c.t_out >= 0 else 1)
            c.setWindowOpacity(max(0.0, op))
            c.update()
        self._timer.setInterval(16 if moving else 100)
