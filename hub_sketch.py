"""The hub's SKETCHLAB view: a shared page for you and JARVIS.

orb3d/sketch/sketch.html draws everything (strokes, text, maths, images).
This widget hosts it and gives it a real two-way channel (QWebChannel):

    page -> Python   save / load / folders / archive, clipboard in and out,
                     import the screen
    Python -> page   `command` signal: JARVIS writing onto the page (an
                     imported problem, an explanation step by step)

Voice commands arrive on worker threads and go through `request()`, which
queues until the page is ready -- the same pattern as the globe.
"""
from __future__ import annotations

import json
import threading
from pathlib import Path

from PyQt6.QtCore import QObject, QUrl, pyqtSignal, pyqtSlot
from PyQt6.QtWidgets import QVBoxLayout, QWidget

import hub_theme as T
from hub_web import watch
import sketch_store as ss

_HTML = Path(__file__).resolve().parent / "orb3d" / "sketch" / "sketch.html"


class _Bus(QObject):
    cmd = pyqtSignal(str)
    snap = pyqtSignal()


_bus: _Bus | None = None            # None while the panel is closed; commands then wait in _early and ask for it to open
_early: list[str] = []
_snap_event = threading.Event()
_snap_result: dict = {}


def page_snapshot(timeout: float = 4.0) -> dict | None:
    """What is on the Sketchlab page right now, from any thread.

    {"empty": bool, "image": PIL image or None, "text": typed text}. None when
    the page is not available (hub never built, page not loaded).
    """
    if _bus is None:
        return None
    _snap_event.clear()
    _snap_result.clear()
    _bus.snap.emit()
    if not _snap_event.wait(timeout):
        return None
    raw = _snap_result.get("raw")
    try:
        d = json.loads(raw) if raw else None
    except Exception:
        d = None
    if not d:
        return None
    if d.get("empty"):
        return {"empty": True, "image": None, "text": ""}
    img = None
    try:
        import base64
        import io

        import PIL.Image
        img = PIL.Image.open(io.BytesIO(base64.b64decode(d["image"].split(",", 1)[1]))).convert("RGB")
    except Exception as exc:
        print(f"[Sketch] snapshot decode failed: {exc}")
    return {"empty": False, "image": img, "text": d.get("text") or ""}


def request(op: str, **kw) -> None:
    """Thread-safe: hand the page a command (write, explain, image, page)."""
    msg = json.dumps({"op": op, **kw}, ensure_ascii=False)
    if _bus is None:
        _early.append(msg)
        del _early[:-40]
        if op != "status":
            from hub_panels import want
            want("sketch")
    else:
        _bus.cmd.emit(msg)


