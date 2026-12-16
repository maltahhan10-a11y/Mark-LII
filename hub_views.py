"""The hub's centre views: what JARVIS sees, and what it is doing.

Two of the hub's panels:

  ScreenView   the desktop as the screen agent sees it, with every circle,
               box, arrow and label it drew -- the same marks, drawn by the
               same code, as on the desktop itself. Live at 2 fps while it
               is on screen (the hub window is left out of the capture, so
               it does not mirror itself), and frozen on the exact frame the
               agent analysed for a few seconds after each analysis.
  TasksView    every tool call as it starts, runs and finishes.

Nothing here costs anything while another view is showing: each view
starts its feed in showEvent and stops it in hideEvent.
"""
from __future__ import annotations

import time
from collections import deque

from PyQt6.QtCore import QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QImage, QPainter, QPen
from PyQt6.QtWidgets import QWidget

import hub_theme as T
from hub_fonts import F as _F

LIVE_FPS = 2.0
HOLD_SEEN_S = 6.0          # how long the analysed frame stays after an analysis
TASK_KEEP = 40


def _c(hexstr: str, alpha: int = 255) -> QColor:
    c = QColor(hexstr)
    c.setAlpha(alpha)
    return c


def _palette():
    """The hub's live colours (the user can re-theme at run time)."""
    return T.C


def _fit(img_w: int, img_h: int, W: int, H: int, pad: int = 10) -> QRectF:
    """Largest rect with the image's aspect that fits, centred."""
    if img_w <= 0 or img_h <= 0:
        return QRectF(pad, pad, max(1, W - 2 * pad), max(1, H - 2 * pad))
    aw, ah = W - 2 * pad, H - 2 * pad
    s = min(aw / img_w, ah / img_h)
    w, h = img_w * s, img_h * s
    return QRectF((W - w) / 2, (H - h) / 2, w, h)


def _frame(p: QPainter, W: int, H: int, C, title: str, sub: str = "") -> None:
    """The panel's title on the left, one line of fact on the right."""
    p.setFont(_F(15, 600)); p.setPen(_c(C.TEXT))
    p.drawText(QRectF(28, 18, W - 56, 30), Qt.AlignmentFlag.AlignVCenter, title)
    if sub:
        p.setFont(_F(8.5)); p.setPen(_c(C.TEXT_MED))
        p.drawText(QRectF(28, 18, W - 56, 30), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, sub)


