"""The hub's plain panels: System, Logs, Files, Results, Controls.

Each is built when its tab opens, reads what it needs while it is on screen and
is deleted when the tab closes.
"""
from __future__ import annotations

import json
import os
import platform
import subprocess
import threading
import time
from collections import deque
from pathlib import Path

import psutil
from PyQt6.QtCore import QPointF, QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath, QPen
from PyQt6.QtWidgets import QHBoxLayout, QListWidget, QListWidgetItem, QPlainTextEdit, QTextBrowser, QVBoxLayout, QWidget

import hub_icons
import hub_theme as T
from hub_cards import FlowLayout, Page, Segments, Switch, button, label, line_edit, row, scroll_qss
from hub_fonts import F, fit

LOGS = Path.home() / "Library" / "Logs"

_ICONS = {"image": "file-image", "video": "file-video", "audio": "file-audio", "pdf": "file-text", "word": "file-text",
          "excel": "file-spreadsheet", "code": "file-code", "archive": "file-archive", "pptx": "presentation", "text": "file-text",
          "data": "database", "unknown": "paperclip"}
_KINDS = {
    "image": "jpg jpeg png gif webp bmp tiff svg ico heic", "video": "mp4 avi mov mkv wmv flv webm m4v",
    "audio": "mp3 wav ogg m4a aac flac wma opus", "pdf": "pdf", "word": "doc docx", "excel": "xls xlsx ods", "pptx": "ppt pptx",
    "code": "py js ts jsx tsx html css java c cpp cs go rs rb php swift kt sh sql lua", "archive": "zip rar tar gz 7z bz2 xz",
    "text": "txt md rst log", "data": "csv tsv json xml"}
_BY_EXT = {e: k for k, v in _KINDS.items() for e in v.split()}


def file_kind(path: Path) -> str:
    return _BY_EXT.get(path.suffix.lower().lstrip("."), "unknown")


def file_icon(path: Path) -> str:
    return _ICONS[file_kind(path)]


def file_size(path: Path) -> str:
    try:
        n = float(path.stat().st_size)
    except OSError:
        return ""
    for unit in ("B", "KB", "MB"):
        if n < 1024:
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} GB"


