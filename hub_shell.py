"""The hub's frame: the top bar with its tabs, and the conversation beside the panels.

Nothing in here moves unless something happened: no marching dashes, glints or
pulsing lights. (They cost 25% of a core between them with the hub idle.)
"""
from __future__ import annotations

import time
from pathlib import Path

from PyQt6.QtCore import QPointF, QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QBrush, QColor, QPainter, QPainterPath, QPen, QTextBlockFormat, QTextCharFormat, QTextCursor
from PyQt6.QtWidgets import QHBoxLayout, QLabel, QLineEdit, QMenu, QTextEdit, QVBoxLayout, QWidget

import hub_icons
import hub_theme as T
from hub_cards import icon_button, label, set_icon
from hub_fonts import F, fit

TOP_H = 46
STATES = {                                       # state -> (words, colour)
    "INITIALISING": ("Starting", "TEXT_DIM"), "LISTENING": ("Listening", "PRI"), "THINKING": ("Thinking", "ACC2"),
    "PROCESSING": ("Working", "ACC2"), "SPEAKING": ("Speaking", "PRI"), "MUTED": ("Muted", "RED"),
    "SLEEPING": ("Asleep", "TEXT_DIM"),
}


def state_words(state: str) -> tuple[str, str]:
    return STATES.get(str(state).upper(), (str(state).title(), "TEXT_MED"))


# ── tabs ────────────────────────────────────────────────────────────────────
class TabStrip(QWidget):
    picked = pyqtSignal(str)
    closed = pyqtSignal(str)
    popped = pyqtSignal(str)
    closed_others = pyqtSignal(str)
    MAX_W, MIN_W = 178, 42

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMouseTracking(True)
        self.setFixedHeight(TOP_H)
        fit(self, 8.5, 500)
        self._tabs: list[dict] = []
        self._hover = ("", "")                   # (key, "tab" | "x")
        self._press: tuple[str, QPointF] | None = None

    def set_tabs(self, tabs: list[dict]) -> None:
        self._tabs = list(tabs)
        self.update()

    def _rects(self) -> list[tuple[dict, QRectF, QRectF]]:
        """(tab, its rect, its close button's rect), left to right; tabs narrow before any is lost."""
        n = len(self._tabs)
        if not n:
            return []
        fm = self.fontMetrics()
        want = [min(self.MAX_W, 34 + fm.horizontalAdvance(t["label"]) * 1.18 + (12 if t["pinned"] else 30)) for t in self._tabs]
        room = self.width() - 4 * (n + 1)
        if sum(want) > room:
            each = max(self.MIN_W, room / n)
            want = [min(w, each) for w in want]
        out, x = [], 4.0
        for t, w in zip(self._tabs, want):
            r = QRectF(x, 8, w, self.height() - 8)
            out.append((t, r, QRectF(r.right() - 24, r.center().y() - 9, 18, 18) if not t["pinned"] and w > 72 else QRectF()))
            x += w + 4
        return out

    def _hit(self, pos) -> tuple[str, str]:
        for t, r, x in self._rects():
            if x.contains(pos):
                return t["key"], "x"
            if r.contains(pos):
                return t["key"], "tab"
        return "", ""

    def mouseMoveEvent(self, e):
        if self._press and e.position().y() > self.height() + 60:       # dragged off the bar: its own window
            key, self._press = self._press[0], None
            self.popped.emit(key)
            return
        h = self._hit(e.position())
        if h != self._hover:
            self._hover = h
            t = next((t for t in self._tabs if t["key"] == h[0]), None)
            self.setToolTip("" if t is None else "Close" if h[1] == "x" else
                            t["label"] + (" — asleep, opens fresh" if t["asleep"] else "") + ("" if t["pinned"] else "\nDrag down for its own window"))
            self.update()

    def leaveEvent(self, _):
        self._hover = ("", ""); self.update()

    def mousePressEvent(self, e):
        key, what = self._hit(e.position())
        if e.button() == Qt.MouseButton.LeftButton and what == "tab":
            self._press = (key, e.position())
            self.picked.emit(key)

    def mouseReleaseEvent(self, e):
        self._press = None
        key, what = self._hit(e.position())
        if key and (what == "x" and e.button() == Qt.MouseButton.LeftButton or e.button() == Qt.MouseButton.MiddleButton):
            self.closed.emit(key)

    def contextMenuEvent(self, e):
        key, _ = self._hit(QPointF(e.pos()))
        t = next((t for t in self._tabs if t["key"] == key), None)
        if t is None:
            return
        m = QMenu(self)
        if not t["pinned"]:
            m.addAction("Open in its own window", lambda: self.popped.emit(key))
            m.addAction("Close", lambda: self.closed.emit(key))
        m.addAction("Close the others", lambda: self.closed_others.emit(key))
        m.exec(e.globalPos())

    def paintEvent(self, _):
        c = T.C
        p = QPainter(self); p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setFont(self.font())
        H, rad = self.height(), T.radius("s") + 2
        for t, r, x in self._rects():
            front, hov = t["front"], t["key"] == self._hover[0]
            if front:                                                    # the tab and the panel under it are one surface
                path = QPainterPath()
                path.moveTo(r.left(), H); path.lineTo(r.left(), r.top() + rad); path.quadTo(r.left(), r.top(), r.left() + rad, r.top())
                path.lineTo(r.right() - rad, r.top()); path.quadTo(r.right(), r.top(), r.right(), r.top() + rad); path.lineTo(r.right(), H)
                p.setPen(Qt.PenStyle.NoPen); p.setBrush(QColor(c.BG)); p.drawPath(path)
                p.setPen(QPen(QColor(c.BORDER), 1)); p.setBrush(Qt.BrushStyle.NoBrush); p.drawPath(path)
            elif hov:
                p.setPen(Qt.PenStyle.NoPen); p.setBrush(QColor(c.PANEL2)); p.drawRoundedRect(r.adjusted(0, 2, 0, -6), rad, rad)
            ink = QColor(c.TEXT if front else c.TEXT_MED if not t["asleep"] else c.TEXT_DIM)
            mid = r.center().y() - (0 if front else 2)
            hub_icons.draw_glyph(p, QRectF(r.left() + 11, mid - 8, 16, 16), t["icon"], QColor(c.PRI) if front else ink, size=15)
            if r.width() > 60:
                p.setPen(ink)
                tr = QRectF(r.left() + 34, mid - 12, (x.left() if x.isValid() else r.right()) - r.left() - 38, 24)
                p.drawText(tr, Qt.AlignmentFlag.AlignVCenter, p.fontMetrics().elidedText(t["label"], Qt.TextElideMode.ElideRight, int(tr.width())))
            if x.isValid() and (front or hov):
                hot = self._hover == (t["key"], "x")
                if hot:
                    p.setPen(Qt.PenStyle.NoPen); p.setBrush(QColor(c.BORDER_B)); p.drawRoundedRect(x.translated(0, mid - x.center().y()), 4, 4)
                hub_icons.paint(p, "x", x.translated(0, mid - x.center().y()).adjusted(3, 3, -3, -3), QColor(c.TEXT if hot else c.TEXT_DIM))
        p.end()


