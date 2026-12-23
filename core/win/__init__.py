"""Native Windows support, used only on Windows and safe to import anywhere.

Each module exposes plain functions and does nothing at import time beyond
defining them. `IS_WIN` is what callers branch on.
"""
from __future__ import annotations

import os
import sys

IS_WIN = sys.platform == "win32"


def program() -> str:
    """What to start for a window-less Jarvis: the installed app's own
    Jarvis.exe, else pythonw, else whatever runs this."""
    here = os.path.dirname(sys.executable)
    for name in ("Jarvis.exe", "pythonw.exe"):
        if os.path.exists(os.path.join(here, name)):
            return os.path.join(here, name)
    return sys.executable


def when_opened_again(show) -> None:
    """Call `show()` when Jarvis.exe is started while this one is running."""
    import ctypes
    import threading
    kernel32 = ctypes.WinDLL("kernel32")
    kernel32.CreateMutexW.restype = kernel32.CreateEventW.restype = ctypes.c_void_p
    kernel32.WaitForSingleObject.argtypes = (ctypes.c_void_p, ctypes.c_uint)
    kernel32.CreateMutexW(None, False, "Local\\JarvisMarkLII")        # held until this process ends
    event = kernel32.CreateEventW(None, False, False, "Local\\JarvisShow")

    def wait() -> None:
        while kernel32.WaitForSingleObject(event, 0xFFFFFFFF) == 0:
            show()
    if event:
        threading.Thread(target=wait, daemon=True, name="opened-again").start()


def log_path(fresh: bool = False) -> str:
    """Jarvis.log in the user's local app data. `fresh` keeps the last one as Jarvis.old.log."""
    folder = os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "Jarvis")
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, "Jarvis.log")
    if fresh and os.path.exists(path):
        try:
            os.replace(path, os.path.join(folder, "Jarvis.old.log"))
        except OSError:
            path = os.path.join(folder, f"Jarvis-{os.getpid()}.log")      # another Jarvis has it open
    return path


def relaunch(base) -> None:
    """Start Jarvis again two seconds from now, outliving this process."""
    import subprocess
    code = ("import subprocess,sys,time; time.sleep(2); "
            "subprocess.Popen([sys.argv[1], '-X', 'utf8', 'main.py'], cwd=sys.argv[2])")
    env = {k: v for k, v in os.environ.items() if k != "MARKLII_REEXEC"}
    subprocess.Popen([program(), "-c", code, program(), str(base)],
                     creationflags=0x00000008 | 0x00000200, env=env, close_fds=True)
