"""The start-up screen, run beside JARVIS instead of inside it.

Launching JARVIS means two seconds of imports and interface building, then
hand tracking, plugins and the voice link all at once. The boot sequence used
to be painted by the same thread that did that work, so it appeared four
seconds in and then froze (measured 2026-12-15: 14 fps, one 1.4 s stop).

Now main.py starts a small helper process (core/boot_screen.py) before it
imports anything heavy. The helper draws with Core Animation, so nothing this
process does can make it stutter, and it only knows what it is told: each
line of the systems check is lit by step() when that part is really up, and
the finale says what is true. Every function here is safe to call at any time,
from any thread, with or without a helper running.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
SCREEN = BASE / "core" / "boot_screen.py"
LIMIT_S = 12.0                  # whatever is still loading by then loads without an audience
STEPS = ("interface", "plugins", "memory", "tracking", "voice")      # the order they are listed in
NEEDED = frozenset(STEPS)

_lock = threading.Lock()
_proc: subprocess.Popen | None = None
_state: dict[str, str] = {}
_done = threading.Event()       # the sequence is over (or never ran)
_done.set()
_landed: list = []              # callbacks for the moment the finale lands
_t0 = 0.0


def wanted(cfg: dict, settings: dict | None = None) -> bool:
    """Same switches as before: the plugin's own toggle, and "startup"."""
    if not cfg.get("gemini_api_key"):
        return False                                    # first run: the setup window is the show
    if not (cfg.get("plugins_enabled") or {}).get("boot_cinematic", True):
        return False
    return bool((settings or {}).get("startup", True))


def _read(path: Path) -> dict:
    try:
        out = json.loads(path.read_text(encoding="utf-8"))
        return out if isinstance(out, dict) else {}
    except (OSError, ValueError):
        return {}


def launch(argv: list[str] | None = None) -> bool:
    """Put the boot screen up. Returns at once; False when there is none."""
    global _proc, _t0
    if sys.platform != "darwin" or os.environ.get("JARVIS_NO_BOOT"):
        return False
    cfg = _read(BASE / "config" / "api_keys.json")
    settings = _read(BASE / "config" / "plugins" / "boot_cinematic" / "settings.json")
    if not wanted(cfg, settings):
        return False
    from core import look as _look
    look = {"accent": _look.glow(_look.accent(cfg), cfg.get("hud_style") or "exploded"), "orb_pos": cfg.get("orb_pos"), "light": cfg.get("ui_theme") == "paper",
            "orb_scale": cfg.get("orb_scale", 1.0), "sound": bool(settings.get("sound", True))}
    env = {**os.environ, "PYTHONUNBUFFERED": "1"}
    try:
        with _lock:
            if _proc is not None:
                return True
            _proc = subprocess.Popen(argv or [sys.executable, "-E", "-s", str(SCREEN), json.dumps(look)],
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE, env=env, cwd=str(BASE))
            _done.clear()
            _t0 = time.monotonic()
    except OSError as exc:
        print(f"[Boot] no start-up screen: {exc}")
        return False
    threading.Thread(target=_listen, daemon=True, name="boot-listen").start()
    threading.Thread(target=_deadline, daemon=True, name="boot-deadline").start()
    return True


def launched() -> bool:
    """Was there a boot screen at all this run (even if it is over now)?"""
    return _proc is not None


def running() -> bool:
    return not _done.is_set()


def _send(msg: dict) -> None:
    with _lock:
        p = _proc
        if p is None or p.stdin is None or _done.is_set():
            return
        try:
            p.stdin.write((json.dumps(msg) + "\n").encode())
            p.stdin.flush()
        except (OSError, ValueError):
            pass                                        # the helper went away; _listen notices


def step(name: str, state: str = "ok", detail: str = "") -> None:
    """One part of JARVIS came up ("ok"), is switched off ("off") or failed
    ("fail"). The last word on each part wins until the finale."""
    if name not in NEEDED or not running():
        return
    _state[name] = state
    _send({"step": name, "state": state, "detail": str(detail)[:28]})
    if NEEDED <= set(_state):
        _finish()


def orb_at(x: float, y: float, r: float) -> None:
    """Where the orb really is (top-left screen points): the rings move to it if they were drawn elsewhere."""
    _send({"orb": [round(x, 1), round(y, 1), round(r, 1)]})


def on_landed(fn) -> None:
    """Call fn() when the finale lands -- or now, if there is no show."""
    if running():
        _landed.append(fn)
    else:
        fn()


def wait_done(timeout: float = LIMIT_S + 6) -> bool:
    """Block a worker until the sequence is over. For work that can wait."""
    return _done.wait(timeout)


_finished = threading.Event()


def _finish() -> None:
    if _finished.is_set():
        return
    _finished.set()
    _send({"finale": headline(_state)})


def headline(state: dict[str, str]) -> str:
    """What the finale may claim, given what actually happened."""
    if state.get("voice") == "fail":
        return "Voice offline"
    late = [s for s in STEPS if s not in state]
    if state.get("voice") is None:
        return "Voice still connecting"
    if late or "fail" in state.values():
        return "JARVIS online"
    return "All systems online"


def _deadline() -> None:
    time.sleep(LIMIT_S)
    if running():
        _finish()


def _listen() -> None:
    p = _proc
    try:
        for raw in p.stdout:
            if raw.strip() == b"landed":
                _run_landed()
    except (OSError, ValueError):
        pass
    try:
        p.wait(timeout=5)
    except subprocess.TimeoutExpired:
        p.kill()
    _done.set()
    _run_landed()                                       # it died early: nothing may wait forever


def _run_landed() -> None:
    while _landed:
        fn = _landed.pop(0)
        try:
            fn()
        except Exception as exc:
            print(f"[Boot] {exc}")
