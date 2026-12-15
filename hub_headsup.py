"""Heads-up cards: JARVIS's own notifications, stacked beside the orb.

Timers finishing, alarms, focus breaks, routines, warnings. Each card is a
small frameless window that slides out from the orb, with a light sweep on
arrival, a comet of light running round its edge, a pulsing icon for urgent
ones, an optional live progress bar and buttons (Snooze, Stop, ...).

Cost: the static layers -- glow, glass, text -- are painted once into a
pixmap per card; a frame only adds the moving light on top. One timer drives
every card, at 60 fps while something slides and 30 fps otherwise, and stops
when no card is showing.
"""
from __future__ import annotations

import math
import time

from PyQt6.QtCore import QObject, QPointF, QRect, QRectF, Qt, QTimer
from PyQt6.QtGui import (QColor, QConicalGradient, QFontMetrics, QGuiApplication, QLinearGradient,
                         QPainter, QPainterPath, QPen, QPixmap, QRadialGradient)
from PyQt6.QtWidgets import QHBoxLayout, QPushButton, QWidget

from hub_fonts import F

KINDS = {  # kind -> (colour or None for the accent, glyph)
    "info": (None, "icon:sparkles"), "timer": (None, "icon:timer"), "alarm": ("#ffb347", "icon:alarm-clock"),
    "focus": ("#9d7bff", "icon:target"), "break": ("#3ddc97", "icon:coffee"), "routine": ("#3ddc97", "icon:play"),
    "warn": ("#ff6b5a", "icon:triangle-alert"), "done": ("#3ddc97", "icon:check"),
}
W = 340
_PAD = 14
_ICON = 38