# ── System ──────────────────────────────────────────────────────────────────
class SystemPage(QWidget):
    """The Mac's vitals, what JARVIS itself is using, and which services are connected."""
    CARDS = (("cpu", "Processor", 100, "%"), ("mem", "Memory", 100, "%"), ("gpu", "Graphics", 100, "%"),
             ("net", "Network", 10, "MB/s"), ("tmp", "Temperature", 100, "°C"), ("own", "JARVIS memory", 4096, "MB"))
    _own = pyqtSignal(float, float)
    _parts_sig = pyqtSignal(object)

    def __init__(self, metrics, links, answer_time, panels, parent=None):
        super().__init__(parent)
        self._m, self._links, self._answer, self._panels = metrics, links, answer_time, panels
        self._hist: dict[str, deque] = {k: deque(maxlen=90) for k, *_ in self.CARDS}
        self._now: dict[str, float] = {}
        self._own_cpu, self._reading = 0.0, False
        self._own.connect(self._take_own)
        self._parts: dict = {}
        self._parts_sig.connect(self._take_parts)
        self._tmr = QTimer(self); self._tmr.timeout.connect(self._step)
        self._slow = QTimer(self); self._slow.timeout.connect(self._read_own)

    def showEvent(self, e):
        super().showEvent(e)
        self._step(); self._read_own()
        self._tmr.start(1000); self._slow.start(5000)

    def hideEvent(self, e):
        super().hideEvent(e)
        self._tmr.stop(); self._slow.stop()

    def _read_own(self) -> None:
        """Memory and CPU of JARVIS and its helper processes, off the GUI thread."""
        if self._reading:
            return
        self._reading = True

        def go():
            mem = cpu = 0.0
            try:
                me = psutil.Process()
                for pr in [me] + me.children(recursive=True):
                    try:
                        mem += pr.memory_info().rss / 1048576
                        cpu += pr.cpu_percent(None)
                    except psutil.Error:
                        pass
            finally:
                try:
                    self._parts_sig.emit(self._read_parts())
                    self._own.emit(mem, cpu)
                except RuntimeError:                     # the tab was closed meanwhile
                    pass
        threading.Thread(target=go, daemon=True, name="own-usage").start()

    @staticmethod
    def _read_parts() -> dict:
        """Which of JARVIS's parts are up, today's Gemini requests, memory pressure, and how long commands take."""
        try:
            from core import budget, memory_watch, services
            from core.commands import log
            t = log.timing().get("direct", {}).get("acted", {})
            return {"parts": services.status(), "gemini": budget.summary(), "pressure": memory_watch.NAMES[memory_watch.pressure()],
                    "acted": t.get("typical"), "slow": t.get("slow")}
        except Exception as exc:
            print(f"[System] {exc}")
            return {}

    def _take_parts(self, d) -> None:
        self._parts = d

    def _take_own(self, mem: float, cpu: float) -> None:
        self._reading = False
        self._now["own"], self._own_cpu = mem, cpu
        self._hist["own"].append(mem)

    def _step(self) -> None:
        s = self._m.snapshot()
        for k in ("cpu", "mem", "gpu", "net", "tmp"):
            self._now[k] = float(s.get(k, -1))
            self._hist[k].append(max(0.0, self._now[k]))
        self.update()

    def _value(self, key: str, unit: str) -> tuple[str, str]:
        v = self._now.get(key, -1)
        if v < 0:
            return "—", ""
        if key == "net" and v < 1:
            return f"{v * 1024:.0f}", "KB/s"
        return (f"{v:.1f}" if key == "net" else f"{v:,.0f}"), unit

    def paintEvent(self, _):
        c, rad = T.C, T.radius("m")
        p = QPainter(self); p.setRenderHint(QPainter.RenderHint.Antialiasing)
        W, H, m = self.width(), self.height(), T.pad(28)
        p.fillRect(self.rect(), QColor(c.BG))
        p.setFont(F(15, 600)); p.setPen(QColor(c.TEXT)); p.drawText(QRectF(m, m - 6, W - 2 * m, 30), Qt.AlignmentFlag.AlignVCenter, "System")
        up = time.time() - psutil.boot_time()
        bits = [platform.node().split(".")[0], f"up {int(up // 86400)} d {int(up % 86400 // 3600)} h" if up > 86400 else f"up {int(up // 3600)} h {int(up % 3600 // 60)} min"]
        wait = self._answer()
        if wait:
            bits.append(f"answers in {wait:.1f} s")
        p.setFont(F(8.5)); p.setPen(QColor(c.TEXT_MED)); p.drawText(QRectF(m, m + 24, W - 2 * m, 20), Qt.AlignmentFlag.AlignVCenter, "  ·  ".join(bits))
        top, gap = m + 60, T.pad(14)
        side = 250 if W > 860 else 0
        cols = 3 if W - side > 660 else 2
        cw = (W - 2 * m - side - (gap if side else 0) - gap * (cols - 1)) / cols
        rows = (len(self.CARDS) + cols - 1) // cols
        ch = min(208.0, max(104.0, (H - top - m - gap * (rows - 1)) / rows))
        for i, (key, name, vmax, unit) in enumerate(self.CARDS):
            r = QRectF(m + (i % cols) * (cw + gap), top + (i // cols) * (ch + gap), cw, ch)
            p.setPen(QPen(QColor(c.BORDER), 1)); p.setBrush(QColor(c.PANEL)); p.drawRoundedRect(r, rad, rad)
            v = self._now.get(key, -1)
            warn = key in ("cpu", "mem", "gpu", "tmp") and v > 88
            p.setFont(F(8.5, 500)); p.setPen(QColor(c.TEXT_MED)); p.drawText(r.adjusted(16, 12, -16, 0), Qt.AlignmentFlag.AlignTop, name)
            num, u = self._value(key, unit)
            p.setFont(F(19, 600)); p.setPen(QColor(c.RED if warn else c.TEXT if v >= 0 else c.TEXT_DIM))
            nr = r.adjusted(16, 32, -16, 0); p.drawText(nr, Qt.AlignmentFlag.AlignTop, num)
            nw = p.fontMetrics().horizontalAdvance(num)
            p.setFont(F(8.5)); p.setPen(QColor(c.TEXT_DIM)); p.drawText(nr.adjusted(nw + 5, 11, 0, 0), Qt.AlignmentFlag.AlignTop, u)
            if key == "own" and v >= 0:
                p.drawText(nr.adjusted(0, 11, 0, 0), Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignRight, f"{self._own_cpu:.0f}% CPU")
            if v < 0:
                p.drawText(nr.adjusted(0, 34, 0, 0), Qt.AlignmentFlag.AlignTop, "Not reported by this Mac")
                continue
            self._spark(p, QRectF(r.left() + 16, r.top() + 72, cw - 32, ch - 88), list(self._hist[key]), vmax, QColor(c.RED if warn else c.PRI))
        if side:
            self._paint_side(p, QRectF(W - m - side, top, side, rows * ch + (rows - 1) * gap), rad)
        p.end()

    @staticmethod
    def _spark(p, r, hist, vmax, col) -> None:
        if len(hist) < 2 or r.height() < 10:
            return
        top = max(max(hist) * 1.15, vmax * .2, 1e-6)
        path = QPainterPath()
        for j, v in enumerate(hist):
            pt = QPointF(r.left() + r.width() * j / (len(hist) - 1), r.bottom() - r.height() * min(1.0, v / top))
            path.moveTo(pt) if j == 0 else path.lineTo(pt)
        fill = QPainterPath(path); fill.lineTo(r.bottomRight()); fill.lineTo(r.bottomLeft()); fill.closeSubpath()
        g = QLinearGradient(0, r.top(), 0, r.bottom()); a, b = QColor(col), QColor(col); a.setAlpha(46); b.setAlpha(0)
        g.setColorAt(0, a); g.setColorAt(1, b)
        p.setPen(Qt.PenStyle.NoPen); p.setBrush(g); p.drawPath(fill)
        p.setPen(QPen(col, 1.5)); p.setBrush(Qt.BrushStyle.NoBrush); p.drawPath(path)

    def _paint_side(self, p, r, rad) -> None:
        c = T.C
        p.setPen(QPen(QColor(c.BORDER), 1)); p.setBrush(QColor(c.PANEL)); p.drawRoundedRect(r, rad, rad)
        y, x, w = r.top() + 14, r.left() + 16, r.width() - 32

        def head(text):
            nonlocal y
            p.setFont(F(8.5, 500)); p.setPen(QColor(c.TEXT_MED)); p.drawText(QRectF(x, y, w, 18), Qt.AlignmentFlag.AlignVCenter, text); y += 26

        def line(name, value, dot):
            nonlocal y
            if y > r.bottom() - 22:
                return
            p.setPen(Qt.PenStyle.NoPen); p.setBrush(QColor(dot)); p.drawEllipse(QRectF(x, y + 7, 6, 6))
            p.setFont(F(8.5)); p.setPen(QColor(c.TEXT)); p.drawText(QRectF(x + 14, y, w - 14, 20), Qt.AlignmentFlag.AlignVCenter, name)
            p.setPen(QColor(c.TEXT_DIM)); p.drawText(QRectF(x, y, w, 20), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, value); y += 23
        if self._parts:
            head("JARVIS's parts")
            names = {"ears": "Hearing", "voice": "Speaking", "brain": "Thinking", "hands": "Scripts"}
            for k, h in self._parts["parts"].items():
                line(names[k], f"{h.get('mb', 0):.0f} MB" if h.get("ok") else "Not running", c.GREEN if h.get("ok") else c.BORDER_B)
            pr = self._parts["pressure"]
            line("Memory pressure", pr.capitalize(), {"green": c.GREEN, "yellow": c.ACC2}.get(pr, c.RED))
            g = self._parts["gemini"]
            line("Gemini today", f"{g['lite']['used'] + g['flash']['used']} of {g['lite']['limit'] + g['flash']['limit']}", c.PRI)
            if self._parts["acted"] is not None:
                line("Commands done in", f"{self._parts['acted'] / 1000:.1f} s, slow {self._parts['slow'] / 1000:.1f} s", c.PRI)
            y += 10
        head("Connections")
        for name, status in self._links():
            line(name, status, {"Connected": c.GREEN, "Slow": c.ACC2, "Error": c.RED}.get(status, c.BORDER_B))
        y += 10
        head("Open panels")
        for t in self._panels():
            line(t["label"], "Asleep" if t["asleep"] else "In front" if t["front"] else "Paused", c.BORDER_B if t["asleep"] else c.PRI if t["front"] else c.TEXT_DIM)


# ── Logs ────────────────────────────────────────────────────────────────────
class LogsPage(QWidget):
    """The log files themselves, live, with a filter."""
    FILES = (("run", "This run", LOGS / "Jarvis.log"), ("crash", "Crashes", LOGS / "Jarvis-crash.log"))
    TAIL = 160_000                                   # bytes read from the end of the file

    def __init__(self, activity, parent=None):
        super().__init__(parent)
        self._activity, self._which, self._sig = activity, "activity", None
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True); self.setObjectName("Logs")
        T.css(self, lambda: f"QWidget#Logs {{ background: {T.C.BG}; }}")
        v = QVBoxLayout(self); v.setContentsMargins(T.pad(28), T.pad(22), T.pad(28), T.pad(20)); v.setSpacing(12)
        h = QHBoxLayout(); h.setSpacing(12)
        h.addWidget(label("Logs", 15, weight=600)); h.addSpacing(8)
        seg = Segments([("activity", "Activity")] + [(k, n) for k, n, _p in self.FILES], "activity"); seg.picked.connect(self._pick)
        h.addWidget(seg); h.addStretch()
        self._find = line_edit("Filter", 30); self._find.setFixedWidth(200); self._find.textChanged.connect(lambda _t: self._fill(True))
        h.addWidget(self._find)
        b = button("Show in Finder", "ghost", icon="folder-open"); b.clicked.connect(self._reveal)
        h.addWidget(b)
        v.addLayout(h)
        self._text = QPlainTextEdit(); self._text.setReadOnly(True); fit(self._text, 8.5, mono=True)
        self._text.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        T.css(self._text, lambda: f"QPlainTextEdit {{ background: {T.C.DARK}; color: {T.C.TEXT_MED}; border: 1px solid {T.C.BORDER}; border-radius: {T.radius('m')}px;"
                                  f" padding: 10px; selection-background-color: {T.C.PRI_DIM}; }}" + scroll_qss())
        v.addWidget(self._text, 1)
        self._tmr = QTimer(self); self._tmr.timeout.connect(self._fill)

    def showEvent(self, e):
        super().showEvent(e); self._fill(True); self._tmr.start(1500)

    def hideEvent(self, e):
        super().hideEvent(e); self._tmr.stop()

    def _pick(self, which) -> None:
        self._which = which; self._fill(True)

    def _path(self) -> Path | None:
        return next((p for k, _n, p in self.FILES if k == self._which), None)

    def _read(self) -> tuple[object, str]:
        p = self._path()
        if p is None:
            lines = self._activity()
            return (len(lines), lines[-1:] and lines[-1]), "\n".join(lines)
        try:
            st = p.stat()
            with open(p, "rb") as f:
                f.seek(max(0, st.st_size - self.TAIL))
                return (st.st_size, st.st_mtime), f.read().decode("utf-8", "replace")
        except OSError:
            return None, "Nothing here yet." if self._which == "crash" else "No log file yet."

    def _fill(self, force: bool = False) -> None:
        sig, text = self._read()
        if sig == self._sig and not force:
            return
        self._sig = sig
        want = self._find.text().strip().lower()
        if want:
            text = "\n".join(l for l in text.splitlines() if want in l.lower()) or "No line has that in it."
        sb = self._text.verticalScrollBar()
        stick = force or sb.value() >= sb.maximum() - 4
        self._text.setPlainText(text)
        if stick:
            sb.setValue(sb.maximum())

    def _reveal(self) -> None:
        p = self._path() or self.FILES[0][2]
        subprocess.Popen(["open", "-R", str(p)] if p.exists() else ["open", str(LOGS)])


# ── Files ───────────────────────────────────────────────────────────────────
class _Drop(QWidget):
    dropped = pyqtSignal(str)
    browse = pyqtSignal()

    def __init__(self):
        super().__init__()
        self.setAcceptDrops(True); self.setCursor(Qt.CursorShape.PointingHandCursor); self.setFixedHeight(T.pad(190))
        self._over = self._hov = False

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction(); self._over = True; self.update()

    def dragLeaveEvent(self, _): self._over = False; self.update()

    def dropEvent(self, e):
        self._over = False; self.update()
        if e.mimeData().urls():
            self.dropped.emit(e.mimeData().urls()[0].toLocalFile())

    def enterEvent(self, _): self._hov = True; self.update()

    def leaveEvent(self, _): self._hov = False; self.update()

    def mouseReleaseEvent(self, _): self.browse.emit()

    def paintEvent(self, _):
        c, rad = T.C, T.radius("m")
        p = QPainter(self); p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        pen = QPen(QColor(c.PRI if self._over else c.TEXT_DIM if self._hov else c.BORDER_B), 1.2, Qt.PenStyle.DashLine)
        p.setPen(pen); p.setBrush(QColor(c.PRI_GHO if self._over else c.PANEL)); p.drawRoundedRect(r, rad, rad)
        hub_icons.paint(p, "file-up", QRectF(r.center().x() - 13, r.center().y() - 44, 26, 26), QColor(c.PRI if self._over else c.TEXT_MED))
        p.setFont(F(9.5, 500)); p.setPen(QColor(c.TEXT))
        p.drawText(QRectF(r.left(), r.center().y() - 6, r.width(), 24), Qt.AlignmentFlag.AlignCenter, "Let go to hand it over" if self._over else "Drop a file here, or click to choose one")
        p.setFont(F(8.5)); p.setPen(QColor(c.TEXT_DIM))
        p.drawText(QRectF(r.left(), r.center().y() + 18, r.width(), 20), Qt.AlignmentFlag.AlignCenter, "Pictures, video, audio, PDF, documents, code, data")
        p.end()


class FilesPage(Page):
    """Hand JARVIS a file and say what to do with it."""
    ASKS = {"image": ("What is in this picture?", "Read the text in it", "Remove the background"),
            "video": ("Summarise this video", "Take out the audio"), "audio": ("Transcribe this", "Summarise what is said"),
            "pdf": ("Summarise this PDF", "Make flashcards from it", "Quiz me on it"), "excel": ("What stands out in this data?", "Make a chart"),
            "data": ("What stands out in this data?", "Make a chart"), "code": ("Explain this code", "Find bugs in it")}
    COMMON = ("Summarise it", "Explain it simply")

    def __init__(self, panel, recent, ask, parent=None):
        super().__init__("Files", "Hand over a file, then say or pick what to do with it.", parent=parent)
        self._panel, self._recent, self._ask = panel, recent, ask
        d = _Drop(); d.dropped.connect(self._take); d.browse.connect(panel.browse)
        self.add(d)
        self._now = QWidget(); self._now.setStyleSheet("background: transparent;")
        self._nl = QVBoxLayout(self._now); self._nl.setContentsMargins(0, 8, 0, 0)
        self.add(self._now)
        self.section("This session")
        self._list = QVBoxLayout(); self.col.addLayout(self._list)
        self.finish()
        panel.file_selected.connect(self._fill)
        self._fill()

    def _take(self, path: str) -> None:
        self._panel.take_file(path)

    @staticmethod
    def _clear(lay) -> None:
        while lay.count():
            it = lay.takeAt(0)
            if it.widget():
                it.widget().hide(); it.widget().deleteLater()

    def _fill(self, *_a) -> None:
        self._clear(self._nl); self._clear(self._list)
        cur = self._panel.current_file()
        if cur:
            p = Path(cur)
            self._nl.addWidget(label(f"{p.name}  ·  {file_size(p)}", 9.5, weight=500))
            box = QWidget(); box.setStyleSheet("background: transparent;"); fl = FlowLayout(box, 8)
            for t in dict.fromkeys(self.ASKS.get(file_kind(p), ()) + self.COMMON):
                b = button(t); b.clicked.connect(lambda _c=False, t=t: self._ask(t)); fl.addWidget(b)
            self._nl.addWidget(box)
        items = [x for x in reversed(self._recent()) if x != cur]
        if not items:
            self._list.addWidget(label("No other files yet.", 8.5, "TEXT_DIM"))
        for x in items[:8]:
            b = button("Use again", "quiet"); b.clicked.connect(lambda _c=False, x=x: self._take(x))
            self._list.addWidget(row(Path(x).name, str(Path(x).parent).replace(str(Path.home()), "~"), b))


# ── Results ─────────────────────────────────────────────────────────────────
RESULTS_FILE = Path(__file__).resolve().parent / "config" / "cache" / "results.json"
MOST_RESULTS = 20


def load_results() -> list[tuple[str, str, float]]:
    """What was found before JARVIS was last closed."""
    try:
        got = json.loads(RESULTS_FILE.read_text(encoding="utf-8"))
        return [(str(t), str(x), float(at)) for t, x, at in got][-MOST_RESULTS:]
    except (OSError, ValueError, TypeError):
        return []


def keep_results(results) -> None:
    try:
        RESULTS_FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = RESULTS_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(results[-MOST_RESULTS:], ensure_ascii=False), encoding="utf-8")
        tmp.replace(RESULTS_FILE)
    except OSError as exc:
        print(f"[Results] not kept: {exc}")


