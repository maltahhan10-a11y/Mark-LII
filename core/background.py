"""Work that should happen, but not while the user is waiting or watching.

when_quiet() runs a job on its own thread once the start-up sequence is over,
at a priority that keeps it off the cores the interface and the audio use.
Jobs that need a lot of memory say so: on a 16 GB Mac that is already
swapping, loading a 4B model early costs more than it saves, so the job waits
until there is room. Anything that truly needs the model loads it on demand.
"""
from __future__ import annotations

import sys
import threading
import time

_UTILITY = 0x11                     # QOS_CLASS_UTILITY, from <sys/qos.h>


def low_priority() -> None:
    """Drop the calling thread to utility priority (macOS), or below normal (Windows)."""
    if sys.platform == "win32":
        import ctypes
        k = ctypes.WinDLL("kernel32")
        k.GetCurrentThread.restype = ctypes.c_void_p
        k.SetThreadPriority(ctypes.c_void_p(k.GetCurrentThread()), -1)
        return
    if sys.platform != "darwin":
        return
    try:
        import ctypes
        ctypes.CDLL(None).pthread_set_qos_class_self_np(_UTILITY, 0)
    except Exception:
        pass


def free_gb() -> float:
    try:
        import psutil
        return psutil.virtual_memory().available / 1e9
    except Exception:
        return float("inf")


def when_quiet(fn, *, name: str, delay: float = 0.0, need_gb: float = 0.0,
               retry_s: float = 60.0, log=print) -> threading.Thread:
    """fn() after start-up, `delay` seconds later, once `need_gb` is free."""
    def run():
        from core import boot
        low_priority()
        boot.wait_done()
        time.sleep(delay)
        told = False
        while need_gb and free_gb() < need_gb:
            if not told:
                told = True
                log(f"[{name}] waiting: {free_gb():.1f} GB of memory free, wants {need_gb:.1f} GB")
            time.sleep(retry_s)
        fn()
    t = threading.Thread(target=run, daemon=True, name=name)
    t.start()
    return t