class ScreenView(QWidget):
    """What the screen agent sees, with its marks on it."""

    _seen_sig = pyqtSignal(bytes)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self.setMinimumSize(300, 220)
        self._live: QImage | None = None
        self._seen: QImage | None = None
        self._seen_at = 0.0
        self._marks: list = []
        self._tmr = QTimer(self)
        self._tmr.timeout.connect(self._grab)
        self._seen_sig.connect(self._on_seen)
        self._win_id: int | None = None
        self._grab_ms = 0.0

    # -- feeds ---------------------------------------------------------------
    def viewer(self):
        """The callback to hand actions.screen_agent.set_viewer (any thread)."""
        return lambda data, mime: self._seen_sig.emit(bytes(data))

    def set_marks(self, marks: list) -> None:
        self._marks = list(marks or [])
        self.update()

    def _on_seen(self, data: bytes) -> None:
        img = QImage.fromData(data)
        if not img.isNull():
            self._seen, self._seen_at = img, time.monotonic()
            self.update()

    def showEvent(self, e):
        super().showEvent(e)
        self._grab()
        self._tmr.start(int(1000 / LIVE_FPS))

    def hideEvent(self, e):
        super().hideEvent(e)
        self._tmr.stop()

    # -- capture -------------------------------------------------------------
    def _window_number(self) -> int | None:
        """The hub's CGWindowID, so the capture can leave the hub out."""
        if self._win_id is not None:
            return self._win_id
        try:
            from PyQt6.QtGui import QGuiApplication
            if QGuiApplication.platformName() != "cocoa":
                self._win_id = 0              # winId() is only an NSView on Cocoa
                return 0
            import objc
            view = objc.objc_object(c_void_p=int(self.window().winId()))
            self._win_id = int(view.window().windowNumber())
        except Exception:
            self._win_id = 0
        return self._win_id

    def _grab(self) -> None:
        if not self.isVisible():
            return
        t0 = time.perf_counter()
        img = None
        try:
            import Quartz
            wid = self._window_number() or 0
            opt = (Quartz.kCGWindowListOptionOnScreenBelowWindow if wid
                   else Quartz.kCGWindowListOptionOnScreenOnly)
            cg = Quartz.CGWindowListCreateImage(
                Quartz.CGRectInfinite, opt, wid,
                Quartz.kCGWindowImageNominalResolution | Quartz.kCGWindowImageBoundsIgnoreFraming)
            if cg is not None:
                w, h = Quartz.CGImageGetWidth(cg), Quartz.CGImageGetHeight(cg)
                bpr = Quartz.CGImageGetBytesPerRow(cg)
                data = Quartz.CGDataProviderCopyData(Quartz.CGImageGetDataProvider(cg))
                img = QImage(bytes(data), w, h, bpr, QImage.Format.Format_ARGB32_Premultiplied).copy()
        except Exception:
            img = None
        if img is None:
            try:
                from PyQt6.QtGui import QGuiApplication
                scr = QGuiApplication.primaryScreen()
                img = scr.grabWindow(0).toImage() if scr else None
            except Exception:
                img = None
        if img is not None and not img.isNull():
            # Keep it the size it is shown at; a 5K frame every half second
            # would be most of the cost.
            self._live = img.scaled(self.width(), self.height(),
                                    Qt.AspectRatioMode.KeepAspectRatio,
                                    Qt.TransformationMode.FastTransformation)
        self._grab_ms = (time.perf_counter() - t0) * 1000
        self.update()

    # -- paint ---------------------------------------------------------------
    def paintEvent(self, _) -> None:
        p = QPainter(self)              # ended here, always: one left open takes the app down
        try:
            self._paint_all(p)
        finally:
            p.end()

    def _paint_all(self, p: QPainter) -> None:
        C = _palette()
        W, H = self.width(), self.height()
        p.fillRect(self.rect(), _c(C.BG))
        seen_live = self._seen is not None and (time.monotonic() - self._seen_at) < HOLD_SEEN_S
        img = self._seen if seen_live else self._live
        if img is None:
            p.setPen(_c(C.TEXT_DIM))
            p.setFont(_F(9.5))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "No picture of the screen yet.\nJARVIS may need the Screen Recording permission.")
            _frame(p, W, H, C, "Screen")
            return
        r = _fit(img.width(), img.height(), W, H - 62, pad=22).translated(0, 54)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        p.drawImage(r, img)
        p.setPen(QPen(_c(C.BORDER_B), 1))
        p.drawRect(r)
        if self._marks:
            from core.screen_marker import draw_marks
            p.save()
            p.setClipRect(r)
            draw_marks(p, self._marks, r.width(), r.height(), r.x(), r.y())
            p.restore()
        if seen_live:
            stamp = time.strftime("%H:%M:%S", time.localtime(time.time() - (time.monotonic() - self._seen_at)))
            _frame(p, W, H, C, "Screen", f"What JARVIS just looked at, {stamp}")
            p.setPen(QPen(_c(C.PRI), 2))
            p.drawRect(r.adjusted(-2, -2, 2, 2))
        else:
            _frame(p, W, H, C, "Screen", "Live, as JARVIS would see it")


