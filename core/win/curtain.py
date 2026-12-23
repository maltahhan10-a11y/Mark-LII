"""The guardian's lock screen on Windows.

Windows lets nobody but the person at the keyboard past its own lock screen,
so a phone could never open it again. The guardian therefore draws its own: a
full-screen curtain on every monitor that Face ID or the owner's phone can
lift. It runs as a separate process and the two watch each other:

    curtain closed or killed   -> the guardian locks Windows itself
    Jarvis closed or killed    -> the curtain sees its pipe close and locks Windows
    any other window in front  -> the curtain locks Windows

So every way around it ends at the real Windows lock screen. Ctrl+Alt+Del
belongs to Windows and still works, on purpose: nobody can be trapped here.

Protocol, one line each way: the parent writes "say <text>" or "open"; the
curtain prints "ready", "face" or "windows".
"""
from __future__ import annotations

import ctypes
import subprocess
import sys
import threading
from ctypes import wintypes
from pathlib import Path
from typing import Callable

from core.win import IS_WIN

BASE_DIR = Path(__file__).resolve().parent.parent.parent
# Windows' own sign-in dialogs may appear over the curtain.
_ALLOWED = {"credentialuibroker.exe", "consent.exe", "logonui.exe", "lockapp.exe"}


# ── the parent's side ───────────────────────────────────────────────────────

class Curtain:
    def __init__(self, on_face: Callable[[], None], on_broken: Callable[[str], None]):
        self.on_face, self.on_broken = on_face, on_broken
        self._proc: subprocess.Popen | None = None
        self._opening = False

    @property
    def up(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def close_over(self, message: str, timeout: float = 12.0) -> bool:
        """Draw the curtain. False if it did not come up."""
        ready = threading.Event()
        self._opening = False
        self._proc = subprocess.Popen(
            [sys.executable, "-m", "core.win.curtain"], cwd=str(BASE_DIR), stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, text=True, encoding="utf-8", bufsize=1)
        threading.Thread(target=self._listen, args=(self._proc, ready), daemon=True, name="curtain").start()
        if not ready.wait(timeout) or not self.up:
            self.lift()
            return False
        self.say(message)
        return True

    def _listen(self, proc, ready: threading.Event) -> None:
        why = "the lock window was closed"
        for line in proc.stdout:
            word = line.strip()
            if word == "ready":
                ready.set()
            elif word == "face":
                threading.Thread(target=self.on_face, daemon=True, name="curtain-face").start()
            elif word == "windows":
                why = "Windows sign-in was chosen"
        proc.wait()
        if ready.is_set() and not self._opening:
            self.on_broken(why)

    def _write(self, line: str) -> None:
        try:
            self._proc.stdin.write(" ".join(line.split()) + "\n")
            self._proc.stdin.flush()
        except Exception:
            pass

    def say(self, text: str) -> None:
        if self.up:
            self._write("say " + text)

    def lift(self) -> None:
        self._opening = True
        if self._proc is None:
            return
        self._write("open")
        try:
            self._proc.wait(3)
        except subprocess.TimeoutExpired:
            self._proc.kill()


# ── the curtain process ─────────────────────────────────────────────────────

def blocked_key(vk: int, alt: bool, ctrl: bool) -> bool:
    """Keys that would leave the curtain: Win, Alt+Tab, Alt+Esc, Ctrl+Esc, Alt+F4."""
    return (vk in (0x5B, 0x5C, 0x5D) or (alt and vk in (0x09, 0x1B, 0x73, 0x20))
            or (ctrl and vk == 0x1B))


class _KeyHook:
    """Low-level keyboard hook, on its own thread with its own message loop."""

    class _KBD(ctypes.Structure):
        _fields_ = [("vk", wintypes.DWORD), ("scan", wintypes.DWORD), ("flags", wintypes.DWORD),
                    ("time", wintypes.DWORD), ("extra", ctypes.c_size_t)]

    def start(self) -> None:
        threading.Thread(target=self._run, daemon=True, name="curtain-keys").start()

    def _run(self) -> None:
        user32, kernel32 = ctypes.WinDLL("user32"), ctypes.WinDLL("kernel32")
        proto = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)
        user32.SetWindowsHookExW.argtypes = (ctypes.c_int, proto, wintypes.HINSTANCE, wintypes.DWORD)
        user32.SetWindowsHookExW.restype = wintypes.HHOOK
        user32.CallNextHookEx.argtypes = (wintypes.HHOOK, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)
        user32.CallNextHookEx.restype = ctypes.c_ssize_t
        user32.GetAsyncKeyState.restype = ctypes.c_short
        kernel32.GetModuleHandleW.restype = wintypes.HMODULE
        kernel32.GetModuleHandleW.argtypes = (wintypes.LPCWSTR,)

        def on_key(code, wparam, lparam):
            if code == 0:
                k = ctypes.cast(lparam, ctypes.POINTER(self._KBD)).contents
                ctrl = bool(user32.GetAsyncKeyState(0x11) & 0x8000)
                if blocked_key(k.vk, bool(k.flags & 0x20), ctrl):
                    return 1
            return user32.CallNextHookEx(None, code, wparam, lparam)
        self._proc = proto(on_key)
        user32.SetWindowsHookExW(13, self._proc, kernel32.GetModuleHandleW(None), 0)
        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            pass


