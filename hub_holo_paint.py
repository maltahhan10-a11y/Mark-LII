"""How the Holo Desk is drawn: the baked desk, faces, hands, displays, the wheel,
the drop zone and the chrome. A mixin for HoloDeskView (hub_holodesk), kept
apart so each file stays readable; it only reads the view's state."""
from __future__ import annotations

import time

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import QColor, QFont, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap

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
    from ui import C
    return C


def _qc(h: str, a: float = 255) -> QColor:
    c = QColor(h)
    c.setAlpha(max(0, min(255, int(a))))
    return c


# ── a floating display ────────────────────────────────────────────────────────


def _chamfer(r: QRectF, c: float = 14) -> QPainterPath:
    """A panel's outline."""
    path = QPainterPath()
    path.addRoundedRect(r, 12, 12)
    return path


GLASS, INK, INK_DIM = "#12151b", "#f4f6f9", "#aab2c0"          # over a camera picture it is always dark glass


class HoloPaint:
    def _bake(self) -> QPixmap:
        """A little shade top and bottom, so the text there reads on any picture."""
        W, H = self.width(), self.height()
        pm = QPixmap(W, H)
        pm.fill(Qt.GlobalColor.transparent)
        p = QPainter(pm)
        for y0, y1 in ((0, 90), (H, H - 90)):
            g = QLinearGradient(0, y0, 0, y1)
            g.setColorAt(0, QColor(0, 0, 0, 120)); g.setColorAt(1, QColor(0, 0, 0, 0))
            p.fillRect(QRectF(0, min(y0, y1), W, 90), g)
        p.end()
        return pm

    def _paint_faces(self, p: QPainter, col: QColor, now: float) -> None:
        if now - self._faces_at > 1.5:
            return
        for f in self._faces:
            x, y, w, h = f["box"]
            a, b = self._to_px(x, y), self._to_px(x + w, y + h)
            r = QRectF(a, b).normalized().adjusted(-8, -8, 8, 8)
            known = bool(f.get("name"))
            c = QColor("#ffffff") if known else QColor("#f0b35a")
            p.setPen(QPen(_qc(c.name(), 210), 1.6)); p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(r, 14, 14)
            label = f["name"] if known else "Someone new"
            sub = (f.get("detail") or f"{f.get('score', 0):.0%} match") if known else "Not saved yet"
            p.setFont(F(9.5, display=True))
            tw = p.fontMetrics().horizontalAdvance(label)
            p.setFont(F(8.5)); tw = max(tw, min(230, p.fontMetrics().horizontalAdvance(sub)))
            tag = QRectF(r.left(), r.top() - 54, tw + 28, 46)
            p.setPen(Qt.PenStyle.NoPen); p.setBrush(_qc(GLASS, 215)); p.drawRoundedRect(tag, 9, 9)
            p.setFont(F(9.5, display=True)); p.setPen(QColor(INK))
            p.drawText(tag.adjusted(13, 5, -8, -20), Qt.AlignmentFlag.AlignVCenter, label)
            p.setFont(F(8.5)); p.setPen(QColor(INK_DIM))
            p.drawText(tag.adjusted(13, 22, -8, -4), Qt.AlignmentFlag.AlignVCenter,
                       p.fontMetrics().elidedText(sub, Qt.TextElideMode.ElideRight, int(tag.width() - 20)))

    def _paint_hands(self, p: QPainter, col: QColor) -> None:
        for i, hand in enumerate(self._hands[:2]):
            pts = [self._to_px(lm[0], lm[1]) for lm in hand]
            if len(pts) < 21:
                continue
            for w, a in ((2.0, 200),):                          # bones: glow, then core
                p.setPen(QPen(_qc(col.name(), a), w, cap=Qt.PenCapStyle.RoundCap))
                for u, v in BONES:
                    p.drawLine(pts[u], pts[v])
            p.setPen(Qt.PenStyle.NoPen)
            for k, q in enumerate(pts):
                rad = 4.5 if k in TIPS else 2.5
                p.setBrush(QColor("#ffffff") if k in TIPS else col); p.drawEllipse(q, rad, rad)
            st = self._hand_state[i] if i < len(self._hand_state) else None
            if not st:
                continue
            tr = list(st["trail"])                                      # fingertip trail
            for k in range(1, len(tr)):
                p.setPen(QPen(_qc(col.name(), 200 * k / len(tr)), 1 + 3 * k / len(tr), cap=Qt.PenCapStyle.RoundCap))
                p.drawLine(QPointF(*tr[k - 1]), QPointF(*tr[k]))
            c = QPointF(st["x"], st["y"])
            if st["pinch"]:                                             # pinch: a locked ring
                p.setPen(QPen(QColor("#ffffff"), 2)); p.setBrush(_qc(col.name(), 70)); p.drawEllipse(c, 14, 14)
            else:
                p.setPen(QPen(_qc(col.name(), 200), 1.5)); p.setBrush(Qt.BrushStyle.NoBrush); p.drawEllipse(c, 18, 18)
            if st["open"] and st["open_since"] and self.wheel is None:  # palm charge: fills as you hold
                k = min(1.0, (time.monotonic() - st["open_since"]) / PALM_HOLD_S)
                pc = QPointF(*st["palm"])
                p.setPen(QPen(_qc(col.name(), 230), 3, cap=Qt.PenCapStyle.RoundCap))
                p.drawArc(QRectF(pc.x() - 34, pc.y() - 34, 68, 68), 90 * 16, int(-360 * 16 * k))

    def _paint_panels(self, p: QPainter, col: QColor, now: float) -> None:
        W, H = self.width(), self.height()
        for pnl in self.panels:
            age = now - pnl.born
            e = 1 - (1 - min(1.0, age / 0.42)) ** 3
            if pnl.closing >= 0:
                e = (1 - pnl.closing) ** 2
            if e <= 0.01:
                continue
            r = pnl.rect(W, H)
            c = r.center()
            p.save()
            p.translate(c)
            p.scale(0.6 + 0.4 * e, (0.2 + 0.8 * e) if pnl.closing < 0 else e)
            p.translate(-c)
            p.setOpacity(e)
            p.drawPixmap(QPointF(r.left() - 14, r.top() - 14), self._chrome_pixmap(r.width(), r.height(), col))
            if pnl.grab is not None:                                    # held
                p.setPen(QPen(col, 2)); p.setBrush(Qt.BrushStyle.NoBrush); p.drawPath(_chamfer(r))
            p.setFont(F(9.5, display=True)); p.setPen(QColor(INK))
            p.drawText(QRectF(r.left() + 16, r.top() + 5, r.width() - 32, 26), Qt.AlignmentFlag.AlignVCenter,
                       pnl.title.capitalize() if pnl.title.isupper() else pnl.title)
            try:
                self._content(p, pnl, QRectF(r.left() + 16, r.top() + 36, r.width() - 32, r.height() - 48), col)
            except Exception:
                pass
            p.restore()

    def _chrome_pixmap(self, w: float, h: float, col: QColor) -> QPixmap:
        """A panel's surface, drawn once per size and then just blitted."""
        key = (int(w), int(h))
        pm = self._chrome.get(key)
        if pm is not None:
            return pm
        if len(self._chrome) > 48:
            self._chrome.clear()
        pad = 14
        pm = QPixmap(int(w) + 2 * pad, int(h) + 2 * pad)
        pm.fill(Qt.GlobalColor.transparent)
        q = QPainter(pm)
        q.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(pad, pad, int(w), int(h))
        q.setPen(Qt.PenStyle.NoPen); q.setBrush(QColor(0, 0, 0, 14))
        for k in range(8):
            q.drawRoundedRect(r.adjusted(-k, -k + 3, k, k + 3), 12 + k, 12 + k)
        q.setBrush(_qc(GLASS, 214)); q.setPen(QPen(QColor(255, 255, 255, 38), 1)); q.drawRoundedRect(r, 12, 12)
        q.end()
        self._chrome[key] = pm
        return pm

    def _content(self, p: QPainter, pnl, r: QRectF, col: QColor) -> None:
        white = QColor(INK)
        k = pnl.kind
        paint = getattr(self, "_painters", {}).get(k)
        if paint is not None:                                           # a plugin's display
            try:
                paint(p, r, col, time.monotonic())
            except Exception as exc:
                p.setFont(F(8.5)); p.setPen(QColor("#f0b35a"))
                p.drawText(r, Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, f"This display has a problem: {exc}"[:80])
            return
        if k == "clock":
            p.setFont(F(28 * pnl.scale ** 0.5, display=True)); p.setPen(white)
            p.drawText(r.adjusted(0, -6, 0, -24), Qt.AlignmentFlag.AlignCenter, time.strftime("%H:%M"))
            p.setFont(F(9.5)); p.setPen(QColor(INK_DIM))
            p.drawText(r.adjusted(0, r.height() - 26, 0, 0), Qt.AlignmentFlag.AlignCenter, time.strftime("%A %d %B"))
            return
        rows = self.providers.get(k, lambda: [])() or []
        if k == "system":                                               # bars
            y = r.top() + 2
            for label, val, text in rows[:4]:
                p.setFont(F(8.5)); p.setPen(QColor(INK_DIM))
                p.drawText(QRectF(r.left(), y, 70, 16), Qt.AlignmentFlag.AlignVCenter, label)
                p.drawText(QRectF(r.right() - 60, y, 60, 16), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, text)
                bar = QRectF(r.left() + 62, y + 6, r.width() - 126, 4)
                p.setPen(Qt.PenStyle.NoPen); p.setBrush(QColor(255, 255, 255, 40)); p.drawRoundedRect(bar, 2, 2)
                p.setBrush(col); p.drawRoundedRect(QRectF(bar.left(), bar.top(), bar.width() * max(0, min(1, val / 100)), 4), 2, 2)
                y += 22
            return
        p.setFont(F(8.5)); p.setPen(white)
        y = r.top()
        for line in (rows or ["Nothing yet"])[:5]:
            p.drawText(QRectF(r.left(), y, r.width(), 18), Qt.AlignmentFlag.AlignVCenter,
                       p.fontMetrics().elidedText(str(line), Qt.TextElideMode.ElideRight, int(r.width())))
            y += 19

    def _paint_wheel(self, p: QPainter, col: QColor, now: float) -> None:
        w = self.wheel
        cx, cy = w["x"] * self.width(), w["y"] * self.height()
        e = min(1.0, (now - w["born"]) / 0.35)
        two = len(self.displays) > 10
        p.setBrush(Qt.BrushStyle.NoBrush)
        for R in ((108, 196) if two else (108,)):
            p.setPen(QPen(QColor(255, 255, 255, int(90 * e)), 1.2)); p.drawEllipse(QPointF(cx, cy), R * e, R * e)
        for k, (x, y) in enumerate(self._wheel_items()):
            hot = w.get("hover") == k
            rad = (29 if hot else 24) if two else (32 if hot else 27)
            p.setBrush(col if hot else _qc(GLASS, 225)); p.setPen(QPen(QColor(255, 255, 255, 70), 1))
            p.drawEllipse(QPointF(x, y), rad, rad)
            p.setFont(F(8, QFont.Weight.Medium)); p.setPen(QColor(INK))
            label = self.displays[k][1].split(" ·")[0]
            label = label.capitalize() if label.isupper() else label
            words = label.split()
            if len(words) > 1 and p.fontMetrics().horizontalAdvance(label) > rad * 2 - 6:
                label = words[0] + "\n" + " ".join(words[1:])          # two short lines beat one squashed one
            p.drawText(QRectF(x - rad, y - 14, rad * 2, 28), Qt.AlignmentFlag.AlignCenter, label)

    def _paint_trash(self, p: QPainter, now: float) -> None:
        c = QPointF(self.width() / 2, self.height() - 82)
        import theme
        p.setPen(QPen(QColor(255, 255, 255, 90), 1)); p.setBrush(QColor("#c2384d")); p.drawEllipse(c, 30, 30)
        theme.paint_icon(p, QRectF(c.x() - 12, c.y() - 12, 24, 24), "trash-2", "#ffffff")

    def _paint_chrome(self, p: QPainter, col: QColor, C) -> None:
        W, H = self.width(), self.height()
        off = self._engine is None or self._px is None
        ink, dim = (QColor(C.WHITE), QColor(C.TEXT_DIM)) if off else (QColor(INK), QColor(INK_DIM))
        p.setFont(F(14, display=True)); p.setPen(ink)
        p.drawText(QRectF(22, 16, 300, 26), Qt.AlignmentFlag.AlignVCenter, "Holo Desk")
        if off:
            from hub_views import _empty
            _empty(p, W, H, C, "camera", "The camera is off" if self._engine is None else "Starting the camera",
                   "Turn on Camera and hand gestures in Settings." if self._engine is None else "")
            return
        fps = (len(self._fps) - 1) / max(1e-3, self._fps[-1] - self._fps[0]) if len(self._fps) > 2 else 0
        n, m = len(self._hands), len(self._faces)
        p.setFont(F(8.5)); p.setPen(dim)
        p.drawText(QRectF(W - 342, 16, 320, 26), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                   f"{n} hand{'s' * (n != 1)}, {m} face{'s' * (m != 1)}, {fps:.0f} fps")
        hint = "Open palm: displays     Pinch: grab     Clap: menu     Swipe: next"
        if self._faceworker.error:
            hint = "Face recognition: " + self._faceworker.error
        p.setFont(F(9)); p.setPen(ink)
        p.drawText(QRectF(0, H - 34, W, 20), Qt.AlignmentFlag.AlignCenter, hint)
