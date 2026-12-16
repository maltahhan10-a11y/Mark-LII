"""The hub's navigation: a grouped side rail and a ⌘K command palette.

Every hub section is one click away on the rail, grouped so fifteen entries
read as four short lists. The rail collapses to icons. The palette reaches
the same sections plus the hub's actions by typing, and anything that is
not a command goes to the assistant as a question.

A dot marks a section that is open (and so using memory); the rail is where
to see that at a glance. Both are painted by hand: a rail of buttons in
stylesheets cost a relayout per hover, this costs one repaint.
"""
from __future__ import annotations

from PyQt6.QtCore import QEasingCurve, QPointF, QRectF, Qt, QVariantAnimation, pyqtSignal
from PyQt6.QtGui import QColor, QKeyEvent, QPainter, QPen
from PyQt6.QtWidgets import QLineEdit, QWidget

import hub_theme as T
from hub_fonts import F
from hub_icons import draw_glyph


def _C():
    return T.C


def _q(hexs: str, a: int = 255) -> QColor:
    c = QColor(hexs)
    c.setAlpha(a)
    return c


GROUPS = (
    ("Workspace", (("overview", "icon:layout-dashboard", "Overview"), ("globe", "icon:globe", "Globe"),
                   ("sketch", "icon:pen-tool", "Sketch Lab"), ("camera", "icon:hand", "Holo Desk"),
                   ("command", "icon:bot", "Agent Team"), ("planner", "icon:timer", "Planner"))),
    ("Activity", (("tasks", "icon:list-checks", "Tasks"), ("screen", "icon:monitor", "Screen"),
                  ("content", "icon:file-text", "Results"), ("files", "icon:folder", "Files"),
                  ("telemetry", "icon:activity", "System"), ("logs", "icon:scroll-text", "Logs"))),
    ("JARVIS", (("skills", "icon:sparkles", "Skills"), ("memory", "icon:brain", "Memory"),
                ("plugins", "icon:puzzle", "Plugins"), ("audio", "icon:audio-lines", "Audio"),
                ("remote", "icon:smartphone", "Phone"), ("controls", "icon:sliders-horizontal", "Controls"),
                ("settings", "icon:settings", "Settings"))),
)
LABELS = {k: l for _g, items in GROUPS for k, _i, l in items}
ICONS = {k: i for _g, items in GROUPS for k, i, _l in items}
WIDE, NARROW = 196, 56
ROW, HEAD, TOP = 30, 28, 52


