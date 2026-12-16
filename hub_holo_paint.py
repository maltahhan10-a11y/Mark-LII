"""How the Holo Desk is drawn: faces, hands, displays, the wheel, the drop zone.

Sheets of dark glass over a clear picture of you: one accent, thin lines, words
in sentence case. Things move when you move them or when they arrive and leave.
A mixin for HoloDeskView (hub_holodesk), kept
apart so each file stays readable; it only reads the view's state."""
from __future__ import annotations

import time

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import QColor, QLinearGradient, QPainter, QPen, QPixmap, QRadialGradient

import hub_icons
import hub_theme as T
from hub_fonts import F

BONES = ((0, 1), (1, 2), (2, 3), (3, 4), (0, 5), (5, 6), (6, 7), (7, 8), (5, 9), (9, 10), (10, 11), (11, 12),
         (9, 13), (13, 14), (14, 15), (15, 16), (13, 17), (17, 18), (18, 19), (19, 20), (0, 17))
TIPS = (4, 8, 12, 16, 20)
DISPLAYS = (("clock", "Clock"), ("system", "System"), ("planner", "Planner"), ("tasks", "Tasks"),
            ("today", "Today"), ("people", "People"))
PANEL_W, PANEL_H = 250, 150
PINCH_ON, PINCH_OFF = 0.34, 0.48        # thumb-index gap, as a fraction of hand size (hysteresis)
PALM_HOLD_S = 0.55


def _C():
    return T.C


def _qc(h: str, a: float = 255) -> QColor:
    c = QColor(h)
    c.setAlpha(max(0, min(255, int(a))))
    return c


# Ink over a camera picture is light in every theme.
INK, INK2, GLASS, EDGE = "#f2f4f6", "#b9c0c9", "#101418", "#ffffff"


def nice(title: str) -> str:
    """Plugin displays name themselves in capitals; say it normally. Short ones are initials: leave them."""
    t = str(title)
    return t if not t.isupper() or len(t) <= 3 else t.capitalize()


