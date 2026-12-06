"""How the Holo Desk is drawn: the baked desk, faces, hands, displays, the wheel,
the drop zone and the chrome. A mixin for HoloDeskView (hub_holodesk), kept
apart so each file stays readable; it only reads the view's state."""
from __future__ import annotations

import math
import time

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import (QColor, QConicalGradient, QLinearGradient, QPainter, QPainterPath, QPen,
                         QPixmap, QRadialGradient)

from hub_fonts import F

BONES = ((0, 1), (1, 2), (2, 3), (3, 4), (0, 5), (5, 6), (6, 7), (7, 8), (5, 9), (9, 10), (10, 11), (11, 12),
         (9, 13), (13, 14), (14, 15), (15, 16), (13, 17), (17, 18), (18, 19), (19, 20), (0, 17))
TIPS = (4, 8, 12, 16, 20)
DISPLAYS = (("clock", "CLOCK"), ("system", "SYSTEM"), ("planner", "PLANNER"), ("tasks", "TASKS"),
            ("today", "TODAY"), ("people", "PEOPLE"))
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
    """A panel outline with two cut corners (top-left, bottom-right)."""
    path = QPainterPath(QPointF(r.left() + c, r.top()))
    for pt in ((r.right(), r.top()), (r.right(), r.bottom() - c), (r.right() - c, r.bottom()), (r.left(), r.bottom()),
               (r.left(), r.top() + c)):
        path.lineTo(QPointF(*pt))
    path.closeSubpath()
    return path


