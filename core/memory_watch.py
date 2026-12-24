"""Gives memory back before the computer has to swap.

macOS says how tight memory is: 1 green, 2 yellow, 4 red, the same reading as
Activity Monitor's graph. When it leaves green, whatever can be loaded again
later is let go, biggest first, and JARVIS himself keeps working. Face
recognition also goes after two minutes without use, whatever the pressure.
"""
from __future__ import annotations

import ctypes
import sys
import threading
import time

EVERY_S, REST_S, FACE_IDLE_S = 5.0, 60.0, 120.0
NAMES = {1: "green", 2: "yellow", 4: "red"}


def _windows_pressure() -> int:
    """Windows has no such gauge, but what is free in memory and in the page file says the same."""
    import psutil
    left = psutil.virtual_memory().available / 1e9
    return 4 if left < 1.0 else 2 if left < 2.0 else 1


def pressure() -> int:
    if sys.platform == "win32":
        return _windows_pressure()
    if sys.platform != "darwin":
        return 1
    v, n = ctypes.c_int(0), ctypes.c_size_t(4)
    ok = ctypes.CDLL(None).sysctlbyname(b"kern.memorystatus_vm_pressure_level", ctypes.byref(v), ctypes.byref(n), None, 0)
    return v.value if ok == 0 and v.value in NAMES else 1


def _loaded(name: str):
    return sys.modules.get(name)                     # never import something just to unload it


def free_gemma() -> bool:
    m = _loaded("core.commands.picker")
    g = m and m._made.get("gemma")
    if not g or g._m is None:
        return False
    g.unload()
    return True


def free_brain() -> bool:
    """Windows: the command model's server. The next question starts it again in a few seconds."""
    m = _loaded("core.native")
    p = m and sys.platform == "win32" and m._parts.get("brain")
    if not p or not p.running or p.busy:             # never in the middle of an answer
        return False
    if WATCH.level < 4:                              # not tight enough to make the next question wait for a reload
        p.trim()
        return False
    p.stop()
    return True


def free_whisper() -> bool:
    m = _loaded("core.voice.ears")
    if not m or m._whisper is None:
        return False
    m.free_whisper()
    return True


def free_router() -> bool:
    """The old 4B router, if a typed command or a lost connection loaded it."""
    m = _loaded("brain.local_brain")
    b = m and m._brain
    if not b or b._model is None:
        return False
    with b._lock:
        b._model = b._tok = b._fast = b._base_cache = None
    import gc
    gc.collect()
    mx = _loaded("mlx.core")
    if mx:
        mx.clear_cache()
    return True


def free_faces() -> bool:
    m = _loaded("actions.face_id")
    if not m or m._engine is None:
        return False
    m._engine = None
    return True


class Watch:
    def __init__(self, log=print, read=pressure, clock=time.monotonic):
        self._log, self._read, self._clock = log, read, clock
        self.extra: list[tuple[str, object]] = []    # (name, free() -> bool): the hub adds its sleeping panels
        self.level = 1
        self._acted = -1e9

    def step(self) -> list[str]:
        """One look. Returns what was let go."""
        self.level = self._read()
        m = _loaded("actions.face_id")
        if m and m._engine is not None and self._clock() - getattr(m, "_used_at", 0.0) > FACE_IDLE_S:
            free_faces()
        if self.level == 1 or self._clock() - self._acted < REST_S:
            return []
        self._acted = self._clock()
        gone = []
        for name, free in (("Gemma", free_gemma), ("the command model", free_brain), ("the old command model", free_router), ("Whisper", free_whisper), ("face recognition", free_faces), *self.extra):
            try:
                if free():
                    gone.append(name)
            except Exception as exc:
                print(f"[Memory] {name}: {exc}")
        if gone:
            self._log(f"SYS: Memory is {NAMES[self.level]}, so I let go of {', '.join(gone)}.")
        return gone

    def start(self) -> None:
        def run():
            from core.background import low_priority
            low_priority()
            while True:
                time.sleep(EVERY_S)
                self.step()
        threading.Thread(target=run, daemon=True, name="memory-watch").start()


WATCH = Watch()