class TopBar(QWidget):
    """Name, tabs, what JARVIS is doing, the time."""
    side_toggled = pyqtSignal()
    pop_requested = pyqtSignal()

    def __init__(self, name: str, parent=None):
        super().__init__(parent)
        self.setFixedHeight(TOP_H)
        self._name, self._state, self._note = name, "INITIALISING", ""
        h = QHBoxLayout(self); h.setContentsMargins(0, 0, 10, 0); h.setSpacing(0)
        self.brand = _Brand(name)
        h.addWidget(self.brand)
        self.tabs = TabStrip()
        h.addWidget(self.tabs, 1)
        self.pop = icon_button("picture-in-picture-2", "Open this panel in its own window")
        self.pop.clicked.connect(self.pop_requested.emit)
        h.addWidget(self.pop); h.addSpacing(6)
        self.pill = _StatePill()
        h.addWidget(self.pill); h.addSpacing(14)
        self.clock = label("", 9.5, "TEXT", weight=500)
        self.clock.setToolTip("")
        h.addWidget(self.clock); h.addSpacing(8)
        self.side = icon_button("panel-right", "Show or hide the conversation  (Ctrl+])")
        self.side.clicked.connect(self.side_toggled.emit)
        h.addWidget(self.side)
        self.tick()

    def set_name(self, name: str) -> None:
        self.brand.name = name; self.brand.update()

    def set_state(self, state: str) -> None:
        self.pill.set_state(state)

    def tick(self) -> None:
        now = time.strftime("%H:%M")
        if now != self.clock.text():
            self.clock.setText(now)
            self.clock.setToolTip(time.strftime("%A %d %B %Y"))

    def paintEvent(self, _):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(T.C.DARK))
        p.setPen(QPen(QColor(T.C.BORDER), 1)); p.drawLine(0, self.height() - 1, self.width(), self.height() - 1)
        p.end()


