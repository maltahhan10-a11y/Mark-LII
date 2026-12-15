"""The hub's navigation: a grouped side rail and a ⌘K command palette.

Every hub section is one click away on the rail, grouped so fifteen entries
read as four short lists. The rail collapses to icons. The palette reaches
the same sections plus the hub's actions by typing, and anything that is
not a command goes to the assistant as a question.

Both are painted by hand: a rail of buttons in stylesheets cost a relayout
per hover, this costs one repaint.
"""
from __future__ import annotations

from PyQt6.QtCore import QEasingCurve, QPointF, QRectF, Qt, QVariantAnimation, pyqtSignal
from PyQt6.QtGui import QColor, QKeyEvent, QLinearGradient, QPainter, QPainterPath, QPen
from PyQt6.QtWidgets import QLineEdit, QWidget

from hub_fonts import F
from hub_icons import draw_glyph


def _C():
    from ui import C
    return C


def _q(hexs: str, a: int = 255) -> QColor:
    c = QColor(hexs)
    c.setAlpha(a)
    return c


GROUPS = (
    ("COMMAND", (("overview", "icon:layout-dashboard", "Overview"), ("tasks", "icon:list-checks", "Tasks"),
                 ("screen", "icon:monitor", "Screen"), ("camera", "icon:hand", "Holo Desk"),
                 ("globe", "icon:globe", "Globe"), ("command", "icon:command", "Command"))),
    ("ASSIST", (("skills", "icon:sparkles", "Skills"), ("planner", "icon:timer", "Planner"),
                ("sketch", "icon:pen-tool", "Sketchlab"), ("memory", "icon:brain", "Memory"))),
    ("SYSTEMS", (("telemetry", "icon:activity", "Systems"), ("logs", "icon:scroll-text", "Logs"),
                 ("files", "icon:folder", "Files"), ("content", "icon:file-text", "Content"))),
    ("CONFIG", (("plugins", "icon:puzzle", "Plugins"), ("audio", "icon:audio-lines", "Audio"),
                ("settings", "icon:settings", "Settings"), ("remote", "icon:radio", "Remote"),
                ("controls", "icon:sliders-horizontal", "Controls"))),
)
WIDE, NARROW = 176, 58
ROW, HEAD, TOP = 29, 22, 56