class Bridge(QObject):
    """What the page may ask of Python. Every slot returns JSON text."""
    command = pyqtSignal(str)          # Python -> page
    screenReady = pyqtSignal(str)      # data URL of an imported screen

    def __init__(self, store: ss.Store, parent=None):
        super().__init__(parent)
        self.store = store
        self.on_hello = None           # set by SketchView: flush queued commands
        self.grab_view = None          # set by SketchView: QImage of the page

    @pyqtSlot()
    def hello(self):
        """The page's channel is live; anything queued can be sent now."""
        if self.on_hello:
            self.on_hello()

    @pyqtSlot(result=str)
    def copyView(self):
        def go():
            from PyQt6.QtGui import QGuiApplication
            img = self.grab_view() if self.grab_view else None
            if img is None or img.isNull():
                raise RuntimeError("nothing to copy")
            QGuiApplication.clipboard().setImage(img)
            return {"w": img.width(), "h": img.height()}
        return self._ok(go)

    def _ok(self, fn, *a):
        try:
            return json.dumps({"ok": True, "data": fn(*a)}, ensure_ascii=False)
        except Exception as exc:
            return json.dumps({"ok": False, "error": str(exc)})

    @pyqtSlot(result=str)
    def tree(self): return self._ok(self.store.tree)

    @pyqtSlot(str, str, result=str)
    def load(self, folder, pid): return self._ok(self.store.load, folder, pid)

    @pyqtSlot(str, str, result=str)
    def save(self, folder, page_json): return self._ok(lambda: self.store.save(folder, json.loads(page_json)))

    @pyqtSlot(str, str, result=str)
    def newPage(self, folder, title): return self._ok(self.store.new_page, folder, title)

    @pyqtSlot(str, result=str)
    def newFolder(self, name): return self._ok(self.store.new_folder, name)

    @pyqtSlot(str, str, str, result=str)
    def movePage(self, folder, pid, to): return self._ok(self.store.move, folder, pid, to)

    @pyqtSlot(str, str, result=str)
    def archivePage(self, folder, pid): return self._ok(self.store.archive, folder, pid)

    @pyqtSlot(str, str, str, result=str)
    def renamePage(self, folder, pid, title): return self._ok(self.store.rename, folder, pid, title)

    @pyqtSlot(str, result=str)
    def copyImage(self, data_url):
        def go():
            import base64
            from PyQt6.QtGui import QGuiApplication, QImage
            raw = base64.b64decode(data_url.split(",", 1)[1])
            img = QImage.fromData(raw)
            QGuiApplication.clipboard().setImage(img)
            return {"w": img.width(), "h": img.height()}
        return self._ok(go)

    @pyqtSlot(result=str)
    def clipboard(self):
        def go():
            from PyQt6.QtCore import QBuffer, QByteArray, QIODevice
            from PyQt6.QtGui import QGuiApplication
            cb = QGuiApplication.clipboard()
            md = cb.mimeData()
            if md is not None and md.hasImage():
                img = cb.image()
                ba = QByteArray(); buf = QBuffer(ba); buf.open(QIODevice.OpenModeFlag.WriteOnly)
                img.save(buf, "PNG")
                import base64
                return {"type": "image", "src": "data:image/png;base64," + base64.b64encode(bytes(ba)).decode()}
            return {"type": "text", "text": cb.text() or ""}
        return self._ok(go)

    @pyqtSlot()
    def importScreen(self):
        """Off the GUI thread; the answer comes back on screenReady."""
        def run():
            try:
                self.screenReady.emit(ss.to_data_url(ss.grab_screen()))
            except Exception as exc:
                print(f"[Sketch] screen import failed: {exc}")
                self.screenReady.emit("")
        threading.Thread(target=run, daemon=True, name="sketch-screen").start()

    @pyqtSlot(str, str, result=str)
    def ask(self, question, source):
        """The page's Explain button: work on the page (or the screen) in the background."""
        def run():
            try:
                from actions.sketchlab import work
                work(question or "", source or "auto")
            except Exception as exc:
                request("status", text=f"Couldn't explain that: {exc}")
        threading.Thread(target=run, daemon=True, name="sketch-ask").start()
        return json.dumps({"ok": True})

    # ── the 3D view (plugins/cad3d.py, core/cad.py) ───────────────────────
    @staticmethod
    def _cad():
        """The plugin that owns the last model, as the voice tool has it loaded."""
        import sys
        return sys.modules.get("plugins.cad3d") or __import__("plugins.cad3d", fromlist=["cad3d"])

    def _later(self, fn) -> None:
        def run():
            try:
                fn()
            except Exception as exc:
                request("cad", do="failed", text=str(exc)[:200])
        threading.Thread(target=run, daemon=True, name="sketch-cad").start()

    @pyqtSlot(str, bool)
    def cadMake(self, text, change):
        c = self._cad()
        self._later(lambda: c.LAST.update(c.build_b123d(text, False, before=c.CAD.get("code", "") if change else "")))

    @pyqtSlot(str)
    def cadResize(self, values):
        self._later(lambda: self._cad().resize(json.loads(values)))

    @pyqtSlot()
    def cadDrawing(self):
        self._later(self._cad().drawing)

    @pyqtSlot()
    def cadLast(self):
        """The drawer opened: show the model that is already there, if any."""
        c = self._cad()
        if c.CAD.get("mesh"):
            c.show(c.CAD)

    @pyqtSlot()
    def cadFiles(self):
        import subprocess
        files = self._cad().CAD.get("files") or []
        if files:
            subprocess.Popen(["open", "-R", files[0]])