def _palette() -> dict:
    """The interface's own colours, following the accent chosen in Settings."""
    import theme
    try:
        from core import models
        conf = models.config()
        theme.configure(str(conf.get("theme") or "dark"), conf.get("ui_color") or "")
    except Exception:
        pass
    tokens = theme.tokens()
    return {k: tokens[k] for k in ("BG", "PANEL", "BORDER_B", "PRI", "PRI_DIM", "TEXT", "TEXT_MED", "WHITE")}


def build_window(colours: dict, name: str, on_face, on_windows):
    """One monitor's worth of curtain."""
    from PyQt6.QtCore import QDateTime, QLocale, Qt, QTimer
    from PyQt6.QtGui import QColor, QPainter, QPen
    from PyQt6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

    class Window(QWidget):
        def __init__(self):
            super().__init__(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
                             | Qt.WindowType.Tool)
            self.leaving = False
            self.setWindowTitle(f"{name} is locked")
            self.setStyleSheet(f"""
                QLabel {{ color: {colours['TEXT']}; background: transparent; }}
                QPushButton {{ color: {colours['WHITE']}; background: {colours['PANEL']};
                    border: 1px solid {colours['BORDER_B']}; border-radius: 10px; padding: 12px 22px;
                    font-size: 15px; }}
                QPushButton:hover {{ border-color: {colours['PRI']}; }}
                QPushButton:focus {{ border: 2px solid {colours['PRI']}; }}
                QPushButton:disabled {{ color: {colours['PRI_DIM']}; }}""")
            self.clock = QLabel(alignment=Qt.AlignmentFlag.AlignCenter)
            self.clock.setStyleSheet(f"font-size: 76px; font-weight: 300; color: {colours['WHITE']};")
            title = QLabel(f"{name} is locked", alignment=Qt.AlignmentFlag.AlignCenter)
            title.setStyleSheet("font-size: 22px;")
            self.message = QLabel(alignment=Qt.AlignmentFlag.AlignCenter, wordWrap=True)
            self.message.setStyleSheet(f"font-size: 16px; color: {colours['TEXT']};")
            self.message.setMinimumHeight(56)
            self.message.setMaximumWidth(560)
            self.face = QPushButton("Unlock with Face ID")
            self.face.setAccessibleDescription("Checks your face with the camera or Windows Hello")
            self.windows = QPushButton("Use Windows sign-in")
            self.face.clicked.connect(on_face)
            self.windows.clicked.connect(on_windows)
            row = QHBoxLayout()
            row.setSpacing(14)
            row.addStretch(); row.addWidget(self.face); row.addWidget(self.windows); row.addStretch()
            col = QVBoxLayout(self)
            col.setSpacing(14)
            col.addStretch(3)
            col.addWidget(self.clock)
            col.addWidget(title)
            col.addWidget(self.message, alignment=Qt.AlignmentFlag.AlignHCenter)
            col.addSpacing(10)
            col.addLayout(row)
            col.addStretch(4)
            self._tick = QTimer(self, timeout=self._show_time)
            self._tick.start(1000)
            self._show_time()

        def _show_time(self):
            self.clock.setText(QLocale().toString(QDateTime.currentDateTime().time(),
                                                  QLocale.FormatType.ShortFormat))

        def paintEvent(self, _e):
            p = QPainter(self)
            p.fillRect(self.rect(), QColor(colours["BG"]))
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            ring = QColor(colours["PRI"])
            r = min(self.width(), self.height()) * 0.46
            for scale, alpha in ((1.0, 22), (0.86, 14)):
                ring.setAlpha(alpha)
                p.setPen(QPen(ring, 2))
                p.drawEllipse(self.rect().center(), int(r * scale), int(r * scale))

        def closeEvent(self, e):
            if not self.leaving:
                e.ignore()
    return Window()