def _C():
    from ui import C
    return C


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
        hexc = KINDS[self.kind][0] or _C().PRI
        self.col = QColor(hexc)
        self._static: QPixmap | None = None

        self._row = None
        self.buttons = []
        if buttons:
            self._row = QWidget(self)
            lay = QHBoxLayout(self._row); lay.setContentsMargins(0, 0, 0, 0); lay.setSpacing(6)
            lay.addStretch()
            for label, cb in buttons:
                b = QPushButton(label, self._row)
                b.setFont(F(7.5, mono=False)); b.setFixedHeight(22)
                b.setCursor(Qt.CursorShape.PointingHandCursor)
                b.clicked.connect(lambda _=False, cb=cb: self._press(cb))
                lay.addWidget(b); self.buttons.append(b)
            self._style_buttons()
        self._layout()

    # ── geometry ─────────────────────────────────────────────────────────────
    def _layout(self) -> None:
        tw = W - _PAD * 3 - _ICON
        fm_t, fm_b = QFontMetrics(F(10, display=True)), QFontMetrics(F(9))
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
            self._row.setGeometry(12 + _PAD, 12 + h - 6, W - 2 * _PAD, 22)
            h += 24
        self.setFixedSize(W + 24, int(h) + 24)               # 12 px of glow on every side
        self._static = None

    def _style_buttons(self) -> None:
        C = _C()
        c = self.col.name()
        for b in self.buttons:
            b.setStyleSheet(f"QPushButton {{ color: {C.TEXT}; background: rgba(255,255,255,0.05); border: 1px solid {C.BORDER_B};"
                            f" border-radius: 11px; padding: 0 12px; }} QPushButton:hover {{ color: #ffffff; border-color: {c};"
                            f" background: rgba({self.col.red()},{self.col.green()},{self.col.blue()},0.18); }}")

    # ── paint ────────────────────────────────────────────────────────────────
    def _card_rect(self) -> QRectF:
        return QRectF(12, 12, self.width() - 24, self.height() - 24)

    def _bake(self) -> QPixmap:
        """Glow, glass, icon disc and text: everything that does not move."""
        C = _C()
        dpr = self.devicePixelRatioF() or 1.0
        pm = QPixmap(int(self.width() * dpr), int(self.height() * dpr))
        pm.setDevicePixelRatio(dpr)
        pm.fill(Qt.GlobalColor.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        r = self._card_rect()
        col = self.col
        for k in range(6):                                          # soft outer glow
            g = QColor(col); g.setAlpha(int(34 * (1 - k / 6) ** 2))
            p.setPen(QPen(g, 2.0)); p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(r.adjusted(-k * 1.6, -k * 1.6, k * 1.6, k * 1.6), 14 + k, 14 + k)
        path = QPainterPath(); path.addRoundedRect(r, 14, 14)
        body = QLinearGradient(r.topLeft(), r.bottomRight())
        body.setColorAt(0, QColor(8, 26, 38, 238)); body.setColorAt(1, QColor(1, 8, 14, 244))
        p.fillPath(path, body)
        tint = QRadialGradient(QPointF(r.left() + _PAD + _ICON / 2, r.top() + _PAD + _ICON / 2), r.width() * 0.7)
        t0 = QColor(col); t0.setAlpha(46); t1 = QColor(col); t1.setAlpha(0)
        tint.setColorAt(0, t0); tint.setColorAt(1, t1)
        p.fillPath(path, tint)
        hl = QLinearGradient(r.left(), 0, r.right(), 0)                  # glass top edge
        for x, a in ((0, 0), (0.25, 70), (0.6, 30), (1, 0)):
            c = QColor(255, 255, 255, a); hl.setColorAt(x, c)
        p.setPen(QPen(hl, 1)); p.drawLine(QPointF(r.left() + 14, r.top() + 0.5), QPointF(r.right() - 14, r.top() + 0.5))
        edge = QColor(col); edge.setAlpha(70)
        p.setPen(QPen(edge, 1)); p.setBrush(Qt.BrushStyle.NoBrush); p.drawPath(path)

        ic = QRectF(r.left() + _PAD, r.top() + _PAD, _ICON, _ICON)
        disc = QRadialGradient(ic.center(), _ICON / 2)
        d0 = QColor(col); d0.setAlpha(120); d1 = QColor(col); d1.setAlpha(18)
        disc.setColorAt(0, d0); disc.setColorAt(1, d1)
        p.setPen(QPen(col, 1.2)); p.setBrush(disc); p.drawEllipse(ic)
        from hub_icons import draw_glyph
        p.setFont(F(13))
        draw_glyph(p, ic, KINDS[self.kind][1], "#ffffff", size=20)

        tx = ic.right() + _PAD
        tw = r.right() - _PAD - tx
        p.setFont(F(10, display=True)); p.setPen(col.lighter(130))
        fm = QFontMetrics(F(10, display=True))
        p.drawText(QRectF(tx, r.top() + _PAD - 1, tw, self._title_h), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                   fm.elidedText(self.title.upper(), Qt.TextElideMode.ElideRight, int(tw)))
        if self.body:
            p.setFont(F(9)); p.setPen(QColor(C.WHITE))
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
        now = time.monotonic()
        age = now - self.born
        r = self._card_rect()
        path = QPainterPath(); path.addRoundedRect(r, 14, 14)
        col = self.col

        # the comet: a conical sweep of light running round the edge
        ang = (age * 110.0) % 360.0
        cg = QConicalGradient(r.center(), -ang)
        hot = QColor(col).lighter(150)
        clear = QColor(col); clear.setAlpha(0)
        dim = QColor(col); dim.setAlpha(60)
        cg.setColorAt(0.00, hot); cg.setColorAt(0.10, clear); cg.setColorAt(0.48, clear)
        cg.setColorAt(0.50, dim); cg.setColorAt(0.62, clear); cg.setColorAt(0.96, clear); cg.setColorAt(1.0, hot)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(cg, 1.8)); p.drawPath(path)
        p.setPen(QPen(cg, 5.0)); p.setOpacity(0.25); p.drawPath(path); p.setOpacity(1.0)

        # the arrival sweep: a diagonal band of light crossing once
        if age < 0.9:
            x = r.left() - 80 + (r.width() + 160) * (age / 0.9) ** 0.8
            band = QLinearGradient(x - 60, r.top(), x + 20, r.bottom())
            band.setColorAt(0, QColor(255, 255, 255, 0)); band.setColorAt(0.5, QColor(255, 255, 255, 46))
            band.setColorAt(1, QColor(255, 255, 255, 0))
            p.save(); p.setClipPath(path); p.fillRect(r, band); p.restore()

        # urgent: sonar rings off the icon
        ic = QRectF(r.left() + _PAD, r.top() + _PAD, _ICON, _ICON)
        if self.kind in ("alarm", "warn") or (self.kind == "timer" and self.sticky):
            for k in range(2):
                ph = (age * 0.9 + k * 0.5) % 1.0
                rc = QColor(col); rc.setAlpha(int(150 * (1 - ph)))
                p.setPen(QPen(rc, 1.4))
                rad = _ICON / 2 + ph * 16
                p.drawEllipse(ic.center(), rad, rad)
        else:
            breath = 0.5 + 0.5 * math.sin(age * 2.4)
            rc = QColor(col); rc.setAlpha(int(40 + 60 * breath))
            p.setPen(QPen(rc, 1.0)); p.drawEllipse(ic.center(), _ICON / 2 + 3, _ICON / 2 + 3)

        # live progress, or the time left before the card goes
        frac = None
        if self.progress is not None:
            try:
                frac = max(0.0, min(1.0, float(self.progress())))
            except Exception:
                frac = None
        elif self.expires and not self._hover:
            frac = max(0.0, (self.expires - now) / (self.expires - self.born))
        if frac is not None:
            y = r.top() + self._bar_y if self._bar_y is not None else r.bottom() - 2.5
            x0, x1 = r.left() + _PAD, r.right() - _PAD
            track = QColor(255, 255, 255, 22 if self.progress is not None else 10)
            p.setPen(QPen(track, 2, cap=Qt.PenCapStyle.RoundCap)); p.drawLine(QPointF(x0, y), QPointF(x1, y))
            xe = x0 + (x1 - x0) * frac
            bar = QLinearGradient(x0, 0, xe, 0)
            b0 = QColor(col); b0.setAlpha(40 if self.progress is None else 90)
            bar.setColorAt(0, b0); bar.setColorAt(1, col.lighter(140) if self.progress is not None else QColor(col))
            p.setPen(QPen(bar, 2 if self.progress is not None else 1.2, cap=Qt.PenCapStyle.RoundCap))
            p.drawLine(QPointF(x0, y), QPointF(xe, y))
            if self.progress is not None:
                glow = QRadialGradient(QPointF(xe, y), 7)
                g0 = QColor(col).lighter(160); g1 = QColor(col); g1.setAlpha(0)
                glow.setColorAt(0, g0); glow.setColorAt(1, g1)
                p.setPen(Qt.PenStyle.NoPen); p.setBrush(glow); p.drawEllipse(QPointF(xe, y), 7, 7)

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
        self._timer.setInterval(16 if moving else 33)
