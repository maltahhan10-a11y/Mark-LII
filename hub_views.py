"""The hub's centre views: what JARVIS sees, and what it is doing.

Three panels that take the reactor's place when chosen from the VIEW strip:

  ScreenView   the desktop as the screen agent sees it, with every circle,
               box, arrow and label it drew -- the same marks, drawn by the
               same code, as on the desktop itself. Live at 2 fps while it
               is on screen (the hub window is left out of the capture, so
               it does not mirror itself), and frozen on the exact frame the
               agent analysed for a few seconds after each analysis.
  CameraView   the camera through the gesture engine's eyes: its frames,
               its hand landmarks, at 8 fps, only while visible.
  TasksView    every tool call as it starts, runs and finishes.

Nothing here costs anything while another view is showing: each view
starts its feed in showEvent and stops it in hideEvent.
"""
from __future__ import annotations

import sys
import time
from collections import deque

from PyQt6.QtCore import QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QImage, QPainter, QPen, QPixmap
from PyQt6.QtWidgets import QWidget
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
    try:
        from ui import C
        return C
    except Exception:                       # tests, headless
        import theme
        C = type("C", (), theme.tokens("dark"))
        return C


def _fit(img_w: int, img_h: int, W: int, H: int, pad: int = 10) -> QRectF:
    """Largest rect with the image's aspect that fits, centred."""
    if img_w <= 0 or img_h <= 0:
        return QRectF(pad, pad, max(1, W - 2 * pad), max(1, H - 2 * pad))
    aw, ah = W - 2 * pad, H - 2 * pad
    s = min(aw / img_w, ah / img_h)
    w, h = img_w * s, img_h * s
    return QRectF((W - w) / 2, (H - h) / 2, w, h)


def _frame(p: QPainter, W: int, H: int, C, title: str, sub: str = "") -> None:
    """The heading every page has: its name, and a detail on the right."""
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setFont(_F(14, QFont.Weight.Bold)); p.setPen(_c(C.WHITE))
    p.drawText(QRectF(22, 16, W - 44, 26), Qt.AlignmentFlag.AlignVCenter, title)
    if sub:
        p.setFont(_F(8.5)); p.setPen(_c(C.TEXT_DIM))
        p.drawText(QRectF(22, 16, W - 44, 26), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, sub)


def _empty(p: QPainter, W: int, H: int, C, icon: str, title: str, text: str) -> None:
    """What stands where there is nothing yet."""
    import theme
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    theme.paint_icon(p, QRectF(W / 2 - 14, H / 2 - 52, 28, 28), icon, C.TEXT_DIM, 1.5)
    p.setFont(_F(11, QFont.Weight.Bold)); p.setPen(_c(C.TEXT))
    p.drawText(QRectF(20, H / 2 - 12, W - 40, 24), Qt.AlignmentFlag.AlignCenter, title)
    p.setFont(_F(9.5)); p.setPen(_c(C.TEXT_DIM))
    p.drawText(QRectF(20, H / 2 + 14, W - 40, 40), Qt.AlignmentFlag.AlignHCenter | Qt.TextFlag.TextWordWrap, text)


def _fit_below(img_w: int, img_h: int, W: int, H: int) -> QRectF:
    """The picture's place under the heading."""
    r = _fit(img_w, img_h, W - 24, H - 66, pad=10)
    return r.translated(12, 54)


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
        self._hidden_from_capture = False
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
        if sys.platform == "win32" and not self._hidden_from_capture:
            # The hub leaves itself out of captures, or it would film itself.
            from core.win import windows
            self._hidden_from_capture = windows.not_captured(int(self.window().winId()))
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
    def paintEvent(self, _):
        C = _palette()
        p = QPainter(self)
        W, H = self.width(), self.height()
        p.fillRect(self.rect(), _c(C.BG))
        seen_live = self._seen is not None and (time.monotonic() - self._seen_at) < HOLD_SEEN_S
        img = self._seen if seen_live else self._live
        if img is None:
            _frame(p, W, H, C, "Screen")
            _empty(p, W, H, C, "monitor", "No picture yet", "The screen could not be read.")
            return
        r = _fit_below(img.width(), img.height(), W, H)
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
            _frame(p, W, H, C, "Screen", f"What Jarvis looked at, {stamp}")
            p.setPen(QPen(_c(C.PRI), 2))
            p.drawRect(r.adjusted(-2, -2, 2, 2))
        else:
            _frame(p, W, H, C, "Screen", "Live")