def main() -> int:
    from PyQt6.QtCore import QObject, QTimer, pyqtSignal
    from PyQt6.QtGui import QGuiApplication
    from PyQt6.QtWidgets import QApplication

    from core import models
    from core.win import system, windows

    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    name = str(models.config().get("assistant_name") or "").strip() or "JARVIS"
    colours, shown = _palette(), {}
    state = {"text": "", "strays": 0}

    def out(word: str) -> None:
        print(word, flush=True)

    def leave(lock: bool) -> None:
        if lock:
            system.lock_workstation()
        for w in shown.values():
            w.leaving = True
        app.exit(0)

    def use_windows() -> None:
        out("windows")
        leave(True)

    def use_face() -> None:
        for w in shown.values():
            w.face.setEnabled(False)
        QTimer.singleShot(4000, lambda: [w.face.setEnabled(True) for w in shown.values()])
        out("face")

    def cover() -> None:
        """One window per monitor, also for a monitor plugged in later."""
        screens = QGuiApplication.screens()
        for s in screens:
            if s not in shown:
                w = build_window(colours, name, use_face, use_windows)
                w.message.setText(state["text"])
                shown[s] = w
            if shown[s].geometry() != s.geometry():
                shown[s].setGeometry(s.geometry())
            if not shown[s].isVisible():
                shown[s].show()
        for s in [s for s in shown if s not in screens]:
            gone = shown.pop(s)
            gone.leaving = True
            gone.close()

    def guard() -> None:
        cover()
        mine = {int(w.winId()) for w in shown.values()}
        front = windows.foreground()
        if front is None or front.hwnd in mine:
            state["strays"] = 0
            return
        exe = Path(windows.exe_of(front.pid)).name.lower()
        if exe in _ALLOWED or system.is_locked():
            return
        # Two chances to take the front back, for a notification or a program
        # that was still starting. Then Windows does the locking.
        state["strays"] += 1
        if state["strays"] > 3:
            leave(True)
            return
        first = next(iter(shown.values()))
        first.raise_()
        windows.focus(int(first.winId()))

    class Pipe(QObject):
        line = pyqtSignal(str)
        closed = pyqtSignal()
    pipe = Pipe()

    def on_line(text: str) -> None:
        if text == "open":
            leave(False)
        elif text.startswith("say "):
            state["text"] = text[4:]
            for w in shown.values():
                w.message.setText(state["text"])

    def read() -> None:
        for line in sys.stdin:
            pipe.line.emit(line.strip())
        pipe.closed.emit()
    pipe.line.connect(on_line)
    pipe.closed.connect(lambda: leave(True))         # Jarvis is gone

    cover()
    keys = _KeyHook()
    keys.start()
    first = next(iter(shown.values()))
    first.activateWindow()
    first.face.setFocus()
    windows.focus(int(first.winId()))
    timer = QTimer(timeout=guard)
    timer.start(200)
    threading.Thread(target=read, daemon=True, name="curtain-pipe").start()
    out("ready")
    return app.exec()


if __name__ == "__main__" and IS_WIN:
    if hasattr(sys.stdin, "reconfigure"):
        sys.stdin.reconfigure(encoding="utf-8")
        sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
