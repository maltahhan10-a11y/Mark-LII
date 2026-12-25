"""The hub's navigation: a grouped side rail and a Ctrl/Cmd+K command palette.

The eleven sections used every day are one click away on the rail; the rest
unfold under More. The rail collapses to icons. The palette reaches
the same sections plus the hub's actions by typing, and anything that is
not a command goes to the assistant as a question.

Both are painted by hand: a rail of buttons in stylesheets cost a relayout
per hover, this costs one repaint.
"""
from __future__ import annotations

from PyQt6.QtCore import QEasingCurve, QPointF, QRectF, Qt, QVariantAnimation, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QKeyEvent, QLinearGradient, QPainter, QPen
from PyQt6.QtWidgets import QLineEdit, QWidget

import hub_frame
import theme
from core.shortcuts import hint
from hub_fonts import F


def _C():
    from ui import C
    return C


def _q(hexs: str, a: int = 255) -> QColor:
    c = QColor(hexs)
    c.setAlpha(a)
    return c


# What is used every day is always in sight; the rest is one click further, and still in Search and by voice.
GROUPS = (
    ("", (("overview", "layout-dashboard", "Overview"), ("tasks", "list-checks", "Tasks"), ("planner", "calendar-clock", "Planner"),
          ("gestures", "hand", "Gestures"), ("camera", "layers", "Holo Desk"), ("globe", "globe", "Globe"),
          ("sketch", "pen-tool", "Sketchlab"), ("command", "bot", "Agent Team"), ("skills", "sparkles", "Skills"),
          ("memory", "brain", "Memory"), ("settings", "settings", "Settings"))),
    ("More", (("screen", "monitor", "Screen"), ("files", "file-up", "Files"), ("content", "newspaper", "Results"),
              ("telemetry", "activity", "System"), ("logs", "scroll-text", "Logs"), ("plugins", "puzzle", "Plugins"),
              ("audio", "headphones", "Audio"), ("remote", "smartphone", "Phone"), ("controls", "sliders-horizontal", "Controls"))),
)
FOLDED = {k for k, _g, _l in GROUPS[1][1]}
WIDE, NARROW = 200, 56
ROW, HEAD, TOP = 34, 8, 58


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
        self._more = 0.0                                 # how far More is unfolded, 0..1
        self._open = self._by_itself = False
        self._unfold = QVariantAnimation(self)
        self._unfold.setDuration(180)
        self._unfold.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._unfold.valueChanged.connect(self._set_more)
        self._from: tuple[float, float] | None = None     # (y, height) the marker is sliding from
        self._slide = QVariantAnimation(self)
        self._slide.setDuration(240)
        self._slide.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._slide.setEndValue(1.0)
        self._slide.valueChanged.connect(lambda _v: self.update())

    # ── API ──────────────────────────────────────────────────────────────
    def set_active(self, key: str) -> None:
        if key != self._active:
            self._from = next(((r.y(), r.height()) for _k, k, _g, _l, r in self._rows() if k == self._active), None)
            self._active = key
            if self._from and self.isVisible():
                self._slide.stop()
                self._slide.setStartValue(0.0)
                self._slide.start()
            if key in FOLDED and not self._open:
                self.unfold(True)                        # the page that is open is always in the list
                self._by_itself = True
            elif key not in FOLDED and self._by_itself:  # and it folds again when that page is left
                self.unfold(False)
            self.update()

    def set_badge(self, key: str, text: str) -> None:
        if self._badges.get(key, "") != text:
            if text:
                self._badges[key] = text
            else:
                self._badges.pop(key, None)
            self.update()

    def set_vitals(self, cpu: float, mem: float) -> None:
        self._cpu = [max(0.0, min(100.0, cpu))]
        self._mem = max(0.0, min(100.0, mem))
        self.update()

    def toggle(self) -> None:
        self._wide = not self._wide
        self._anim.stop()
        self._anim.setStartValue(self._w)
        self._anim.setEndValue(float(WIDE if self._wide else NARROW))
        self._anim.start()

    def unfold(self, on: bool | None = None) -> None:
        self._open = (not self._open) if on is None else on
        self._by_itself = False
        self._unfold.stop()
        if not self.isVisible():
            self._set_more(1.0 if self._open else 0.0)
            return
        self._unfold.setStartValue(self._more)
        self._unfold.setEndValue(1.0 if self._open else 0.0)
        self._unfold.start()

    def _set_more(self, v) -> None:
        self._more = float(v)
        self.update()

    def _set_w(self, v) -> None:
        self._w = float(v)
        self.setFixedWidth(int(self._w))
        self.update()

    # ── layout ───────────────────────────────────────────────────────────
    def _rows(self):
        """(kind, key, glyph, label, rect) for every item in sight, and "more" for the row that unfolds the others.

        Rows shrink when the hub is short, and the vitals box goes, so every page stays within reach.
        """
        first, rest = GROUPS[0][1], GROUPS[1][1]
        room = self.height() - TOP - (66 if self._vitals_fit() else 8) - HEAD
        row = max(17.0, min(float(ROW), room / (len(first) + 1 + len(rest) * self._more)))
        y, out = float(TOP), []
        for key, glyph, label in first:
            out.append(("item", key, glyph, label, QRectF(8, y, self.width() - 16, row - 2)))
            y += row
        y += HEAD
        out.append(("more", "__more", "chevron-right", GROUPS[1][0], QRectF(8, y, self.width() - 16, row - 2)))
        y += row
        if self._more > 0:
            for key, glyph, label in rest:
                out.append(("item", key, glyph, label, QRectF(8, y, self.width() - 16, row - 2)))
                y += row * self._more
        return out

    def _vitals_fit(self) -> bool:
        return self.height() >= 540

    def _hit(self, pos) -> str:
        if QRectF(8, 12, self.width() - 16, 34).contains(pos):
            return "__palette" if self._w > 120 and pos.x() > 47 else "__toggle"
        for kind, key, _g, _l, r in self._rows():
            if r.contains(pos) and (key not in FOLDED or self._more > .9):
                return key
        return ""

    def mouseMoveEvent(self, e):
        h = self._hit(e.position())
        if h != self._hover:
            self._hover = h
            self.setCursor(Qt.CursorShape.PointingHandCursor if h else Qt.CursorShape.ArrowCursor)
            label = next((l for _k, k, _g, l, _r in self._rows() if k == h), "")
            self.setToolTip({"__toggle": f"Collapse / expand  ({hint('⌘\\')})", "__palette": f"Command palette  ({hint('⌘K')})"}.get(h, label if self._w < 120 else ""))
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
        elif h == "__more":
            self.unfold()
        elif h:
            self.section_requested.emit(h)

    # ── paint ────────────────────────────────────────────────────────────
    def paintEvent(self, _):
        C = _C()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        W, H = self.width(), self.height()
        wide = self._w > 120
        p.fillRect(self.rect(), _q(C.DARK))
        p.setPen(QPen(_q(C.BORDER), 1)); p.drawLine(W - 1, 0, W - 1, H)

        # top: fold button and search
        tog = QRectF(12, 13, 32, 32)
        if self._hover == "__toggle":
            p.setPen(Qt.PenStyle.NoPen); p.setBrush(_q(C.HOVER)); p.drawRoundedRect(tog, 2, 2)
        theme.paint_icon(p, tog.adjusted(8, 8, -8, -8), "panel-left-close" if wide else "panel-left-open",
                         C.TEXT if self._hover == "__toggle" else C.TEXT_MED)
        if wide:
            pill = QRectF(50, 13, W - 62, 32)
            hot = self._hover == "__palette"
            hub_frame.plate(p, pill, float(hot))
            theme.paint_icon(p, QRectF(pill.left() + 10, pill.top() + 9, 14, 14), "search", C.TEXT_DIM)
            p.setFont(F(9)); p.setPen(_q(C.TEXT_DIM))
            p.drawText(pill.adjusted(31, 0, 0, 0), Qt.AlignmentFlag.AlignVCenter, "Search")
            p.setFont(F(8))
            p.drawText(pill.adjusted(0, 0, -9, 0), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, hint("⌘K"))

        self._paint_mark(p, C, W)
        for kind, key, glyph, label, r in self._rows():
            if r.bottom() > H - ((58 if wide else 40) if self._vitals_fit() else 2):
                break
            if kind == "more":
                p.setPen(QPen(_q(C.BORDER), 1)); p.drawLine(QPointF(16, r.top() - 5), QPointF(W - 17, r.top() - 5))
            on, hov = key == self._active, key == self._hover
            if hov and not on:
                p.setPen(Qt.PenStyle.NoPen); p.setBrush(_q(C.HOVER)); p.drawRect(r)
            gx = r.left() + (12 if wide else (r.width() - 17) / 2)
            p.setOpacity(self._more if key in FOLDED else 1.0)
            tint = C.PRI if on else (C.TEXT if hov else C.TEXT_MED)
            if kind == "more":                               # the arrow turns down as the list unfolds
                p.save(); p.translate(gx + 8.5, r.center().y()); p.rotate(90 * self._more)
                theme.paint_icon(p, QRectF(-7, -7, 14, 14), glyph, tint)
                p.restore()
            else:
                theme.paint_icon(p, QRectF(gx, r.center().y() - 8.5, 17, 17), glyph, tint)
            if wide:
                p.setPen(_q(C.WHITE if on or hov else C.TEXT_MED))
                p.setFont(F(10, QFont.Weight.Medium if on else QFont.Weight.Normal, display=True))
                p.drawText(r.adjusted(40, 0, -8, 0), Qt.AlignmentFlag.AlignVCenter, label)
            badge = self._badges.get(key) or (kind == "more" and not self._open and "".join(self._badges.get(k, "") for k in FOLDED)[:2]) or ""
            if badge:
                p.setFont(F(8, QFont.Weight.Medium))
                bw = max(18, p.fontMetrics().horizontalAdvance(badge) + 10)
                br = QRectF(r.right() - bw - 7, r.center().y() - 9, bw, 18) if wide else QRectF(r.right() - 12, r.top() + 4, 8, 8)
                p.setPen(Qt.PenStyle.NoPen); p.setBrush(_q(C.FILL)); p.drawRect(br)
                if wide:
                    p.setPen(_q(C.ON_FILL)); p.drawText(br, Qt.AlignmentFlag.AlignCenter, badge)

        p.setOpacity(1.0)
        if self._vitals_fit():
            self._paint_vitals(p, C, W, H, wide)
        p.end()

    def _paint_mark(self, p, C, W) -> None:
        """The open page: a lit edge that slides from the last one, and light falling off it."""
        r = next((r for _k, k, _g, _l, r in self._rows() if k == self._active), None)
        if r is None or (self._active in FOLDED and self._more < .5):
            return
        y, h = r.y(), r.height()
        if self._from and self._slide.state() == QVariantAnimation.State.Running:
            k = float(self._slide.currentValue())
            y, h = self._from[0] + (y - self._from[0]) * k, self._from[1] + (h - self._from[1]) * k
        g = QLinearGradient(0, 0, W, 0)
        g.setColorAt(0, _q(C.PRI, 46)); g.setColorAt(1, _q(C.PRI, 0))
        p.fillRect(QRectF(0, y, W - 1, h), g)
        p.fillRect(QRectF(0, y, 2, h), _q(C.PRI))
        p.setPen(QPen(_q(C.PRI, 90), 1))
        p.drawLine(QPointF(0, y + .5), QPointF(W * .4, y + .5))

    def _paint_vitals(self, p, C, W, H, wide):
        """Processor and memory, as two thin bars. They turn amber when it matters."""
        cpu = self._cpu[-1] if self._cpu else 0.0
        rows = (("CPU", cpu), ("Memory", self._mem))
        if not wide:
            for i, (_name, v) in enumerate(rows):
                bar = QRectF(16, H - 22 + i * 8, W - 32, 3)
                self._bar(p, C, bar, v)
            return
        p.setPen(QPen(_q(C.BORDER), 1)); p.drawLine(QPointF(12, H - 54), QPointF(W - 13, H - 54))
        p.setFont(F(8))
        for i, (name, v) in enumerate(rows):
            x, w = 20 + i * (W - 28) / 2, (W - 28) / 2 - 14
            p.setPen(_q(C.TEXT_DIM))
            p.drawText(QRectF(x, H - 46, w, 16), Qt.AlignmentFlag.AlignVCenter, name)
            p.setPen(_q(C.TEXT_MED))
            p.drawText(QRectF(x, H - 46, w, 16), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, f"{v:.0f}%")
            self._bar(p, C, QRectF(x, H - 24, w, 3), v)

    @staticmethod
    def _bar(p, C, r, v):
        hub_frame.meter(p, r, v / 100, C.RED if v > 92 else C.ACC if v > 80 else C.PRI)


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
        self._edit.setPlaceholderText("Go to a page, run an action, or ask a question")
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
        self._edit.setStyleSheet(f"QLineEdit {{ background: transparent; color: {C.WHITE}; border: none; selection-background-color: {C.FILL}; selection-color: {C.ON_FILL}; }}")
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
        h = 60 + rows*40 + 34
        return QRectF((self.width() - W)/2, max(40, self.height()*0.16), W, h)

    def _place(self) -> None:
        c = self._card()
        self._edit.setGeometry(int(c.left() + 44), int(c.top() + 11), int(c.width() - 62), 34)

    def _filter(self, text: str) -> None:
        text = text.strip()
        scored = [(_score(text, f"{e[2]} {e[3]}"), e) for e in self._entries]
        hits = [e for s, e in sorted(scored, key=lambda x: -x[0]) if s > 0][: self.MAX]
        if text:
            hits = hits[: self.MAX - 1] + [("__ask", "message-circle", f"Ask {self._name()}: “{text}”", "send to the assistant")]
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
        y0 = c.top() + 60
        if c.left() < pos.x() < c.right() and y0 <= pos.y() < y0 + len(self._shown)*40:
            return int((pos.y() - y0)//40)
        return -1

    def paintEvent(self, _):
        C = _C()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        f = self._fade
        p.fillRect(self.rect(), _q(C.SHADOW, int(110 * f)))
        c = self._card().translated(0, (1 - f) * -10)
        p.setOpacity(f)
        for k in range(6):                                   # a soft shadow
            p.setPen(Qt.PenStyle.NoPen); p.setBrush(_q(C.SHADOW, 9))
            p.drawRoundedRect(c.adjusted(-k * 2, -k * 2 + 6, k * 2, k * 2 + 6), 2 + k * 2, 2 + k * 2)
        hub_frame.plate(p, c, 1.0, fill=C.PANEL)
        theme.paint_icon(p, QRectF(c.left() + 18, c.top() + 20, 17, 17), "search", C.TEXT_DIM)
        p.setPen(QPen(_q(C.BORDER), 1)); p.drawLine(QPointF(c.left(), c.top() + 54), QPointF(c.right(), c.top() + 54))
        y = c.top() + 60
        for i, (key, glyph, title, tip) in enumerate(self._shown):
            r = QRectF(c.left() + 8, y, c.width() - 16, 38)
            on = i == self._sel
            if on:
                p.setPen(Qt.PenStyle.NoPen); p.setBrush(_q(C.PRI_GHO)); p.drawRect(r)
            theme.paint_icon(p, QRectF(r.left() + 11, r.center().y() - 8, 16, 16), glyph, C.PRI if on else C.TEXT_MED)
            p.setPen(_q(C.WHITE if on else C.TEXT)); p.setFont(F(9.5, QFont.Weight.Medium if on else None))
            room = r.adjusted(40, 0, -12, 0)
            used = min(p.fontMetrics().horizontalAdvance(title), int(room.width()))
            p.drawText(room, Qt.AlignmentFlag.AlignVCenter, p.fontMetrics().elidedText(title, Qt.TextElideMode.ElideRight, int(room.width())))
            p.setPen(_q(C.TEXT_DIM)); p.setFont(F(8.5))
            left = int(room.width()) - used - 20
            if left > 40:
                p.drawText(room, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight,
                           p.fontMetrics().elidedText(tip, Qt.TextElideMode.ElideRight, left))
            y += 40
        p.setPen(_q(C.TEXT_DIM)); p.setFont(F(8))
        p.drawText(QRectF(c.left(), c.bottom() - 27, c.width(), 22), Qt.AlignmentFlag.AlignCenter,
                   "Arrow keys to move    Enter to open    Esc to close")
        p.end()