class HoloPaint:
    def _bake(self) -> QPixmap:
        """Grid desk, scanlines, vignette: everything that never moves."""
        C = _C()
        W, H = self.width(), self.height()
        pm = QPixmap(W, H)
        pm.fill(Qt.GlobalColor.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        col = QColor(C.PRI)
        hz = H * 0.62                                                   # the desk's horizon
        clear = getattr(self, "clear", False)
        k_grid = 0.35 if clear else 1.0                                 # clear: a faint desk, you stay visible
        for k in range(0, 15):                                          # receding lines
            t = k / 14
            y = hz + (H - hz) * (t ** 2.1)
            p.setPen(QPen(_qc(col.name(), (18 + 70 * t) * k_grid), 1))
            p.drawLine(QPointF(0, y), QPointF(W, y))
        for k in range(-12, 13):                                        # converging lines
            p.setPen(QPen(_qc(col.name(), 55 * k_grid), 1))
            p.drawLine(QPointF(W / 2 + k * W * 0.018, hz), QPointF(W / 2 + k * W * 0.16, H))
        glow = QLinearGradient(0, hz - 30, 0, hz + 40)
        glow.setColorAt(0, _qc(col.name(), 0)); glow.setColorAt(0.5, _qc(col.name(), 60 * k_grid)); glow.setColorAt(1, _qc(col.name(), 0))
        p.fillRect(QRectF(0, hz - 30, W, 70), glow)
        if not clear:
            for y in range(0, H, 3):                                    # scanlines
                p.fillRect(QRectF(0, y, W, 1), QColor(0, 0, 0, 46))
        vig = QRadialGradient(QPointF(W / 2, H / 2), max(W, H) * 0.72)
        vig.setColorAt(0.55, QColor(0, 0, 0, 0)); vig.setColorAt(1, QColor(0, 0, 0, 90 if clear else 210))
        p.fillRect(QRectF(0, 0, W, H), vig)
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
            c = col if known else QColor("#ffb347")
            arm = min(r.width(), r.height()) * 0.22
            p.setPen(QPen(c, 2.2)); p.setBrush(Qt.BrushStyle.NoBrush)
            for (px, py, dx, dy) in ((r.left(), r.top(), 1, 1), (r.right(), r.top(), -1, 1),
                                     (r.left(), r.bottom(), 1, -1), (r.right(), r.bottom(), -1, -1)):
                p.drawLine(QPointF(px, py), QPointF(px + dx * arm, py))
                p.drawLine(QPointF(px, py), QPointF(px, py + dy * arm))
            p.setPen(QPen(_qc(c.name(), 60), 1)); p.drawRect(r)
            if not known or now - f.get("seen", 0) < 0.8:               # identifying: a scan bar runs the box
                yy = r.top() + (math.sin(now * 4) * 0.5 + 0.5) * r.height()
                g = QLinearGradient(0, yy - 12, 0, yy + 2)
                g.setColorAt(0, _qc(c.name(), 0)); g.setColorAt(1, _qc(c.name(), 120))
                p.fillRect(QRectF(r.left(), yy - 12, r.width(), 14), g)
            label = f["name"].upper() if known else "UNIDENTIFIED"
            sub = (f.get("detail") or f"match {f.get('score', 0):.0%}") if known else "not in memory"
            p.setFont(F(9, display=True))
            tw = max(p.fontMetrics().horizontalAdvance(label), 90) + 24
            tag = QRectF(r.left(), r.top() - 40, max(tw, min(260, len(sub) * 6.4 + 24)), 34)
            path = QPainterPath(); path.addRoundedRect(tag, 6, 6)
            p.fillPath(path, QColor(2, 12, 18, 220)); p.setPen(QPen(c, 1)); p.drawPath(path)
            p.fillRect(QRectF(tag.left(), tag.top(), 3, tag.height()), c)
            p.setPen(c.lighter(140)); p.drawText(tag.adjusted(10, 3, -6, -16), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, label)
            p.setFont(F(7, mono=True)); p.setPen(_qc("#d8f8ff", 190))
            p.drawText(tag.adjusted(10, 17, -6, -2), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                       p.fontMetrics().elidedText(sub, Qt.TextElideMode.ElideRight, int(tag.width() - 16)))

    def _paint_hands(self, p: QPainter, col: QColor) -> None:
        for i, hand in enumerate(self._hands[:2]):
            pts = [self._to_px(lm[0], lm[1]) for lm in hand]
            if len(pts) < 21:
                continue
            for w, a in ((7, 40), (2.2, 220)):                          # bones: glow, then core
                p.setPen(QPen(_qc(col.name(), a), w, cap=Qt.PenCapStyle.RoundCap))
                for u, v in BONES:
                    p.drawLine(pts[u], pts[v])
            p.setPen(Qt.PenStyle.NoPen)
            for k, q in enumerate(pts):
                rad = 5.5 if k in TIPS else 3
                g = QRadialGradient(q, rad * 2.4)
                g.setColorAt(0, QColor(255, 255, 255, 230)); g.setColorAt(0.4, _qc(col.name(), 200)); g.setColorAt(1, _qc(col.name(), 0))
                p.setBrush(g); p.drawEllipse(q, rad * 2.4, rad * 2.4)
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
            flick = 1.0 if age > 0.5 or pnl.closing >= 0 else (0.55 + 0.45 * (math.sin(age * 90) > -0.3))
            p.setOpacity(e * flick)
            pad = 14
            p.drawPixmap(QPointF(r.left() - pad, r.top() - pad), self._chrome_pixmap(r.width(), r.height(), col))
            path = _chamfer(r)
            hot = pnl.grab is not None
            if hot:                                                    # held: it burns brighter
                for k in (6, 3):
                    p.setPen(QPen(_qc(col.name(), 70 if k == 3 else 35), k)); p.setBrush(Qt.BrushStyle.NoBrush); p.drawPath(path)
            cg = QConicalGradient(c, -((now * 90) % 360))
            cg.setColorAt(0, col.lighter(170)); cg.setColorAt(0.12, _qc(col.name(), 0)); cg.setColorAt(0.88, _qc(col.name(), 0)); cg.setColorAt(1, col.lighter(170))
            p.setPen(QPen(cg, 1.8)); p.setBrush(Qt.BrushStyle.NoBrush); p.drawPath(path)
            sweep = ((now + hash(pnl.kind) % 7) % 4.5) / 4.5                # a sheen crossing every few seconds
            if sweep < 0.35:
                x = r.left() - 60 + (r.width() + 120) * sweep / 0.35
                sh = QLinearGradient(QPointF(x - 40, r.top()), QPointF(x + 40, r.bottom()))
                sh.setColorAt(0, _qc("#ffffff", 0)); sh.setColorAt(0.5, _qc("#ffffff", 22)); sh.setColorAt(1, _qc("#ffffff", 0))
                p.save(); p.setClipPath(path); p.fillRect(r, sh); p.restore()
            p.setFont(F(8, display=True)); p.setPen(col.lighter(150))
            p.drawText(QRectF(r.left() + 22, r.top() + 4, r.width() - 80, 20), Qt.AlignmentFlag.AlignVCenter, pnl.title)
            p.setFont(F(6.5, mono=True)); p.setPen(_qc(col.name(), 150))
            p.drawText(QRectF(r.right() - 74, r.top() + 4, 56, 20), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight,
                       f"{pnl.kind[:4].upper()}·{abs(hash(pnl.kind)) % 90 + 10:02d}")
            live = 0.45 + 0.55 * (math.sin(now * 4 + hash(pnl.kind)) * 0.5 + 0.5)
            p.setPen(Qt.PenStyle.NoPen); p.setBrush(_qc(col.name(), 255 * live)); p.drawEllipse(QPointF(r.left() + 13, r.top() + 14), 2.6, 2.6)
            try:
                self._content(p, pnl, QRectF(r.left() + 14, r.top() + 34, r.width() - 28, r.height() - 44), col)
            except Exception:
                pass
            p.restore()

    def _chrome_pixmap(self, w: float, h: float, col: QColor) -> QPixmap:
        """A panel's static layer -- glow, glass, grid, header strip, border,
        brackets, ticks -- drawn once per size and colour, then just blitted."""
        key = (int(w), int(h), col.name(), getattr(self, "clear", False))
        pm = self._chrome.get(key)
        if pm is not None:
            return pm
        if len(self._chrome) > 48:
            self._chrome.clear()
        pad, hx = 14, col.name()
        pm = QPixmap(int(w) + 2 * pad, int(h) + 2 * pad)
        pm.fill(Qt.GlobalColor.transparent)
        q = QPainter(pm)
        q.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(pad, pad, int(w), int(h))
        path = _chamfer(r)
        for k, a in ((11, 10), (7, 20), (3.5, 38)):                  # soft outer glow
            q.setPen(QPen(_qc(hx, a), k)); q.setBrush(Qt.BrushStyle.NoBrush); q.drawPath(path)
        body = QLinearGradient(r.topLeft(), r.bottomLeft())
        glassy = getattr(self, "clear", False)                          # clear desk: see yourself through the glass
        body.setColorAt(0, QColor(8, 38, 56, 150 if glassy else 218)); body.setColorAt(1, QColor(2, 10, 16, 175 if glassy else 228))
        q.fillPath(path, body)
        q.save(); q.setClipPath(path)
        q.setPen(QPen(_qc(hx, 14), 1))
        for x in range(int(r.left()) + 12, int(r.right()), 12):
            q.drawLine(QPointF(x, r.top()), QPointF(x, r.bottom()))
        for y in range(int(r.top()) + 12, int(r.bottom()), 12):
            q.drawLine(QPointF(r.left(), y), QPointF(r.right(), y))
        hdr = QRectF(r.left(), r.top(), r.width(), 27)
        hg = QLinearGradient(hdr.topLeft(), hdr.topRight())
        hg.setColorAt(0, _qc(hx, 80)); hg.setColorAt(0.55, _qc(hx, 18)); hg.setColorAt(1, _qc(hx, 0))
        q.fillRect(hdr, hg)
        q.setPen(QPen(_qc(hx, 110), 1)); q.drawLine(QPointF(r.left(), r.top() + 27), QPointF(r.right() - 16, r.top() + 27))
        q.restore()
        q.setPen(QPen(_qc(hx, 165), 1.2)); q.drawPath(path)
        L, o = 12, 5                                                   # brackets, just outside the corners
        q.setPen(QPen(QColor(col).lighter(160), 1.6))
        for (x, y, dx, dy) in ((r.right() + o, r.top() - o, -1, 1), (r.left() - o, r.bottom() + o, 1, -1)):
            q.drawLine(QPointF(x, y), QPointF(x + dx * L, y)); q.drawLine(QPointF(x, y), QPointF(x, y + dy * L))
        q.setPen(QPen(_qc(hx, 120), 1))
        for i in range(10):                                            # ticks along the foot
            x = r.right() - 30 - i * 6
            q.drawLine(QPointF(x, r.bottom() - 4), QPointF(x, r.bottom() - (8 if i % 5 == 0 else 6)))
        q.end()
        self._chrome[key] = pm
        return pm

    def _content(self, p: QPainter, pnl, r: QRectF, col: QColor) -> None:
        white = QColor("#e8fbff")
        k = pnl.kind
        paint = getattr(self, "_painters", {}).get(k)
        if paint is not None:                                           # a plugin's display
            try:
                paint(p, r, col, time.monotonic())
            except Exception as exc:
                p.setFont(F(8, mono=True)); p.setPen(_qc("#ffb347", 220))
                p.drawText(r, Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, f"display error: {exc}"[:80])
            return
        if k == "clock":
            p.setFont(F(28 * pnl.scale ** 0.5, display=True)); p.setPen(white)
            p.drawText(r.adjusted(0, -6, 0, -24), Qt.AlignmentFlag.AlignCenter, time.strftime("%H:%M:%S"))
            p.setFont(F(9, mono=True)); p.setPen(_qc(col.name(), 220))
            p.drawText(r.adjusted(0, r.height() - 26, 0, 0), Qt.AlignmentFlag.AlignCenter, time.strftime("%A %d %B").upper())
            return
        rows = self.providers.get(k, lambda: [])() or []
        if k == "system":                                               # bars
            y = r.top() + 2
            for label, val, text in rows[:4]:
                p.setFont(F(7.5, mono=True)); p.setPen(_qc("#cfeff8", 200))
                p.drawText(QRectF(r.left(), y, 60, 16), Qt.AlignmentFlag.AlignVCenter, label)
                p.drawText(QRectF(r.right() - 60, y, 60, 16), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, text)
                bar = QRectF(r.left() + 52, y + 6, r.width() - 116, 4)
                p.fillRect(bar, QColor(255, 255, 255, 25))
                g = QLinearGradient(bar.topLeft(), bar.topRight())
                g.setColorAt(0, _qc(col.name(), 120)); g.setColorAt(1, col.lighter(150))
                p.fillRect(QRectF(bar.left(), bar.top(), bar.width() * max(0, min(1, val / 100)), 4), g)
                y += 22
            return
        p.setFont(F(8.5)); p.setPen(white)
        y = r.top()
        for line in (rows or ["—"])[:5]:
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
            p.setPen(QPen(_qc(col.name(), 110 * e), 1.4, Qt.PenStyle.DashLine)); p.drawEllipse(QPointF(cx, cy), R * e, R * e)
            pen = QPen(_qc(col.name(), 200 * e), 3); pen.setCapStyle(Qt.PenCapStyle.FlatCap); p.setPen(pen)
            for k in range(3):                                         # bright arcs sweeping round each ring
                p.drawArc(QRectF(cx - R * e, cy - R * e, 2 * R * e, 2 * R * e), int(((now * (60 if R < 150 else -40)) + k * 120) * 16) % 5760, 22 * 16)
        g = QRadialGradient(QPointF(cx, cy), 60)
        g.setColorAt(0, _qc(col.name(), 90 * e)); g.setColorAt(1, _qc(col.name(), 0))
        p.setPen(Qt.PenStyle.NoPen); p.setBrush(g); p.drawEllipse(QPointF(cx, cy), 60, 60)
        for k, (x, y) in enumerate(self._wheel_items()):
            hot = w.get("hover") == k
            rad = (29 if hot else 24) if two else (32 if hot else 27)
            p.setBrush(QColor(2, 14, 22, 230)); p.setPen(QPen(col.lighter(140) if hot else _qc(col.name(), 200), 2 if hot else 1.3))
            p.drawEllipse(QPointF(x, y), rad, rad)
            if hot:
                p.setPen(QPen(_qc(col.name(), 90), 6)); p.setBrush(Qt.BrushStyle.NoBrush); p.drawEllipse(QPointF(x, y), rad + 5, rad + 5)
            p.setFont(F(6.2 if two else 7, display=True)); p.setPen(QColor("#ffffff") if hot else col.lighter(130))
            label = self.displays[k][1].split(" ·")[0]
            words = label.split()
            if len(words) > 1 and p.fontMetrics().horizontalAdvance(label) > rad * 2 - 6:
                label = words[0] + "\n" + " ".join(words[1:])          # two short lines beat one squashed one
            p.drawText(QRectF(x - rad, y - 14, rad * 2, 28), Qt.AlignmentFlag.AlignCenter, label)

    def _paint_trash(self, p: QPainter, now: float) -> None:
        c = QPointF(self.width() / 2, self.height() - 82)
        red = QColor("#ff5a6e")
        pulse = 0.5 + 0.5 * math.sin(now * 6)
        p.setPen(QPen(_qc(red.name(), 120 + 100 * pulse), 2)); p.setBrush(_qc(red.name(), 30))
        p.drawEllipse(c, 30, 30)
        p.setFont(F(14)); p.setPen(red.lighter(130)); p.drawText(QRectF(c.x() - 30, c.y() - 30, 60, 60), Qt.AlignmentFlag.AlignCenter, "✕")

    def _paint_chrome(self, p: QPainter, col: QColor, C) -> None:
        W, H = self.width(), self.height()
        p.setPen(QPen(_qc(col.name(), 200), 1.6))
        for (x, y, dx, dy) in ((10, 10, 1, 1), (W - 10, 10, -1, 1), (10, H - 10, 1, -1), (W - 10, H - 10, -1, -1)):
            p.drawLine(QPointF(x, y), QPointF(x + dx * 28, y)); p.drawLine(QPointF(x, y), QPointF(x, y + dy * 28))
        fps = (len(self._fps) - 1) / max(1e-3, self._fps[-1] - self._fps[0]) if len(self._fps) > 2 else 0
        p.setFont(F(8, display=True)); p.setPen(col.lighter(130))
        p.drawText(QRectF(46, 12, 300, 18), Qt.AlignmentFlag.AlignVCenter, "◈  HOLO DESK")
        known = sum(1 for f in self._faces if f.get("name"))
        stats = f"{len(self._hands)} HAND{'S' * (len(self._hands) != 1)} · {len(self._faces)} FACE{'S' * (len(self._faces) != 1)}" \
                f"{f' · {known} KNOWN' if known else ''} · {fps:.0f} FPS"
        p.setFont(F(7.5, mono=True)); p.setPen(_qc(col.name(), 200))
        p.drawText(QRectF(W - 340, 12, 300, 18), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, stats)
        if self._engine is None or self._px is None:
            p.setFont(F(11)); p.setPen(_qc(col.name(), 200))
            msg = "camera is off — turn on Camera + gestures" if self._engine is None else "linking to the camera…"
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, msg)
        hint = "OPEN PALM — DISPLAYS   ·   PINCH — GRAB   ·   DROP ON ✕ — CLOSE   ·   CLAP — MENU   ·   SWIPE → NEXT"
        if self._faceworker.error:
            hint = "FACE ID: " + self._faceworker.error.upper()
        p.setFont(F(7, mono=True)); p.setPen(_qc(col.name(), 150))
        p.drawText(QRectF(0, H - 22, W, 16), Qt.AlignmentFlag.AlignCenter, hint)