class TasksView(QWidget):
    """Tool calls as they happen: name, arguments, outcome, timing -- and a
    STOP pill on every one still running (STOP ALL when there are several)."""

    _event_sig = pyqtSignal(str, str, str, object, str)   # kind, name, detail, ok, call id
    stop_requested = pyqtSignal(str)                      # a call id, or "*" for all

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self.setMinimumSize(300, 220)
        self.setMouseTracking(True)
        self._rows: deque = deque(maxlen=TASK_KEEP)
        self._hits: list[tuple[QRectF, str]] = []         # stop pills from the last paint
        self._hover = ""
        self._event_sig.connect(self._on_event)
        self._tick = QTimer(self)
        self._tick.timeout.connect(self.update)

    def showEvent(self, e):
        super().showEvent(e)
        self._tick.start(500)

    def hideEvent(self, e):
        super().hideEvent(e)
        self._tick.stop()

    # any thread
    def started(self, name: str, args: dict | None, call_id: str = "") -> None:
        self._event_sig.emit("start", name, _args_line(args), None, call_id or "")

    def finished(self, name: str, result: str, ok: bool = True, call_id: str = "") -> None:
        self._event_sig.emit("done", name, str(result or "")[:140], bool(ok), call_id or "")

    def _on_event(self, kind: str, name: str, detail: str, ok, call_id: str) -> None:
        if kind == "start":
            self._rows.appendleft({"id": call_id, "name": name, "args": detail, "t0": time.monotonic(),
                                   "t1": None, "result": "", "ok": None, "stopping": False})
        else:
            match = (lambda r: r["id"] == call_id) if call_id else (lambda r: r["name"] == name)
            for row in self._rows:
                if row["t1"] is None and match(row):
                    row["t1"], row["result"], row["ok"] = time.monotonic(), detail, ok
                    row["stopped"] = row.get("stopping") or detail.startswith("Stopped")
                    break
            else:
                self._rows.appendleft({"id": call_id, "name": name, "args": "", "t0": time.monotonic(),
                                       "t1": time.monotonic(), "result": detail, "ok": ok, "stopping": False})
        self.update()

    # ── STOP ────────────────────────────────────────────────────────────────
    def _hit(self, pos) -> str:
        return next((key for r, key in self._hits if r.contains(pos)), "")

    def mouseMoveEvent(self, e):
        h = self._hit(e.position())
        if h != self._hover:
            self._hover = h
            self.setCursor(Qt.CursorShape.PointingHandCursor if h else Qt.CursorShape.ArrowCursor)
            self.setToolTip("Stop every running task" if h == "*" else ("Stop this task" if h else ""))
            self.update()

    def leaveEvent(self, e):
        self._hover = ""
        self.update()

    def mousePressEvent(self, e):
        key = self._hit(e.position()) if e.button() == Qt.MouseButton.LeftButton else ""
        if not key:
            return super().mousePressEvent(e)
        for row in self._rows:
            if row["t1"] is None and key in ("*", row["id"]):
                row["stopping"] = True
        self.stop_requested.emit(key)
        self.update()

    def _pill(self, p: QPainter, r: QRectF, text: str, key: str, C) -> None:
        hot = self._hover == key
        p.setPen(QPen(_c(C.RED, 255 if hot else 130), 1))
        p.setBrush(_c(C.RED, 46 if hot else 0))
        p.drawRoundedRect(r, T.radius("s"), T.radius("s"))
        p.setPen(_c(C.RED))
        p.setFont(_F(8, 500))
        p.drawText(r, Qt.AlignmentFlag.AlignCenter, text)
        self._hits.append((r, key))

    def unload(self) -> None:
        """Nothing heavy here; the list of what ran is kept while the tab is closed."""

    def paintEvent(self, _) -> None:
        p = QPainter(self)              # ended here, always: one left open takes the app down
        try:
            self._paint_all(p)
        finally:
            p.end()

    def _paint_all(self, p: QPainter) -> None:
        C = _palette()
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        W, H = self.width(), self.height()
        p.fillRect(self.rect(), _c(C.BG))
        self._hits = []
        running = sum(1 for r in self._rows if r["t1"] is None)
        many = sum(1 for r in self._rows if r["t1"] is None and r["id"] and not r["stopping"]) >= 2
        _frame(p, W, H, C, "Tasks", "" if many else f"{running} running" if running else "Nothing running")
        if many:
            self._pill(p, QRectF(W - 28 - 96, 19, 96, 28), "Stop all", "*", C)
        if not self._rows:
            p.setPen(_c(C.TEXT_DIM))
            p.setFont(_F(9.5))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "Everything JARVIS does shows up here, with a way to stop it.")
            return
        x, rw, y, now = 28, W - 56, 62, time.monotonic()
        words = {None: ("Running", C.PRI), "stopping": ("Stopping…", C.ACC2), "stopped": ("Stopped", C.ACC2), True: ("Done", C.GREEN), False: ("Failed", C.RED)}
        for row in self._rows:
            if y > H - 40:
                break
            live = row["t1"] is None
            key = ("stopping" if row["stopping"] else None) if live else "stopped" if row.get("stopped") else bool(row["ok"])
            state, col = words[key]
            p.setPen(QPen(_c(C.BORDER), 1)); p.drawLine(x, y, x + rw, y)
            p.setPen(Qt.PenStyle.NoPen); p.setBrush(_c(col)); p.drawEllipse(QRectF(x + 2, y + 17, 7, 7))
            stop_w = 70 if live and row["id"] and not row["stopping"] else 0
            p.setFont(_F(9.5, 500)); p.setPen(_c(C.TEXT))
            p.drawText(QRectF(x + 22, y + 9, rw - 230 - stop_w, 22), Qt.AlignmentFlag.AlignVCenter, row["name"].replace("_", " ").capitalize())
            secs = (now if live else row["t1"]) - row["t0"]
            p.setFont(_F(8.5)); p.setPen(_c(C.TEXT_MED))
            p.drawText(QRectF(x + rw - 200 - stop_w, y + 9, 192, 22), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, f"{state}  ·  {secs:.1f} s")
            if stop_w:
                self._pill(p, QRectF(x + rw - stop_w + 4, y + 8, stop_w - 4, 24), "Stop", row["id"], C)
            line = row["args"] if live or not row["result"] else row["result"]
            if line:
                p.setPen(_c(C.TEXT_DIM)); p.setFont(_F(8.5))
                p.drawText(QRectF(x + 22, y + 30, rw - 30, 20), Qt.AlignmentFlag.AlignVCenter,
                           p.fontMetrics().elidedText(line, Qt.TextElideMode.ElideRight, int(rw - 30)))
            y += 58 if line else 40


def _args_line(args) -> str:
    if not args:
        return ""
    try:
        return ", ".join(f"{k}={str(v)[:40]}" for k, v in dict(args).items())[:160]
    except Exception:
        return str(args)[:160]