class _Brand(QWidget):
    def __init__(self, name: str):
        super().__init__()
        self.name = name
        self.setFixedWidth(196)

    def paintEvent(self, _):
        c = T.C
        p = QPainter(self); p.setRenderHint(QPainter.RenderHint.Antialiasing)
        ring = QRectF(20, self.height() / 2 - 8, 16, 16)
        p.setBrush(Qt.BrushStyle.NoBrush); p.setPen(QPen(QColor(c.PRI), 1.8)); p.drawEllipse(ring)
        p.setPen(Qt.PenStyle.NoPen); p.setBrush(QColor(c.PRI)); p.drawEllipse(ring.adjusted(5, 5, -5, -5))
        f = F(10, 600); p.setFont(f); p.setPen(QColor(c.TEXT))
        p.drawText(QRectF(46, 0, self.width() - 50, self.height()), Qt.AlignmentFlag.AlignVCenter,
                   p.fontMetrics().elidedText(self.name, Qt.TextElideMode.ElideRight, self.width() - 52))
        p.end()


class _StatePill(QWidget):
    """The state in a word, with its colour as a dot: never the colour alone."""

    def __init__(self):
        super().__init__()
        self.state = "INITIALISING"
        self.setFixedHeight(26)
        self._fit()

    def _fit(self) -> None:
        fit(self, 8.5, 500)
        self.setFixedWidth(max(84, self.fontMetrics().horizontalAdvance(state_words(self.state)[0]) + 34))

    def set_state(self, state: str) -> None:
        self.state = str(state or "").upper()
        self._fit(); self.update()
        self.setAccessibleName(f"JARVIS is {state_words(self.state)[0].lower()}")

    def paintEvent(self, _):
        words, role = state_words(self.state)
        p = QPainter(self); p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(.5, .5, -.5, -.5)
        p.setPen(QPen(QColor(T.C.BORDER), 1)); p.setBrush(QColor(T.C.PANEL)); p.drawRoundedRect(r, r.height() / 2, r.height() / 2)
        p.setPen(Qt.PenStyle.NoPen); p.setBrush(QColor(getattr(T.C, role))); p.drawEllipse(QRectF(11, r.center().y() - 3.5, 7, 7))
        p.setFont(self.font()); p.setPen(QColor(T.C.TEXT_MED))
        p.drawText(r.adjusted(25, 0, 0, 0), Qt.AlignmentFlag.AlignVCenter, words)
        p.end()