class NavRail(QWidget):
    section_requested = pyqtSignal(str)
    palette_requested = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMouseTracking(True)
        self._active = "overview"
        self._hover = ""
        self._badges: dict[str, str] = {}
        self._cpu: list[float] = []
        self._mem = 0.0
        self._wide = True
        self._w = float(WIDE)
        self.setFixedWidth(WIDE)
        self._anim = QVariantAnimation(self)
        self._anim.setDuration(220)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._anim.valueChanged.connect(self._set_w)

    # ── API ──────────────────────────────────────────────────────────────
    def set_active(self, key: str) -> None:
        if key != self._active:
            self._active = key
            self.update()

    def set_badge(self, key: str, text: str) -> None:
        if self._badges.get(key, "") != text:
            if text:
                self._badges[key] = text
            else:
                self._badges.pop(key, None)
            self.update()

    def set_vitals(self, cpu: float, mem: float) -> None:
        self._cpu = (self._cpu + [max(0.0, min(100.0, cpu))])[-40:]
        self._mem = max(0.0, min(100.0, mem))
        self.update()

    def toggle(self) -> None:
        self._wide = not self._wide
        self._anim.stop()
        self._anim.setStartValue(self._w)
        self._anim.setEndValue(float(WIDE if self._wide else NARROW))
        self._anim.start()

    def _set_w(self, v) -> None:
        self._w = float(v)
        self.setFixedWidth(int(self._w))
        self.update()

    # ── layout ───────────────────────────────────────────────────────────
    def _rows(self):
        """(kind, key, glyph, label, rect) for every head and item.

        Rows shrink (down to 22 px) when the hub is short, so the last group
        never slides under the vitals box at the bottom.
        """
        n_items = sum(len(items) for _h, items in GROUPS)
        room = self.height() - TOP - 66
        head = HEAD if room >= len(GROUPS) * HEAD + n_items * ROW else 17
        row = max(22.0, min(float(ROW), (room - len(GROUPS) * head) / max(1, n_items)))
        y, out = TOP, []
        for grp, items in GROUPS:
            out.append(("head", grp, "", grp, QRectF(0, y, self.width(), head)))
            y += head
            for key, glyph, label in items:
                out.append(("item", key, glyph, label, QRectF(6, y, self.width() - 12, row - 3)))
                y += row
        return out

    def _hit(self, pos) -> str:
        if QRectF(8, 12, self.width() - 16, 30).contains(pos):
            return "__palette" if self._w > 120 and pos.x() > 44 else "__toggle"
        for kind, key, _g, _l, r in self._rows():
            if kind == "item" and r.contains(pos):
                return key
        return ""

    def mouseMoveEvent(self, e):
        h = self._hit(e.position())
        if h != self._hover:
            self._hover = h
            self.setCursor(Qt.CursorShape.PointingHandCursor if h else Qt.CursorShape.ArrowCursor)
            label = next((l for _k, k, _g, l, _r in self._rows() if k == h), "")
            self.setToolTip({"__toggle": "Collapse / expand  (⌘\\)", "__palette": "Command palette  (⌘K)"}.get(h, label if self._w < 120 else ""))
            self.update()

    def leaveEvent(self, e):
        self._hover = ""
        self.update()

    def mouseReleaseEvent(self, e):
        h = self._hit(e.position())
        if h == "__toggle":
            self.toggle()
        elif h == "__palette":
            self.palette_requested.emit()
        elif h:
            self.section_requested.emit(h)

    # ── paint ────────────────────────────────────────────────────────────
    def paintEvent(self, _):
        C = _C()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        W, H = self.width(), self.height()
        wide = self._w > 120
        g = QLinearGradient(0, 0, W, 0)
        g.setColorAt(0, _q(C.DARK)); g.setColorAt(1, _q(C.BG))
        p.fillRect(self.rect(), g)
        p.setPen(QPen(_q(C.BORDER), 1)); p.drawLine(W - 1, 0, W - 1, H)

        # top: collapse chevron + search pill
        tog = QRectF(10, 14, 30, 26)
        p.setPen(QPen(_q(C.PRI if self._hover == "__toggle" else C.TEXT_DIM), 1.6))
        cx, cy = tog.center().x(), tog.center().y()
        d = 1 if wide else -1
        for off in (-3, 4):
            p.drawLine(QPointF(cx + off + 3*d, cy - 5), QPointF(cx + off - 3*d, cy))
            p.drawLine(QPointF(cx + off - 3*d, cy), QPointF(cx + off + 3*d, cy + 5))
        if wide:
            pill = QRectF(46, 14, W - 58, 26)
            hot = self._hover == "__palette"
            p.setPen(QPen(_q(C.PRI if hot else C.BORDER_B, 220), 1))
            p.setBrush(_q(C.PRI_GHO if hot else C.PANEL2))
            p.drawRoundedRect(pill, 13, 13)
            p.setFont(F(8.5, mono=True)); p.setPen(_q(C.TEXT_MED))
            p.drawText(pill.adjusted(12, 0, 0, 0), Qt.AlignmentFlag.AlignVCenter, "Search")
            p.setPen(_q(C.PRI_DIM))
            p.drawText(pill.adjusted(0, 0, -10, 0), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, "⌘K")

        for kind, key, glyph, label, r in self._rows():
            if r.bottom() > H - (64 if wide else 40):
                break
            if kind == "head":
                if wide:
                    p.setFont(F(6.5)); p.setPen(_q(C.TEXT_DIM, 200))
                    p.drawText(r.adjusted(18, 4, 0, 0), Qt.AlignmentFlag.AlignVCenter, " ".join(label))
                else:
                    p.setPen(QPen(_q(C.BORDER), 1)); p.drawLine(QPointF(16, r.center().y() + 2), QPointF(W - 16, r.center().y() + 2))
                continue
            on, hov = key == self._active, key == self._hover
            if on:
                gg = QLinearGradient(r.left(), 0, r.right(), 0)
                gg.setColorAt(0, _q(C.PRI, 70)); gg.setColorAt(1, _q(C.PRI, 0))
                p.setPen(Qt.PenStyle.NoPen); p.setBrush(gg); p.drawRoundedRect(r, 6, 6)
                p.setBrush(_q(C.PRI)); p.drawRoundedRect(QRectF(r.left(), r.top() + 5, 3, r.height() - 10), 1.5, 1.5)
                for k in range(3):                        # soft glow on the bar
                    p.setBrush(_q(C.PRI, 40 - k*12)); p.drawRoundedRect(QRectF(r.left() - k, r.top() + 4 - k, 3 + 2*k, r.height() - 8 + 2*k), 3, 3)
            elif hov:
                p.setPen(Qt.PenStyle.NoPen); p.setBrush(_q(C.PRI, 22)); p.drawRoundedRect(r, 6, 6)
            col = _q(C.PRI) if on else (_q(C.TEXT) if hov else _q(C.TEXT_MED))
            p.setPen(col); p.setFont(F(10.5, mono=False))
            gx = r.left() + (14 if wide else (r.width() - 18) / 2)
            draw_glyph(p, QRectF(gx, r.top(), 18, r.height()), glyph, col, size=16)
            if wide:
                p.setFont(F(9.5, weight=None))
                p.drawText(r.adjusted(40, 0, -8, 0), Qt.AlignmentFlag.AlignVCenter, label.upper())
            badge = self._badges.get(key)
            if badge:
                p.setFont(F(6.5, mono=True))
                bw = max(16, p.fontMetrics().horizontalAdvance(badge) + 10)
                br = QRectF(r.right() - bw - 6, r.center().y() - 7, bw, 14) if wide else QRectF(r.right() - 16, r.top() + 2, 14, 12)
                p.setPen(Qt.PenStyle.NoPen); p.setBrush(_q(C.ACC if key == "tasks" else C.PRI))
                p.drawRoundedRect(br, 7, 7); p.setPen(_q(C.BG))
                if wide:
                    p.drawText(br, Qt.AlignmentFlag.AlignCenter, badge)

        self._paint_vitals(p, C, W, H, wide)
        p.end()

    def _paint_vitals(self, p, C, W, H, wide):
        cpu = self._cpu[-1] if self._cpu else 0.0
        if not wide:
            for i, (v, col) in enumerate(((cpu, C.PRI), (self._mem, C.ACC2))):
                x = W/2 - 8 + i*10
                p.setPen(Qt.PenStyle.NoPen); p.setBrush(_q(C.BORDER)); p.drawRoundedRect(QRectF(x, H - 36, 5, 26), 2, 2)
                hh = 26*v/100; p.setBrush(_q(col)); p.drawRoundedRect(QRectF(x, H - 10 - hh, 5, hh), 2, 2)
            return
        box = QRectF(10, H - 58, W - 20, 48)
        p.setPen(QPen(_q(C.BORDER_A), 1)); p.setBrush(_q(C.PANEL2, 200)); p.drawRoundedRect(box, 8, 8)
        p.setFont(F(6.5, mono=True)); p.setPen(_q(C.TEXT_DIM))
        p.drawText(box.adjusted(10, 5, 0, 0), Qt.AlignmentFlag.AlignTop, f"CPU {cpu:3.0f}%")
        p.drawText(box.adjusted(0, 5, -10, 0), Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignRight, f"MEM {self._mem:3.0f}%")
        spark = QRectF(box.left() + 10, box.top() + 20, box.width() - 20, 16)
        if len(self._cpu) > 1:
            path = QPainterPath()
            n = len(self._cpu)
            for i, v in enumerate(self._cpu):
                pt = QPointF(spark.left() + spark.width()*i/(n - 1), spark.bottom() - spark.height()*v/100)
                path.moveTo(pt) if i == 0 else path.lineTo(pt)
            fill = QPainterPath(path); fill.lineTo(spark.right(), spark.bottom()); fill.lineTo(spark.left(), spark.bottom()); fill.closeSubpath()
            gg = QLinearGradient(0, spark.top(), 0, spark.bottom()); gg.setColorAt(0, _q(C.PRI, 90)); gg.setColorAt(1, _q(C.PRI, 0))
            p.setPen(Qt.PenStyle.NoPen); p.setBrush(gg); p.drawPath(fill)
            p.setPen(QPen(_q(C.PRI), 1.3)); p.setBrush(Qt.BrushStyle.NoBrush); p.drawPath(path)
        mb = QRectF(box.left() + 10, box.bottom() - 8, box.width() - 20, 3)
        p.setPen(Qt.PenStyle.NoPen); p.setBrush(_q(C.BORDER)); p.drawRoundedRect(mb, 1.5, 1.5)
        p.setBrush(_q(C.ACC2)); p.drawRoundedRect(QRectF(mb.left(), mb.top(), mb.width()*self._mem/100, 3), 1.5, 1.5)