class SketchView(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        global _bus
        T.css(self, lambda: f"background: {T.C.BG};")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self._ready = False
        self._queue: list[str] = []
        self.store = ss.Store()
        self.bridge = Bridge(self.store, self)
        self.bridge.on_hello = self._on_hello
        self.bridge.grab_view = lambda: self._web.grab().toImage() if self._web else None
        # Built on first show or first command (see _ensure_web), not at launch.
        self._web = None
        self._lay = lay
        T.bus.changed.connect(self.apply_theme)
        _bus = _Bus(self)
        _bus.cmd.connect(self._send)
        _bus.snap.connect(self._snapshot)
        for m in _early:
            self._send(m)
        _early.clear()

    def _on_loaded(self, ok: bool) -> None:
        if not ok:
            print("[Sketch] page failed to load")

    def apply_theme(self) -> None:
        import theme
        t = theme.tokens()
        if self._web and self._ready:
            self._web.page().runJavaScript(theme.web_vars())
            self.bridge.command.emit(json.dumps({"op": "accent", "hex": t["PRI"]}))

    def _on_hello(self) -> None:
        """Only now is the page listening: loadFinished fires before the
        QWebChannel handshake, and a command sent in between is lost."""
        self._ready = True
        try:
            self.apply_theme()
        except Exception as exc:
            print(f"[Sketch] theme: {exc}")
        for m in self._queue:
            self.bridge.command.emit(m)
        self._queue.clear()

    def _ensure_web(self) -> None:
        if self._web is not None:
            return
        try:
            from PyQt6.QtGui import QColor
            from PyQt6.QtWebChannel import QWebChannel
            from PyQt6.QtWebEngineWidgets import QWebEngineView
            v = QWebEngineView(self)
            v.page().setBackgroundColor(QColor(T.C.BG))
            ch = QWebChannel(v.page())
            ch.registerObject("jarvis", self.bridge)
            v.page().setWebChannel(ch)
            self._channel = ch
            v.loadFinished.connect(self._on_loaded)
            watch(v, "Sketch Lab")
            v.setUrl(QUrl.fromLocalFile(str(_HTML)))
            self._lay.addWidget(v)
            self._web = v
        except Exception as exc:
            print(f"[Sketch] unavailable: {exc}")
            self._web = False

    def unload(self) -> None:
        """The panel closed or went to sleep. The page saved itself when it was hidden."""
        web, self._web, self._ready = self._web, None, False
        if web:
            self._lay.removeWidget(web)
            web.hide()
            web.deleteLater()

    linger = 700                                     # ms: the save that hideEvent asked for has to land

    def hideEvent(self, e):
        super().hideEvent(e)
        if self._web and self._ready:                # a stroke drawn in the past moment is not saved yet
            self._web.page().runJavaScript("typeof save === 'function' && save()")

    def closing(self) -> None:
        """This widget is about to be deleted: commands wait for the next one."""
        global _bus
        _bus = None

    def showEvent(self, e):
        super().showEvent(e)
        self._ensure_web()

    def _snapshot(self) -> None:
        """GUI thread: ask the page for its picture; the worker is waiting."""
        self._ensure_web()
        def done(raw):
            _snap_result["raw"] = raw
            _snap_event.set()
        if not self._web or not self._ready:
            done(None)
            return
        self._web.page().runJavaScript("window.snapshotPage ? snapshotPage() : null", done)

    def _send(self, msg: str) -> None:
        self._ensure_web()
        if not self._ready:
            self._queue.append(msg)
        else:
            self.bridge.command.emit(msg)