class NavRail(QWidget):
    section_requested = pyqtSignal(str)
    palette_requested = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMouseTracking(True)
        self._active = "overview"
        self._open: frozenset = frozenset()      # sections with a tab or a window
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

    def set_open(self, keys) -> None:
        keys = frozenset(keys)
        if keys != self._open:
            self._open = keys
            self.update()

    def set_wide(self, on: bool) -> None:
        if on != self._wide:
            self.toggle()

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
        self.update(0, self.height() - 56, self.width(), 56)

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
        head = HEAD if room >= len(GROUPS) * HEAD + n_items * ROW else 20
        row = max(22.0, min(float(T.pad(ROW + 2)), (room - len(GROUPS) * head) / max(1, n_items)))
        y, out = TOP, []
        for grp, items in GROUPS:
            out.append(("head", grp, "", grp, QRectF(0, y, self.width(), head)))
            y += head
            for key, glyph, label in items:
                out.append(("item", key, glyph, label, QRectF(8, y, self.width() - 16, row - 2)))
                y += row
        return out

    def _hit(self, pos) -> str:
        if QRectF(8, 10, self.width() - 16, 32).contains(pos):
            return "__toggle" if self._w <= 120 or pos.x() > self.width() - 40 else "__palette"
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
        wide, rad = self._w > 120, T.radius("s")
        p.fillRect(self.rect(), _q(C.DARK))
        p.setPen(QPen(_q(C.BORDER), 1)); p.drawLine(W - 1, 0, W - 1, H)

        tog = QRectF(W - 38, 12, 26, 28) if wide else QRectF((W - 28) / 2, 12, 28, 28)
        if self._hover == "__toggle":
            p.setPen(Qt.PenStyle.NoPen); p.setBrush(_q(C.PANEL2)); p.drawRoundedRect(tog, rad, rad)
        draw_glyph(p, tog, "icon:chevron-left" if wide else "icon:chevron-right", _q(C.TEXT if self._hover == "__toggle" else C.TEXT_DIM), size=15)
        if wide:
            pill = QRectF(10, 12, W - 54, 28)
            hot = self._hover == "__palette"
            p.setPen(QPen(_q(C.BORDER_B if hot else C.BORDER), 1)); p.setBrush(_q(C.PANEL))
            p.drawRoundedRect(pill, rad, rad)
            draw_glyph(p, QRectF(pill.left() + 8, pill.top(), 16, pill.height()), "icon:search", _q(C.TEXT_DIM), size=13)
            p.setFont(F(8.5)); p.setPen(_q(C.TEXT_DIM))
            p.drawText(pill.adjusted(30, 0, 0, 0), Qt.AlignmentFlag.AlignVCenter, "Search")
            p.drawText(pill.adjusted(0, 0, -9, 0), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, "⌘K")

        for kind, key, glyph, label, r in self._rows():
            if r.bottom() > H - (48 if wide else 36):
                break
            if kind == "head":
                if wide:
                    p.setFont(F(7.5, 500)); p.setPen(_q(C.TEXT_DIM))
                    p.drawText(r.adjusted(18, 6, 0, 0), Qt.AlignmentFlag.AlignVCenter, label)
                else:
                    p.setPen(QPen(_q(C.BORDER), 1)); p.drawLine(QPointF(16, r.center().y() + 2), QPointF(W - 16, r.center().y() + 2))
                continue
            on, hov = key == self._active, key == self._hover
            if on or hov:
                p.setPen(Qt.PenStyle.NoPen); p.setBrush(_q(C.PANEL2 if on else C.PANEL)); p.drawRoundedRect(r, rad, rad)
            ink = _q(C.TEXT if on or hov else C.TEXT_MED)
            gx = r.left() + (10 if wide else (r.width() - 18) / 2)
            draw_glyph(p, QRectF(gx, r.top(), 18, r.height()), glyph, _q(C.PRI) if on else ink, size=16)
            if wide:
                p.setFont(F(9, 500 if on else None)); p.setPen(ink)
                p.drawText(r.adjusted(38, 0, -8, 0), Qt.AlignmentFlag.AlignVCenter, label)
            badge = self._badges.get(key)
            if badge:
                p.setFont(F(7.5, 600))
                bw = max(18, p.fontMetrics().horizontalAdvance(badge) + 10)
                br = QRectF(r.right() - bw - 8, r.center().y() - 8, bw, 16) if wide else QRectF(r.right() - 12, r.top() + 3, 8, 8)
                p.setPen(Qt.PenStyle.NoPen); p.setBrush(_q(C.PRI)); p.drawRoundedRect(br, br.height() / 2, br.height() / 2)
                if wide:
                    p.setPen(_q(C.ON_PRI)); p.drawText(br, Qt.AlignmentFlag.AlignCenter, badge)
            elif key in self._open and not on and key != "overview":      # open in another tab or window
                p.setPen(Qt.PenStyle.NoPen); p.setBrush(_q(C.TEXT_DIM))
                p.drawEllipse(QRectF(r.right() - 14, r.center().y() - 2.5, 5, 5) if wide else QRectF(r.right() - 8, r.top() + 4, 5, 5))

        self._paint_vitals(p, C, W, H, wide)
        p.end()

    def _paint_vitals(self, p, C, W, H, wide):
        """Two numbers and two bars. The System panel has the rest."""
        cpu = self._cpu[-1] if self._cpu else 0.0
        hot = lambda v: C.RED if v > 90 else C.ACC2 if v > 75 else C.TEXT_MED       # noqa: E731
        p.setPen(QPen(_q(C.BORDER), 1)); p.drawLine(QPointF(0, H - 46), QPointF(W - 1, H - 46))
        half = (W - 44) / 2
        for i, (name, v) in enumerate((("CPU", cpu), ("Memory", self._mem))):
            if not wide:
                x = W / 2 - 8 + i * 10
                p.setPen(Qt.PenStyle.NoPen); p.setBrush(_q(C.BAR_BG)); p.drawRoundedRect(QRectF(x, H - 34, 5, 24), 2, 2)
                hh = 24 * v / 100; p.setBrush(_q(hot(v))); p.drawRoundedRect(QRectF(x, H - 10 - hh, 5, hh), 2, 2)
                continue
            r = QRectF(18 + i * (half + 10), H - 36, half, 14)
            p.setFont(F(7.5)); p.setPen(_q(C.TEXT_DIM)); p.drawText(r, Qt.AlignmentFlag.AlignVCenter, name)
            p.setPen(_q(C.TEXT_MED)); p.drawText(r, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, f"{v:.0f}%")
            b = QRectF(r.left(), H - 17, half, 3)
            p.setPen(Qt.PenStyle.NoPen); p.setBrush(_q(C.BAR_BG)); p.drawRoundedRect(b, 1.5, 1.5)
            p.setBrush(_q(hot(v))); p.drawRoundedRect(QRectF(b.left(), b.top(), max(3, b.width() * v / 100), 3), 1.5, 1.5)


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
        self._edit.setStyleSheet(f"QLineEdit {{ background: transparent; color: {C.TEXT}; border: none; selection-background-color: {C.PRI_DIM}; placeholder-text-color: {C.TEXT_DIM}; }}")
        self._edit.clear()
        self._filter("")
        self._place()
        self.show(); self.raise_()
        self._edit.setFocus()
        self._anim.stop(); self._anim.setStartValue(0.0); self._anim.setEndValue(1.0); self._anim.start()

    def close_palette(self) -> None:
        self.hide()

    def _card(self) -> QRectF:
        W = min(600, self.width() - 60)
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
            hits = hits[: self.MAX - 1] + [("__ask", "icon:message-circle", f"Ask {self._name()}: “{text}”", "as an instruction")]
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
        f, rad = self._fade, T.radius("l")
        p.fillRect(self.rect(), _q(C.SHADOW, int(150 * f)))
        c = self._card().translated(0, (1 - f) * -10)
        p.setOpacity(f)
        p.setPen(Qt.PenStyle.NoPen)
        for k in (18, 11, 5):                                # a soft shadow under the sheet
            p.setBrush(_q("#000000", 22)); p.drawRoundedRect(c.adjusted(-k, -k + 8, k, k + 8), rad + k, rad + k)
        p.setPen(QPen(_q(C.BORDER_B), 1)); p.setBrush(_q(C.PANEL)); p.drawRoundedRect(c, rad, rad)
        draw_glyph(p, QRectF(c.left() + 14, c.top() + 12, 26, 34), "icon:search", _q(C.TEXT_DIM), size=17)
        p.setPen(QPen(_q(C.BORDER), 1)); p.drawLine(QPointF(c.left(), c.top() + 52), QPointF(c.right(), c.top() + 52))
        y = c.top() + 58
        for i, (key, glyph, title, hint) in enumerate(self._shown):
            r = QRectF(c.left() + 8, y, c.width() - 16, 38)
            if i == self._sel:
                p.setPen(Qt.PenStyle.NoPen); p.setBrush(_q(C.PANEL2)); p.drawRoundedRect(r, T.radius("s"), T.radius("s"))
            draw_glyph(p, QRectF(r.left() + 8, r.top(), 26, r.height()), glyph, _q(C.PRI if i == self._sel else C.TEXT_MED), size=16)
            p.setFont(F(8)); hw = min(230, p.fontMetrics().horizontalAdvance(hint) + 8)
            p.setPen(_q(C.TEXT_DIM))
            p.drawText(QRectF(r.right() - hw - 10, r.top(), hw, r.height()), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight,
                       p.fontMetrics().elidedText(hint, Qt.TextElideMode.ElideRight, int(hw)))
            p.setPen(_q(C.TEXT if i == self._sel else C.TEXT_MED)); p.setFont(F(9.5, 500 if i == self._sel else None))
            tr = r.adjusted(42, 0, -hw - 20, 0)
            p.drawText(tr, Qt.AlignmentFlag.AlignVCenter, p.fontMetrics().elidedText(title, Qt.TextElideMode.ElideRight, int(tr.width())))
            y += 40
        p.setPen(_q(C.TEXT_DIM)); p.setFont(F(7.5))
        p.drawText(QRectF(c.left(), c.bottom() - 26, c.width(), 20), Qt.AlignmentFlag.AlignCenter,
                   "↑↓ to move     ⏎ to open     esc to close")
        p.end()