class CameraView(QWidget):
    """The gesture engine's camera, landmarks and all."""

    _frame_sig = pyqtSignal(object, list)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self.setMinimumSize(300, 220)
        self._engine = None
        self._px: QPixmap | None = None
        self._lm: list = []
        self._fps_t = deque(maxlen=12)
        self._frame_sig.connect(self._on_frame)

    def set_engine(self, engine) -> None:
        self._engine = engine
        if self.isVisible():
            self._arm()

    def _arm(self) -> None:
        if self._engine is not None and hasattr(self._engine, "set_frame_sink"):
            self._engine.set_frame_sink(lambda f, lm: self._frame_sig.emit(f, list(lm)), fps=8.0)

    def showEvent(self, e):
        super().showEvent(e)
        self._arm()

    def hideEvent(self, e):
        super().hideEvent(e)
        if self._engine is not None and hasattr(self._engine, "set_frame_sink"):
            self._engine.set_frame_sink(None)

    def _on_frame(self, frame, landmarks) -> None:
        try:
            import numpy as np
            h, w = frame.shape[:2]
            rgb = np.ascontiguousarray(frame[:, :, ::-1])
            img = QImage(rgb.data, w, h, 3 * w, QImage.Format.Format_RGB888).copy()
            self._px = QPixmap.fromImage(img)
        except Exception:
            return
        self._lm = landmarks
        self._fps_t.append(time.monotonic())
        self.update()

    def paintEvent(self, _):
        C = _palette()
        p = QPainter(self)
        W, H = self.width(), self.height()
        p.fillRect(self.rect(), _c(C.BG))
        if self._px is None:
            _frame(p, W, H, C, "Camera")
            _empty(p, W, H, C, "camera", "Camera is off" if self._engine is None else "Starting the camera", "")
            return
        r = _fit_below(self._px.width(), self._px.height(), W, H)
        p.drawPixmap(r.toRect(), self._px)
        # hand skeletons: MediaPipe's 21 points, joined the usual way
        bones = ((0, 1), (1, 2), (2, 3), (3, 4), (0, 5), (5, 6), (6, 7), (7, 8), (5, 9), (9, 10),
                 (10, 11), (11, 12), (9, 13), (13, 14), (14, 15), (15, 16), (13, 17), (17, 18),
                 (18, 19), (19, 20), (0, 17))
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        for hand in self._lm:
            pts = []
            for lm in hand:                      # (x, y, z) floats, not MediaPipe objects
                pts.append((r.x() + lm[0] * r.width(), r.y() + lm[1] * r.height()))
            p.setPen(QPen(_c(C.PRI, 200), 2))
            for a, b in bones:
                if a < len(pts) and b < len(pts):
                    p.drawLine(int(pts[a][0]), int(pts[a][1]), int(pts[b][0]), int(pts[b][1]))
            p.setPen(QPen(_c(C.ACC, 240), 1))
            p.setBrush(_c(C.ACC, 220))
            for x, y in pts:
                p.drawEllipse(QRectF(x - 3, y - 3, 6, 6))
        fps = 0.0
        if len(self._fps_t) > 2:
            fps = (len(self._fps_t) - 1) / max(1e-3, self._fps_t[-1] - self._fps_t[0])
        _frame(p, W, H, C, "Camera",
               f"{len(self._lm)} hand{'s' if len(self._lm) != 1 else ''}, {fps:.0f} frames a second")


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
        p.setPen(QPen(_c(C.RED if hot else C.BORDER_B), 1))
        p.setBrush(_c(C.RED, 30) if hot else _c(C.PANEL))
        p.drawRoundedRect(r, 7, 7)
        p.setPen(_c(C.RED)); p.setFont(_F(8.5, QFont.Weight.Medium))
        p.drawText(r, Qt.AlignmentFlag.AlignCenter, text)
        self._hits.append((r, key))

    def paintEvent(self, _):
        import theme
        C = _palette()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        W, H = self.width(), self.height()
        p.fillRect(self.rect(), _c(C.BG))
        self._hits = []
        running = sum(1 for r in self._rows if r["t1"] is None)
        many = sum(1 for r in self._rows if r["t1"] is None and r["id"] and not r["stopping"]) >= 2
        _frame(p, W, H, C, "Tasks", "" if many or not self._rows else f"{running} running" if running else "Nothing running")
        if not self._rows:
            _empty(p, W, H, C, "list-checks", "Nothing running", "What Jarvis does for you shows up here while it happens.")
            return
        if many:
            self._pill(p, QRectF(W - 22 - 84, 14, 84, 30), "Stop all", "*", C)
        x, rw, y = 22.0, W - 44.0, 58.0
        now = time.monotonic()
        for row in self._rows:
            line = row["args"] if row["t1"] is None or not row["result"] else row["result"]
            h = 58.0 if line else 42.0
            if y + h > H - 12:
                break
            live, stopped = row["t1"] is None, row.get("stopped")
            icon, col = (("activity", C.PRI) if live else ("circle-stop", C.ACC) if stopped
                         else ("circle-check", C.GREEN) if row["ok"] else ("circle-x", C.RED))
            secs = (now if live else row["t1"]) - row["t0"]
            p.setPen(QPen(_c(C.PRI_DIM if live else C.BORDER), 1)); p.setBrush(_c(C.PANEL))
            p.drawRoundedRect(QRectF(x + 0.5, y + 0.5, rw - 1, h - 1), 9, 9)
            theme.paint_icon(p, QRectF(x + 14, y + 12, 17, 17), icon, col)
            stop = live and row["id"] and not row["stopping"]
            right = 150 if stop else 84
            p.setFont(_F(9.5, QFont.Weight.Medium)); p.setPen(_c(C.WHITE))
            p.drawText(QRectF(x + 42, y + 10, rw - 42 - right, 20), Qt.AlignmentFlag.AlignVCenter,
                       p.fontMetrics().elidedText(row["name"].replace("_", " ").capitalize(), Qt.TextElideMode.ElideRight,
                                                  int(rw - 42 - right)))
            p.setPen(_c(C.TEXT_DIM)); p.setFont(_F(8.5))
            state = "Stopping" if row["stopping"] and live else "Stopped" if stopped else f"{secs:.1f} s"
            p.drawText(QRectF(x + rw - right, y + 10, right - (70 if stop else 14), 20),
                       Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, state)
            if stop:
                self._pill(p, QRectF(x + rw - 62, y + 8, 50, 24), "Stop", row["id"], C)
            if line:
                p.setPen(_c(C.TEXT_MED)); p.setFont(_F(8.5))
                p.drawText(QRectF(x + 42, y + 32, rw - 56, 18), Qt.AlignmentFlag.AlignVCenter,
                           p.fontMetrics().elidedText(line, Qt.TextElideMode.ElideRight, int(rw - 56)))
            y += h + 8


def _args_line(args) -> str:
    if not args:
        return ""
    try:
        return ", ".join(f"{k}={str(v)[:40]}" for k, v in dict(args).items())[:160]
    except Exception:
        return str(args)[:160]
