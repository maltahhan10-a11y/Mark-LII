"""What JARVIS was doing when it died, and a word about it at the next launch.

A Python error is caught and logged where it happens. A native one (Chromium
aborting, a bad pointer in a driver) ends the process with no chance to say
anything: the window just vanishes. This keeps a small file that says which
risky thing is running, removes it on a clean exit, and reads it at the next
start, so the cause is named instead of guessed. Native tracebacks for every
thread go to ~/Library/Logs/Jarvis-crash.log.
"""
from __future__ import annotations

import contextlib
import faulthandler
import json
import os
import signal
import sys
import threading
import time
from pathlib import Path

_LOGS = Path.home() / "Library" / "Logs" if sys.platform == "darwin" else Path.home() / ".jarvis"
STATE = _LOGS / "Jarvis-running.json"
TRACES = _LOGS / "Jarvis-crash.log"

last: dict | None = None                # how the previous run ended, when it ended badly
_stack: list[str] = []
_lock = threading.Lock()
_started = 0.0
_on = False                             # only the real app keeps the file: tools and tests import this too
_file = None                            # faulthandler needs it to stay open


def _alive(pid: int) -> bool:
    try:
        os.kill(int(pid), 0)
        return True
    except (OSError, ValueError):
        return False


def _before_boot(at: float) -> bool:
    """The Mac was restarted since: a power cut or an update, not a crash."""
    try:
        import psutil
        return at < psutil.boot_time()
    except Exception:
        return False


def _write() -> None:
    if not _on:
        return
    try:
        STATE.parent.mkdir(parents=True, exist_ok=True)
        tmp = STATE.with_suffix(".tmp")
        tmp.write_text(json.dumps({"pid": os.getpid(), "started": _started, "at": time.time(),
                                   "doing": _stack[0] if _stack else "", "now": _stack[-1] if _stack else ""}))
        tmp.replace(STATE)
    except OSError:
        pass


def start(handlers: bool = True) -> dict | None:
    """Call once at launch. Returns how the last run ended if it never said goodbye."""
    global last, _started, _file, _on
    last, _on = None, True
    try:
        prev = json.loads(STATE.read_text())
        if not _alive(prev.get("pid", 0)) and not _before_boot(float(prev.get("at") or 0)):
            last = prev
    except (OSError, ValueError):
        pass
    _started = time.time()
    if handlers:
        try:
            TRACES.parent.mkdir(parents=True, exist_ok=True)
            if TRACES.exists() and TRACES.stat().st_size > 2_000_000:
                TRACES.replace(TRACES.with_suffix(".log.1"))
            _file = open(TRACES, "a")
            faulthandler.enable(_file, all_threads=True)
            signal.signal(signal.SIGTERM, lambda *_a: (clean_exit(), os._exit(0)))     # asked to stop: not a crash
            if hasattr(signal, "SIGTRAP"):      # how Chromium and AppKit abort; not in faulthandler's own list
                faulthandler.register(signal.SIGTRAP, _file, all_threads=True, chain=True)
        except (OSError, ValueError, RuntimeError):
            pass
    _write()
    return last


@contextlib.contextmanager
def doing(what: str):
    """Mark a stretch of work that calls into other people's native code."""
    with _lock:
        _stack.append(what)
        _write()
    try:
        yield
    finally:
        with _lock:
            if what in _stack:
                _stack.remove(what)
            _write()


def clean_exit() -> None:
    """JARVIS is quitting on purpose."""
    global _on
    if not _on:
        return
    _on = False
    try:
        STATE.unlink()
    except OSError:
        pass


def explain(prev: dict | None) -> str:
    """One sentence for the user about the last unexpected end."""
    if not prev:
        return ""
    what = prev.get("now") or prev.get("doing")
    when = time.strftime("%H:%M on %a %d %b", time.localtime(prev.get("at") or time.time()))
    return (f"I closed unexpectedly at {when}" + (f" during {what}" if what else "")
            + ". The details are in Logs (Jarvis-crash.log).")