class ResultsPage(QWidget):
    """Briefings, searches and reports: the last twenty, newest first."""

    def __init__(self, results, parent=None):
        super().__init__(parent)
        self._results = results                       # a list of (title, text, time), newest last
        self._at = 0.0                                # when the one being read came in: kept in view as others arrive
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True); self.setObjectName("Results")
        T.css(self, lambda: f"QWidget#Results {{ background: {T.C.BG}; }}")
        h = QHBoxLayout(self); h.setContentsMargins(0, 0, 0, 0); h.setSpacing(0)
        self._list = QListWidget(); self._list.setFixedWidth(250); fit(self._list, 9)
        T.css(self._list, lambda: f"QListWidget {{ background: {T.C.PANEL}; border: none; border-right: 1px solid {T.C.BORDER}; padding: 10px 8px; outline: 0; }}"
                                  f"QListWidget::item {{ color: {T.C.TEXT_MED}; padding: 9px 10px; border-radius: {T.radius('s')}px; }}"
                                  f"QListWidget::item:hover {{ background: {T.C.PANEL2}; }}"
                                  f"QListWidget::item:selected {{ background: {T.C.PANEL2}; color: {T.C.TEXT}; }}" + scroll_qss())
        self._list.currentRowChanged.connect(self._show)
        h.addWidget(self._list)
        side = QWidget(); side.setStyleSheet("background: transparent;"); v = QVBoxLayout(side); v.setContentsMargins(34, 24, 24, 0); v.setSpacing(4)
        head = QHBoxLayout(); head.setSpacing(10)
        self._title = label("", 14, weight=600, wrap=True); head.addWidget(self._title, 1)
        self._copy = button("Copy", "quiet", icon="copy"); self._copy.clicked.connect(self._to_clipboard); head.addWidget(self._copy, 0, Qt.AlignmentFlag.AlignTop)
        v.addLayout(head)
        self._when = label("", 8.5, "TEXT_DIM"); v.addWidget(self._when)
        self._text = QTextBrowser(); self._text.setOpenExternalLinks(True); fit(self._text, 9.5)
        T.css(self._text, lambda: f"QTextBrowser {{ background: transparent; border: none; color: {T.C.TEXT}; padding: 10px 10px 24px 0; selection-background-color: {T.C.PRI_DIM}; }}" + scroll_qss())
        v.addWidget(self._text, 1)
        h.addWidget(side, 1)
        self.refresh()

    def refresh(self) -> None:
        newest, reading = self._list.currentRow() <= 0, self._at
        self._list.blockSignals(True)
        self._list.clear()
        for title, _t, at in reversed(self._results):
            self._list.addItem(QListWidgetItem(f"{title}\n{self._clock(at)}"))
        row = 0 if newest else next((i for i, (_a, _b, at) in enumerate(reversed(self._results)) if at == reading), 0)
        self._list.setCurrentRow(row if self._results else -1)
        self._list.blockSignals(False)
        self._list.setVisible(bool(self._results)); self._copy.setVisible(bool(self._results))
        if self._results:
            self._show(row)
        else:
            self._title.setText("Nothing yet"); self._when.setText("Briefings, search results and reports land here."); self._text.clear()

    @staticmethod
    def _clock(at: float, long: bool = False) -> str:
        t, today = time.localtime(at), time.localtime()
        if t[:3] == today[:3]:
            return time.strftime("Today at %H:%M" if long else "%H:%M", t)
        return time.strftime("%A %d %B at %H:%M" if long else "%a %H:%M", t)

    def _show(self, i: int) -> None:
        if not 0 <= i < len(self._results):
            return
        from hub_pet_render import md_html
        title, text, self._at = self._results[-1 - i]
        self._title.setText(title); self._when.setText(self._clock(self._at, True))
        self._text.setHtml(md_html(text, T.md_look()))

    def _to_clipboard(self) -> None:
        i = self._list.currentRow()
        if 0 <= i < len(self._results):
            from PyQt6.QtWidgets import QApplication
            QApplication.clipboard().setText(self._results[-1 - i][1])


