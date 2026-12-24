"""What JARVIS was doing when it died, and a word about it at the next launch.

A Python error is caught and logged where it happens. A native one (Chromium
aborting, a bad pointer in a driver) ends the process with no chance to say
anything: the window just vanishes. This keeps a small file that says which
risky thing is running, removes it on a clean exit, and reads it at the next
start, so the cause is named instead of guessed. Native tracebacks for every
thread go to ~/Library/Logs/Jarvis-crash.log.

catch() covers the other half. PyQt ends the whole app when a button's, a timer's
or a signal's Python code raises and nobody has installed sys.excepthook: one bad
import in one panel and JARVIS is gone (17 Dec 2026, the Results panel). With the
hook in, the error is written down, the user is told in a sentence, and everything
else keeps running.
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
import traceback
from collections import deque
from pathlib import Path

_LOGS = (Path.home() / "Library" / "Logs" if sys.platform == "darwin"
         else Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "Jarvis" if sys.platform == "win32" else Path.home() / ".jarvis")
STATE = _LOGS / "Jarvis-running.json"
TRACES = _LOGS / "Jarvis-crash.log"

last: dict | None = None                # how the previous run ended, when it ended badly
_stack: list[str] = []
_lock = threading.Lock()
_started = 0.0
_on = False                             # only the real app keeps the file: tools and tests import this too
_file = None                            # faulthandler needs it to stay open
errors: deque = deque(maxlen=50)        # what catch() stopped in this run: {"at", "where", "what", "times"}
on_error = None                         # fn(one sentence), from any thread; the hub sets it
_REPEAT_S = 60.0                        # the same error again within this is counted, not written out again


def _alive(pid: int) -> bool:
    if sys.platform == "win32":                      # os.kill(pid, 0) would end the process there
        import psutil
        return bool(pid) and psutil.pid_exists(int(pid))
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
        prev = json.loads(STATE.read_text(encoding="utf-8"))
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
            _file = open(TRACES, "a", encoding="utf-8")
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


# ── Python errors nobody caught ─────────────────────────────────────────────
def _where(tb) -> str:
    """The innermost of our own lines, like "hub_pages.py:437 in _show"."""
    ours = [f for f in traceback.extract_tb(tb) if "site-packages" not in f.filename and "/lib/python" not in f.filename.lower().replace("\\", "/")
            and "/runtime/lib/" not in f.filename.lower().replace("\\", "/")]
    f = ours[-1] if ours else None
    return f"{Path(f.filename).name}:{f.lineno} in {f.name}" if f else "an unknown place"


def caught(etype, exc, tb, doing_what: str = "") -> dict:
    """Write one stray error down, once. A paint that fails sixty times a second fills no disk."""
    where, what = _where(tb), f"{etype.__name__}: {exc}"
    now = time.time()
    for e in errors:
        if e["where"] == where and e["what"] == what and now - e["at"] < _REPEAT_S:
            e["times"] += 1
            return e
    e = {"at": now, "where": where, "what": what, "times": 1}
    errors.append(e)
    text = (f"\n=== {time.strftime('%Y-%m-%d %H:%M:%S')} caught in {where}{f' ({doing_what})' if doing_what else ''}; JARVIS kept running ===\n"
            + "".join(traceback.format_exception(etype, exc, tb)))
    try:
        print(text, file=sys.stderr, flush=True)
    except (OSError, ValueError, AttributeError):
        pass
    if _on:
        try:
            with open(TRACES, "a", encoding="utf-8") as f:
                f.write(text)
        except OSError:
            pass
    tell = on_error
    if tell is not None:
        try:
            tell(f"Something went wrong{f' {doing_what}' if doing_what else ''} and I carried on. {what[:140]}")
        except Exception:
            pass                                 # telling must never be the thing that breaks
    return e


def note(text: str) -> None:
    """One line for the crash log and the run log: something died and was dealt with."""
    print(f"[JARVIS] {text}", flush=True)
    if _on:
        try:
            with open(TRACES, "a", encoding="utf-8") as f:
                f.write(f"\n=== {time.strftime('%Y-%m-%d %H:%M:%S')} {text} ===\n")
        except OSError:
            pass


def catch() -> None:
    """Install it for the main thread, every other thread, and objects that fail while being deleted."""
    def hook(etype, exc, tb):
        if issubclass(etype, KeyboardInterrupt):
            return sys.__excepthook__(etype, exc, tb)
        caught(etype, exc, tb)

    def in_thread(a):
        if a.exc_type is not SystemExit:
            caught(a.exc_type, a.exc_value, a.exc_traceback, f"in the background ({a.thread.name})" if a.thread else "in the background")
    sys.excepthook = hook
    threading.excepthook = in_thread


def qt_messages() -> None:
    """Qt's own last words before it aborts ("QThread: Destroyed while thread is still running")
    go to the crash log too; everything else stays where it was."""
    try:
        from PyQt6.QtCore import QtMsgType, qInstallMessageHandler
    except ImportError:
        return

    def say(kind, ctx, text):
        if kind in (QtMsgType.QtFatalMsg, QtMsgType.QtCriticalMsg) and _on:
            try:
                with open(TRACES, "a", encoding="utf-8") as f:
                    f.write(f"\n=== {time.strftime('%Y-%m-%d %H:%M:%S')} Qt {'stopped JARVIS' if kind == QtMsgType.QtFatalMsg else 'warned'}: {text} ===\n")
            except OSError:
                pass
        try:
            print(text, file=sys.stderr, flush=True)
        except (OSError, ValueError, AttributeError):
            pass
    qInstallMessageHandler(say)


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