# ── the conversation ────────────────────────────────────────────────────────
class Conversation(QTextEdit):
    """What was said, with the assistant's own notes kept small and quiet."""
    _sig = pyqtSignal(str)
    # A session runs for days and every line stayed in the document, so the
    # widget's memory grew without bound. The oldest blocks are dropped: 600 is
    # far more than anyone scrolls back through, and the file on disk keeps the rest.
    MAX_BLOCKS = 600

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setReadOnly(True)
        self.setFrameShape(QTextEdit.Shape.NoFrame)
        self.document().setMaximumBlockCount(self.MAX_BLOCKS)
        self.document().setDocumentMargin(0)
        self.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        T.css(self, lambda: f"QTextEdit {{ background: transparent; border: none; padding: 4px 16px 10px 18px; selection-background-color: {T.C.PRI_DIM}; }}")
        fit(self, 9)
        self._queue: list[str] = []
        self._typing, self._text, self._pos, self._tag, self._last = False, "", 0, "sys", ""
        self._ai_name_lc = "jarvis"                 # follows the assistant's name
        self._lines: list[str] = []                  # kept to draw again when the theme changes
        self._tmr = QTimer(self); self._tmr.timeout.connect(self._step)
        self._sig.connect(self._enqueue)
        T.bus.changed.connect(self._redraw)

    def append_log(self, text: str) -> None:
        self._sig.emit(text)

    def lines(self) -> list[str]:
        return list(self._lines)

    def _enqueue(self, text: str) -> None:
        self._lines = (self._lines + [text])[-self.MAX_BLOCKS:]
        self._queue.append(text)
        if not self._typing:
            self._next()

    def _split(self, raw: str) -> tuple[str, str]:
        tl, ai = raw.lower(), f"{self._ai_name_lc}:"
        for tag, prefix in (("you", "you:"), ("ai", ai), ("ai", "jarvis:"), ("file", "file:"), ("sys", "sys:"), ("err", "err:"), ("err", "error:")):
            if tl.startswith(prefix):
                return tag, raw[len(prefix):].strip()
        return ("err" if "err" in tl else "sys"), raw.strip()

    def _block(self, top: float) -> QTextCursor:
        cur = QTextCursor(self.document())           # detached: moving the widget's own cursor while the limit trims the top warns
        cur.movePosition(cur.MoveOperation.End)
        bf = QTextBlockFormat(); bf.setTopMargin(top); bf.setLineHeight(128, 1)
        if self.document().isEmpty():
            cur.setBlockFormat(bf)
        else:
            cur.insertBlock(bf)
        return cur

    def _open_line(self, tag: str) -> None:
        c = T.C
        said = tag in ("you", "ai")
        if said and tag != self._last:
            cur = self._block(14)
            who = QTextCharFormat(); who.setFont(F(8, 600)); who.setForeground(QBrush(QColor(c.PRI if tag == "ai" else c.TEXT_MED)))
            cur.insertText("You" if tag == "you" else self._ai_name_lc.title() if self._ai_name_lc != "jarvis" else "JARVIS", who)
            self._block(2)
        else:
            self._block(6 if said else 7)
        self._last = tag
        fmt = QTextCharFormat()
        fmt.setFont(F(9 if said else 8))
        fmt.setForeground(QBrush(QColor({"you": c.TEXT, "ai": c.TEXT, "err": c.RED, "file": c.GREEN}.get(tag, c.TEXT_DIM))))
        self._body_fmt = fmt

    def _next(self) -> None:
        if not self._queue:
            self._typing = False
            return
        self._typing = True
        self._tag, self._text = self._split(self._queue.pop(0))
        self._pos = 0
        self._open_line(self._tag)
        n = len(self._text)
        # Only JARVIS's words arrive a few letters at a time, and only while somebody is there to
        # see it; a backlog (start-up) goes in whole so it never holds newer lines back.
        live = self._tag == "ai" and self.isVisible() and len(self._queue) <= 3 and T.look["motion"] != "calm"
        self._chunk = max(1, (2 if n < 60 else 4 if n < 240 else 10) if live else n)
        self._step()
        if self._typing and live:
            self._tmr.start(16)

    def _step(self) -> None:
        if self._pos < len(self._text):
            cur = QTextCursor(self.document()); cur.movePosition(cur.MoveOperation.End)
            piece = self._text[self._pos:self._pos + self._chunk]
            cur.insertText(piece, self._body_fmt)
            self._pos += len(piece)
            sb = self.verticalScrollBar(); sb.setValue(sb.maximum())
        if self._pos >= len(self._text):
            self._tmr.stop()
            QTimer.singleShot(0, self._next)

    def _redraw(self) -> None:
        """A new theme: the colours are in the document, so write it again."""
        self._tmr.stop(); self._queue.clear(); self._typing = False; self._last = ""
        self.clear()
        for line in self._lines:
            tag, text = self._split(line)
            self._open_line(tag)
            cur = QTextCursor(self.document()); cur.movePosition(cur.MoveOperation.End)
            cur.insertText(text, self._body_fmt)
        sb = self.verticalScrollBar(); sb.setValue(sb.maximum())


class FileChip(QWidget):
    """The file JARVIS has been handed."""
    cleared = pyqtSignal()

    def __init__(self):
        super().__init__()
        self.path: str | None = None
        h = QHBoxLayout(self); h.setContentsMargins(10, 0, 4, 0); h.setSpacing(8)
        self.setFixedHeight(34)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        T.css(self, lambda: f"FileChip {{ background: {T.C.PANEL2}; border: 1px solid {T.C.BORDER}; border-radius: {T.radius('s')}px; }}")
        self._pic = QLabel(); self._pic.setStyleSheet("background: transparent; border: none;")
        self._name = label("", 8.5, weight=500); self._size = label("", 8, "TEXT_DIM")
        x = icon_button("x", "Remove the file", 24); x.clicked.connect(self.cleared.emit)
        h.addWidget(self._pic); h.addWidget(self._name, 1); h.addWidget(self._size); h.addWidget(x)
        self.hide()

    def show_file(self, path: str | None, icon: str = "paperclip", size: str = "") -> None:
        self.path = path
        if not path:
            self.hide()
            return
        self._pic.setPixmap(hub_icons.pixmap(icon, T.C.PRI, 15))
        self._name.setText(self._name.fontMetrics().elidedText(Path(path).name, Qt.TextElideMode.ElideMiddle, 180))
        self._name.setToolTip(path); self._size.setText(size)
        self.show()