# ── Controls ────────────────────────────────────────────────────────────────
class ControlsPage(Page):
    """Switches for right now. Everything that is a preference lives in Settings."""

    def __init__(self, win, parent=None):
        super().__init__("Controls", "Switches for what JARVIS is doing right now.", parent=parent)
        self._win = win
        self.section("Modes")
        self._switch("Meeting mode", "Microphone off, no sounds or cards, graphics turned down.", lambda: win._meeting, win.set_meeting_mode)
        self._switch("Pet mode", "The orb stays quiet on the desktop. Click it to type.", lambda: win._pet, win.set_pet_mode)
        self._switch("Focus session", "25 minutes on, 5 off, with the countdown round the orb.", win._focus_on, lambda _on: win._toggle_focus())
        self._switch("Gestures", "The camera watches for hand gestures.", lambda: win._gesture_engine is not None, lambda on: win._toggle_gestures(on))
        self.section("Graphics")
        g = Segments([("auto", "Automatic"), ("full", "Full"), ("eco", "Low power")], win._power.mode); g.picked.connect(win._set_graphics)
        self.add(row("How hard the graphics work", "Automatic turns them down on battery and in Low Power Mode.", g))
        self.section("Starting up")
        self._switch("Open at login", "", win._check_autostart, lambda _on: win._toggle_autostart())
        from memory.config_manager import get_brief_enabled, save_brief_enabled
        self._switch("Morning brief", "Calendar, weather and news when JARVIS first starts each day.", get_brief_enabled, save_brief_enabled)
        b = button("Create"); b.clicked.connect(win._create_desktop_shortcut)
        self.add(row("Desktop shortcut", "", b))
        self.section("Window")
        b = button("Full screen", icon="maximize"); b.clicked.connect(win._toggle_fullscreen)
        self.add(row("Hub window", "F11 does the same.", b))
        b = button("Quit JARVIS", "danger"); b.clicked.connect(win._quit_everything)
        self.add(row("Quit", "Closing the hub only hides it; this stops JARVIS.", b))
        self.finish()

    def _switch(self, title, detail, read, write) -> None:
        try:
            on = bool(read())
        except Exception:
            on = False
        s = Switch(on, title); s.toggled.connect(lambda v: write(v))
        self.add(row(title, detail, s))


def open_path(p) -> None:
    subprocess.Popen(["open", os.fspath(p)])