# ── command palette ─────────────────────────────────────────────────────────

def _score(query: str, text: str) -> float:
    """Subsequence match with bonuses for word starts and a prefix. 0 = no match."""
    q, t = query.lower(), text.lower()
    if not q:
        return 1.0
    if t.startswith(q):
        return 100.0 - len(t)*0.1
    if q in t:
        return 60.0 - t.index(q)*0.5
    i, s, last = 0, 0.0, -2
    for j, ch in enumerate(t):
        if i < len(q) and ch == q[i]:
            s += 3.0 if (j == 0 or t[j - 1] in " -_/") else (2.0 if j == last + 1 else 1.0)
            last = j
            i += 1
    return s if i == len(q) else 0.0


class CommandPalette(QWidget):
    """Entries are (key, glyph, title, hint). `chosen(key)` or `ask(text)`."""
    chosen = pyqtSignal(str)
    ask = pyqtSignal(str)
    MAX = 8

    def __init__(self, entries, parent=None):
        super().__init__(parent)
        self._entries = list(entries)
        self._shown: list[tuple] = []
        self._sel = 0
        self._fade = 0.0
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)
        self._edit = QLineEdit(self)
        self._edit.setPlaceholderText("Jump to a section, run an action, or ask JARVIS…")
        self._edit.setFrame(False)
        self._edit.textChanged.connect(self._filter)
        self._edit.installEventFilter(self)
        self._anim = QVariantAnimation(self)
        self._anim.setDuration(160)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._anim.valueChanged.connect(lambda v: (setattr(self, "_fade", float(v)), self.update()))
        self.hide()

    def open(self) -> None:
        C = _C()
        par = self.parentWidget()
        self.setGeometry(par.rect())
        self._edit.setFont(F(12))
        self._edit.setStyleSheet(f"QLineEdit {{ background: transparent; color: {C.WHITE}; border: none; selection-background-color: {C.PRI_DIM}; }}")
        self._edit.clear()
        self._filter("")
        self._place()
        self.show(); self.raise_()
        self._edit.setFocus()
        self._anim.stop(); self._anim.setStartValue(0.0); self._anim.setEndValue(1.0); self._anim.start()

    def close_palette(self) -> None:
        self.hide()

    def _card(self) -> QRectF:
        W = min(560, self.width() - 60)
        rows = max(1, len(self._shown))
        h = 58 + rows*40 + 30
        return QRectF((self.width() - W)/2, max(40, self.height()*0.16), W, h)

    def _place(self) -> None:
        c = self._card()
        self._edit.setGeometry(int(c.left() + 46), int(c.top() + 12), int(c.width() - 64), 34)

    def _filter(self, text: str) -> None:
        text = text.strip()
        scored = [(_score(text, f"{e[2]} {e[3]}"), e) for e in self._entries]
        hits = [e for s, e in sorted(scored, key=lambda x: -x[0]) if s > 0][: self.MAX]
        if text:
            hits = hits[: self.MAX - 1] + [("__ask", "✦", f"Ask {self._name()}: “{text}”", "send as a command")]
        self._shown = hits
        self._sel = 0
        self._place()
        self.update()

    def _name(self) -> str:
        try:
            return self.window()._assistant_name
        except Exception:
            return "JARVIS"

    def _commit(self) -> None:
        if not self._shown:
            return
        key = self._shown[self._sel][0]
        text = self._edit.text().strip()
        self.hide()
        if key == "__ask":
            self.ask.emit(text)
        else:
            self.chosen.emit(key)

    def eventFilter(self, obj, e):
        if obj is self._edit and isinstance(e, QKeyEvent) and e.type() == QKeyEvent.Type.KeyPress:
            k = e.key()
            if k in (Qt.Key.Key_Down, Qt.Key.Key_Tab):
                self._sel = (self._sel + 1) % max(1, len(self._shown)); self.update(); return True
            if k == Qt.Key.Key_Up:
                self._sel = (self._sel - 1) % max(1, len(self._shown)); self.update(); return True
            if k in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                self._commit(); return True
            if k == Qt.Key.Key_Escape:
                self.hide(); return True
        return super().eventFilter(obj, e)

    def mouseMoveEvent(self, e):
        i = self._row_at(e.position())
        if i >= 0 and i != self._sel:
            self._sel = i; self.update()

    def mouseReleaseEvent(self, e):
        if not self._card().contains(e.position()):
            self.hide(); return
        i = self._row_at(e.position())
        if i >= 0:
            self._sel = i; self._commit()

    def _row_at(self, pos) -> int:
        c = self._card()
        y0 = c.top() + 58
        if c.left() < pos.x() < c.right() and y0 <= pos.y() < y0 + len(self._shown)*40:
            return int((pos.y() - y0)//40)
        return -1

    def paintEvent(self, _):
        C = _C()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        f = self._fade
        p.fillRect(self.rect(), QColor(0, 3, 6, int(170*f)))
        c = self._card().translated(0, (1 - f)*-14)
        for k in range(4):                                   # glow halo
            p.setPen(QPen(_q(C.PRI, int((34 - k*8)*f)), 2 + k*3)); p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(c.adjusted(-k, -k, k, k), 14 + k, 14 + k)
        g = QLinearGradient(0, c.top(), 0, c.bottom()); g.setColorAt(0, _q(C.PANEL2, 250)); g.setColorAt(1, _q(C.DARK, 250))
        p.setPen(QPen(_q(C.PRI_DIM, int(255*f)), 1)); p.setBrush(g); p.drawRoundedRect(c, 14, 14)
        p.setPen(_q(C.PRI)); p.setFont(F(13))
        p.drawText(QRectF(c.left() + 14, c.top() + 12, 26, 34), Qt.AlignmentFlag.AlignCenter, "⌕")
        p.setPen(QPen(_q(C.BORDER), 1)); p.drawLine(QPointF(c.left() + 12, c.top() + 52), QPointF(c.right() - 12, c.top() + 52))
        y = c.top() + 58
        for i, (key, glyph, title, hint) in enumerate(self._shown):
            r = QRectF(c.left() + 8, y, c.width() - 16, 36)
            if i == self._sel:
                gg = QLinearGradient(r.left(), 0, r.right(), 0); gg.setColorAt(0, _q(C.PRI, 60)); gg.setColorAt(1, _q(C.PRI, 8))
                p.setPen(Qt.PenStyle.NoPen); p.setBrush(gg); p.drawRoundedRect(r, 8, 8)
                p.setBrush(_q(C.PRI)); p.drawRoundedRect(QRectF(r.left(), r.top() + 8, 3, r.height() - 16), 1.5, 1.5)
            p.setPen(_q(C.ACC if key == "__ask" else C.PRI)); p.setFont(F(11))
            draw_glyph(p, QRectF(r.left() + 10, r.top(), 26, r.height()), glyph, _q(C.ACC if key == "__ask" else C.PRI), size=17)
            p.setPen(_q(C.WHITE if i == self._sel else C.TEXT)); p.setFont(F(10))
            p.drawText(r.adjusted(46, 0, -150, 0), Qt.AlignmentFlag.AlignVCenter, title)
            p.setPen(_q(C.TEXT_DIM)); p.setFont(F(7.5, mono=True))
            p.drawText(r.adjusted(0, 0, -12, 0), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, hint)
            y += 40
        p.setPen(_q(C.TEXT_DIM)); p.setFont(F(7, mono=True))
        p.drawText(QRectF(c.left(), c.bottom() - 26, c.width(), 20), Qt.AlignmentFlag.AlignCenter,
                   "↑↓ navigate   ⏎ open   esc close")
        p.end()