class AssistantPanel(QWidget):
    """Talk, type, or drop a file. The stop button is there only while there is something to stop."""
    sent = pyqtSignal(str)
    mute_toggled = pyqtSignal()
    stop_requested = pyqtSignal()
    file_selected = pyqtSignal(str)
    WIDTH = 344

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedWidth(self.WIDTH)
        self.setAcceptDrops(True)
        self._over = False
        v = QVBoxLayout(self); v.setContentsMargins(0, 0, 0, 0); v.setSpacing(0)
        head = QHBoxLayout(); head.setContentsMargins(18, 12, 12, 6)
        head.addWidget(label("Conversation", 9.5, weight=600)); head.addStretch()
        v.addLayout(head)
        self.log = Conversation()
        v.addWidget(self.log, 1)
        foot = QVBoxLayout(); foot.setContentsMargins(12, 8, 12, 12); foot.setSpacing(8)
        self.chip = FileChip(); self.chip.cleared.connect(self.clear_file)
        foot.addWidget(self.chip)
        box = QWidget(); box.setObjectName("Composer"); box.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        T.css(box, lambda: f"QWidget#Composer {{ background: {T.C.DARK}; border: 1px solid {T.C.BORDER_B}; border-radius: {T.radius('m')}px; }}")
        b = QVBoxLayout(box); b.setContentsMargins(6, 4, 6, 6); b.setSpacing(2)
        self.input = QLineEdit(); self.input.setPlaceholderText("Ask, or give an instruction")
        fit(self.input, 9); self.input.setFixedHeight(34); self.input.setFrame(False)
        T.css(self.input, lambda: f"QLineEdit {{ background: transparent; border: none; color: {T.C.TEXT}; padding: 0 8px; placeholder-text-color: {T.C.TEXT_DIM};"
                                  f" selection-background-color: {T.C.PRI_DIM}; }}")
        self.input.returnPressed.connect(self._send)
        b.addWidget(self.input)
        tools = QHBoxLayout(); tools.setSpacing(2)
        self.attach = icon_button("paperclip", "Attach a file"); self.attach.clicked.connect(self.browse)
        self.mic = icon_button("mic", "Mute the microphone  (F4)"); self.mic.clicked.connect(self.mute_toggled.emit)
        self.mic_note = label("", 8, "TEXT_DIM")
        self.stop = icon_button("circle-stop", "Stop talking  (Esc)", role="RED"); self.stop.clicked.connect(self.stop_requested.emit)
        self.stop.hide()
        self.send = icon_button("arrow-up", "Send  (Return)", role="ON_PRI"); self.send.clicked.connect(self._send)
        T.css(self.send, lambda: f"QPushButton {{ background: {T.C.PRI}; border: none; border-radius: {T.radius('s')}px; }}"
                                 f"QPushButton:hover {{ background: {T.mix(T.C.PRI, T.C.WHITE, .16)}; }}")
        for w in (self.attach, self.mic, self.mic_note):
            tools.addWidget(w)
        tools.addStretch()
        tools.addWidget(self.stop); tools.addSpacing(4); tools.addWidget(self.send)
        b.addLayout(tools)
        foot.addWidget(box)
        v.addLayout(foot)

    # ── state ──────────────────────────────────────────────────────────────
    def set_muted(self, on: bool) -> None:
        set_icon(self.mic, "mic-off" if on else "mic", "RED" if on else "TEXT_MED", 16)
        self.mic.setToolTip("Turn the microphone back on  (F4)" if on else "Mute the microphone  (F4)")
        self.mic_note.setText("Microphone off" if on else "")

    def set_state(self, state: str) -> None:
        self.stop.setVisible(str(state).upper() in ("SPEAKING", "THINKING", "PROCESSING"))

    def _send(self) -> None:
        t = self.input.text().strip()
        if t:
            self.input.clear()
            self.sent.emit(t)

    # ── files ──────────────────────────────────────────────────────────────
    def current_file(self) -> str | None:
        return self.chip.path

    def clear_file(self) -> None:
        self.chip.show_file(None)

    def browse(self) -> None:
        from PyQt6.QtWidgets import QFileDialog
        path, _ = QFileDialog.getOpenFileName(self, "Choose a file for JARVIS", str(Path.home()))
        if path:
            self.take_file(path)

    def take_file(self, path: str) -> None:
        from hub_pages import file_icon, file_size
        p = Path(path)
        if p.is_file():
            self.chip.show_file(str(p), file_icon(p), file_size(p))
            self.file_selected.emit(str(p))

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction(); self._over = True; self.update()

    def dragLeaveEvent(self, _):
        self._over = False; self.update()

    def dropEvent(self, e):
        self._over = False; self.update()
        urls = e.mimeData().urls()
        if urls:
            self.take_file(urls[0].toLocalFile())

    def paintEvent(self, _):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(T.C.PANEL if not self._over else T.C.PRI_GHO))
        p.setPen(QPen(QColor(T.C.BORDER), 1))
        x = 0 if T.look["side"] == "right" else self.width() - 1
        p.drawLine(x, 0, x, self.height())
        p.end()
