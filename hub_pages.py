"""The hub's plain pages: Logs, Files and Results.

Each is built when it is first opened and reads what it needs only while it is on screen.
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

from PyQt6.QtCore import QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QPainter, QPen
from PyQt6.QtWidgets import QHBoxLayout, QListWidget, QListWidgetItem, QPlainTextEdit, QTextBrowser, QVBoxLayout, QWidget

import hub_icons
import hub_theme as T
from hub_cards import FlowLayout, Page, Segments, button, label, line_edit, row, scroll_qss
from hub_fonts import F, fit

WINDOWS = sys.platform == "win32"
LOGS = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "Jarvis" if WINDOWS else Path.home() / "Library" / "Logs"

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
        v.addLayout(h); h = QHBoxLayout(); h.setSpacing(8)
        self._find = line_edit("Filter", 30); self._find.textChanged.connect(lambda _t: self._fill(True))
        h.addWidget(self._find, 1)
        b = button("Show in folder" if WINDOWS else "Show in Finder", "ghost", icon="folder-open"); b.clicked.connect(self._reveal)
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
        from core import opener
        opener.reveal(p) if p.exists() else opener.open_path(LOGS)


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
        self._list = QListWidget(); self._list.setWordWrap(True); fit(self._list, 9)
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

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._list.setFixedWidth(max(140, min(250, int(self.width() * .34))))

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