class HoloPaint:
    def _bake(self) -> QPixmap:
        """What never moves: the edges a little darker, so light words read on a bright room."""
        W, H = self.width(), self.height()
        pm = QPixmap(W, H)
        pm.fill(Qt.GlobalColor.transparent)
        p = QPainter(pm)
        clear = getattr(self, "clear", False)
        vig = QRadialGradient(QPointF(W / 2, H / 2), max(W, H) * 0.72)
        vig.setColorAt(0.55, QColor(0, 0, 0, 0)); vig.setColorAt(1, QColor(0, 0, 0, 110 if clear else 190))
        p.fillRect(QRectF(0, 0, W, H), vig)
        for y0, y1, at in ((0, 90, 0), (H - 80, H, 1)):
            g = QLinearGradient(0, y0, 0, y1)
            g.setColorAt(at, QColor(0, 0, 0, 120)); g.setColorAt(1 - at, QColor(0, 0, 0, 0))
            p.fillRect(QRectF(0, y0, W, y1 - y0), g)
        p.end()
        return pm

    def _paint_faces(self, p: QPainter, col: QColor, now: float) -> None:
        if now - self._faces_at > 1.5:
            return
        for f in self._faces:
            x, y, w, h = f["box"]
            r = QRectF(self._to_px(x, y), self._to_px(x + w, y + h)).normalized().adjusted(-8, -8, 8, 8)
            known = bool(f.get("name"))
            c = col if known else QColor(T.C.ACC2)
            rad, arm = 12.0, min(r.width(), r.height()) * 0.18
            p.setPen(QPen(c, 2, cap=Qt.PenCapStyle.RoundCap)); p.setBrush(Qt.BrushStyle.NoBrush)
            for (px, py, dx, dy, start) in ((r.left(), r.top(), 1, 1, 90), (r.right(), r.top(), -1, 1, 0),
                                            (r.left(), r.bottom(), 1, -1, 180), (r.right(), r.bottom(), -1, -1, 270)):
                p.drawArc(QRectF(min(px, px + dx * 2 * rad), min(py, py + dy * 2 * rad), 2 * rad, 2 * rad), start * 16, 90 * 16)
                p.drawLine(QPointF(px + dx * rad, py), QPointF(px + dx * (rad + arm), py))
                p.drawLine(QPointF(px, py + dy * rad), QPointF(px, py + dy * (rad + arm)))
            name = f["name"] if known else "Someone new"
            sub = (f.get("detail") or f"{f.get('score', 0):.0%} sure") if known else "Say “remember my face”"
            p.setFont(F(9, 600)); w1 = p.fontMetrics().horizontalAdvance(name)
            p.setFont(F(8)); w2 = p.fontMetrics().horizontalAdvance(sub)
            tag = QRectF(r.left(), r.top() - 52, min(300, max(w1, w2) + 28), 44)
            self._glass(p, tag, 8)
            p.setFont(F(9, 600)); p.setPen(QColor(INK)); p.drawText(tag.adjusted(14, 4, -8, -20), Qt.AlignmentFlag.AlignVCenter, name)
            p.setFont(F(8)); p.setPen(QColor(INK2))
            p.drawText(tag.adjusted(14, 21, -8, -4), Qt.AlignmentFlag.AlignVCenter, p.fontMetrics().elidedText(sub, Qt.TextElideMode.ElideRight, int(tag.width() - 22)))

    @staticmethod
    def _glass(p: QPainter, r: QRectF, rad: float, lit: QColor | None = None) -> None:
        p.setPen(QPen(lit, 1.6) if lit is not None else QPen(_qc(EDGE, 46), 1)); p.setBrush(_qc(GLASS, 205))
        p.drawRoundedRect(r, rad, rad)

    def _paint_hands(self, p: QPainter, col: QColor) -> None:
        for i, hand in enumerate(self._hands[:2]):
            pts = [self._to_px(lm[0], lm[1]) for lm in hand]
            if len(pts) < 21:
                continue
            for w, c in ((4.5, QColor(0, 0, 0, 70)), (1.8, _qc(INK, 215))):      # a dark edge, so it reads on a pale wall
                p.setPen(QPen(c, w, cap=Qt.PenCapStyle.RoundCap))
                for u, v in BONES:
                    p.drawLine(pts[u], pts[v])
            p.setPen(Qt.PenStyle.NoPen)
            for k in TIPS:
                p.setBrush(col); p.drawEllipse(pts[k], 5, 5)
            st = self._hand_state[i] if i < len(self._hand_state) else None
            if not st:
                continue
            tr = list(st["trail"])                                      # where the fingertip has been
            for k in range(1, len(tr)):
                p.setPen(QPen(_qc(col.name(), 150 * k / len(tr)), 1 + 2 * k / len(tr), cap=Qt.PenCapStyle.RoundCap))
                p.drawLine(QPointF(*tr[k - 1]), QPointF(*tr[k]))
            c = QPointF(st["x"], st["y"])
            if st["pinch"]:                                             # holding: the ring closes and fills
                p.setPen(QPen(QColor(INK), 2)); p.setBrush(_qc(col.name(), 110)); p.drawEllipse(c, 13, 13)
            else:
                p.setPen(QPen(_qc(INK, 170), 1.5)); p.setBrush(Qt.BrushStyle.NoBrush); p.drawEllipse(c, 18, 18)
            if st["open"] and st["open_since"] and self.wheel is None:  # an open palm, held: fills as it counts
                k = min(1.0, (time.monotonic() - st["open_since"]) / PALM_HOLD_S)
                pc = QPointF(*st["palm"])
                p.setPen(QPen(col, 3, cap=Qt.PenCapStyle.RoundCap))
                p.drawArc(QRectF(pc.x() - 34, pc.y() - 34, 68, 68), 90 * 16, int(-360 * 16 * k))

    def _paint_panels(self, p: QPainter, col: QColor, now: float) -> None:
        W, H = self.width(), self.height()
        for pnl in self.panels:
            age = now - pnl.born
            e = 1 - (1 - min(1.0, age / 0.28)) ** 3
            if pnl.closing >= 0:
                e = (1 - pnl.closing) ** 2
            if e <= 0.01:
                continue
            r = pnl.rect(W, H)
            c = r.center()
            p.save()
            p.translate(c); p.scale(0.92 + 0.08 * e, 0.92 + 0.08 * e); p.translate(-c)
            p.setOpacity(e)
            pad = 16
            p.drawPixmap(QPointF(r.left() - pad, r.top() - pad), self._chrome_pixmap(r.width(), r.height(), col))
            if pnl.grab is not None:                                    # held
                p.setPen(QPen(col, 2)); p.setBrush(Qt.BrushStyle.NoBrush); p.drawRoundedRect(r, 14, 14)
            p.setFont(F(8.5, 600)); p.setPen(QColor(INK))
            p.drawText(QRectF(r.left() + 16, r.top() + 8, r.width() - 32, 20), Qt.AlignmentFlag.AlignVCenter, nice(pnl.title))
            try:
                self._content(p, pnl, QRectF(r.left() + 16, r.top() + 36, r.width() - 32, r.height() - 50), col)
            except Exception:
                pass
            p.restore()

    def _chrome_pixmap(self, w: float, h: float, col: QColor) -> QPixmap:
        """A panel's glass and shadow, drawn once per size, then just blitted."""
        key = (int(w), int(h), getattr(self, "clear", False))
        pm = self._chrome.get(key)
        if pm is not None:
            return pm
        if len(self._chrome) > 48:
            self._chrome.clear()
        pad = 16
        pm = QPixmap(int(w) + 2 * pad, int(h) + 2 * pad)
        pm.fill(Qt.GlobalColor.transparent)
        q = QPainter(pm)
        q.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(pad, pad, int(w), int(h))
        q.setPen(Qt.PenStyle.NoPen)
        for k in (12, 8, 4):                                            # a soft shadow, lower than the panel
            q.setBrush(QColor(0, 0, 0, 22)); q.drawRoundedRect(r.adjusted(-k * .6, -k * .2, k * .6, k), 14 + k, 14 + k)
        self._glass(q, r, 14)
        q.end()
        self._chrome[key] = pm
        return pm

    def _content(self, p: QPainter, pnl, r: QRectF, col: QColor) -> None:
        k = pnl.kind
        paint = getattr(self, "_painters", {}).get(k)
        if paint is not None:                                           # a plugin's display
            try:
                paint(p, r, col, time.monotonic())
            except Exception as exc:
                p.setFont(F(8.5)); p.setPen(QColor(T.C.ACC2))
                p.drawText(r, Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, f"This display failed: {exc}"[:90])
            return
        if k == "clock":
            p.setFont(F(30 * pnl.scale ** 0.5, 600)); p.setPen(QColor(INK))
            p.drawText(r.adjusted(0, -6, 0, -24), Qt.AlignmentFlag.AlignCenter, time.strftime("%H:%M"))
            p.setFont(F(9)); p.setPen(QColor(INK2))
            p.drawText(r.adjusted(0, r.height() - 26, 0, 0), Qt.AlignmentFlag.AlignCenter, time.strftime("%A %-d %B"))
            return
        rows = self.providers.get(k, lambda: [])() or []
        if k == "system":                                               # bars
            y = r.top()
            for label, val, text in rows[:4]:
                p.setFont(F(8)); p.setPen(QColor(INK2))
                p.drawText(QRectF(r.left(), y, 76, 18), Qt.AlignmentFlag.AlignVCenter, nice(label))
                p.setPen(QColor(INK)); p.drawText(QRectF(r.right() - 70, y, 70, 18), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, text)
                bar = QRectF(r.left() + 72, y + 7, max(10, r.width() - 146), 4)
                p.setPen(Qt.PenStyle.NoPen); p.setBrush(_qc(EDGE, 40)); p.drawRoundedRect(bar, 2, 2)
                p.setBrush(QColor(T.C.RED) if val > 88 else col)
                p.drawRoundedRect(QRectF(bar.left(), bar.top(), max(4, bar.width() * max(0, min(1, val / 100))), 4), 2, 2)
                y += 23
            return
        p.setFont(F(8.5)); p.setPen(QColor(INK))
        y = r.top()
        for line in (rows or ["Nothing"])[:5]:
            p.drawText(QRectF(r.left(), y, r.width(), 20), Qt.AlignmentFlag.AlignVCenter,
                       p.fontMetrics().elidedText(str(line), Qt.TextElideMode.ElideRight, int(r.width())))
            y += 21

    def _paint_wheel(self, p: QPainter, col: QColor, now: float) -> None:
        w = self.wheel
        cx, cy = w["x"] * self.width(), w["y"] * self.height()
        e = 1 - (1 - min(1.0, (now - w["born"]) / 0.25)) ** 3
        two = len(self.displays) > 10
        p.setBrush(Qt.BrushStyle.NoBrush)
        for R in ((108, 196) if two else (108,)):
            p.setPen(QPen(_qc(INK, 60 * e), 1)); p.drawEllipse(QPointF(cx, cy), R * e, R * e)
        for k, (x, y) in enumerate(self._wheel_items()):
            hot = w.get("hover") == k
            rad = (33 if hot else 29) if two else (36 if hot else 31)
            p.setPen(QPen(col, 2) if hot else QPen(_qc(EDGE, 50), 1)); p.setBrush(col if hot else _qc(GLASS, 225))
            p.drawEllipse(QPointF(x, y), rad, rad)
            p.setFont(F(7.5 if two else 8, 500)); p.setPen(QColor(T.C.ON_PRI if hot else INK))
            label = nice(self.displays[k][1].split(" ·")[0])
            words = label.split()
            if len(words) > 1 and p.fontMetrics().horizontalAdvance(label) > rad * 2 - 6:
                label = words[0] + "\n" + " ".join(words[1:])          # two short lines beat one squashed one
            p.drawText(QRectF(x - rad, y - 18, rad * 2, 36), Qt.AlignmentFlag.AlignCenter, label)

    def _paint_trash(self, p: QPainter, now: float) -> None:
        c = QPointF(self.width() / 2, self.height() - 92)
        red = QColor(T.C.RED)
        p.setPen(QPen(red, 2)); p.setBrush(_qc(GLASS, 220)); p.drawEllipse(c, 30, 30)
        hub_icons.paint(p, "trash-2", QRectF(c.x() - 11, c.y() - 11, 22, 22), red)

    def _paint_chrome(self, p: QPainter, col: QColor, C) -> None:
        W, H = self.width(), self.height()
        fps = (len(self._fps) - 1) / max(1e-3, self._fps[-1] - self._fps[0]) if len(self._fps) > 2 else 0
        known = [f["name"] for f in self._faces if f.get("name")]
        bits = [", ".join(known)] if known else []
        if self._hands:
            bits.append("one hand" if len(self._hands) == 1 else f"{len(self._hands)} hands")
        if fps:
            bits.append(f"{fps:.0f} frames a second")
        p.setFont(F(8.5)); p.setPen(QColor(INK2))
        p.drawText(QRectF(W - 420, 14, 396, 20), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, "  ·  ".join(bits))
        if self._engine is None or self._px is None:
            off = self._engine is None
            hub_icons.paint(p, "webcam", QRectF(W / 2 - 16, H / 2 - 58, 32, 32), QColor(INK2))
            p.setFont(F(12, 600)); p.setPen(QColor(INK))
            p.drawText(QRectF(0, H / 2 - 14, W, 28), Qt.AlignmentFlag.AlignCenter, "The camera is off" if off else "Starting the camera…")
            if off:
                p.setFont(F(9)); p.setPen(QColor(INK2))
                p.drawText(QRectF(0, H / 2 + 14, W, 24), Qt.AlignmentFlag.AlignCenter, "Turn on camera and hand gestures in Settings, Hotkeys and switches.")
            return
        hint = "Open palm for the menu     Pinch to move a panel     Drop it on the bin, or throw it, to close     Swipe for the next panel"
        if self._faceworker.error:
            hint = "Face recognition: " + str(self._faceworker.error)
        p.setFont(F(8.5)); p.setPen(QColor(INK2))
        p.drawText(QRectF(0, H - 34, W, 20), Qt.AlignmentFlag.AlignCenter, hint)
