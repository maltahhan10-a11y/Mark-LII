"""Native Windows support, used only on Windows and safe to import anywhere.

Each module exposes plain functions and does nothing at import time beyond
defining them. `IS_WIN` is what callers branch on.
"""
from __future__ import annotations

import os
import sys

IS_WIN = sys.platform == "win32"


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
    pyw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    code = ("import subprocess,sys,time; time.sleep(2); "
            "subprocess.Popen([sys.argv[1], '-X', 'utf8', 'main.py'], cwd=sys.argv[2])")
    env = {k: v for k, v in os.environ.items() if k != "MARKLII_REEXEC"}
    subprocess.Popen([pyw if os.path.exists(pyw) else sys.executable, "-c", code,
                      pyw if os.path.exists(pyw) else sys.executable, str(base)],
                     creationflags=0x00000008 | 0x00000200, env=env, close_fds=True)
