"""Press Escape twice to stop whatever JARVIS is doing on the screen.

Active only while a screen task runs: a listen-only tap on key presses, which
sees Escape and nothing else it reports. Needs the same Input Monitoring grant
as JARVIS's hotkeys; without it start() returns None and the other ways to stop
(moving the mouse, saying stop, the STOP button) still work.
"""
from __future__ import annotations

import sys
import threading
import time

KEY_ESCAPE = 53


class DoublePress:
    """True on the second press that comes within `window` seconds of the first."""

    def __init__(self, window: float = 0.6, clock=time.monotonic):
        self.window, self._clock, self._last = window, clock, None

    def press(self) -> bool:
        now = self._clock()
        if self._last is not None and now - self._last <= self.window:
            self._last = None
            return True
        self._last = now
        return False


def start(on_double, window: float = 0.6):
    """Begin listening; returns a stop() function, or None when macOS will not allow it."""
    if sys.platform != "darwin":
        return None
    try:
        import Quartz
    except Exception:
        return None
    dp, halt, ready = DoublePress(window), threading.Event(), threading.Event()
    state = {"ok": False}

    def callback(proxy, etype, event, refcon):
        try:
            if etype == Quartz.kCGEventKeyDown and \
                    int(Quartz.CGEventGetIntegerValueField(event, Quartz.kCGKeyboardEventKeycode)) == KEY_ESCAPE and \
                    not Quartz.CGEventGetIntegerValueField(event, Quartz.kCGKeyboardEventAutorepeat) and dp.press():
                on_double()
        except Exception:
            pass
        return event

    def run():
        tap = Quartz.CGEventTapCreate(Quartz.kCGSessionEventTap, Quartz.kCGHeadInsertEventTap,
                                      Quartz.kCGEventTapOptionListenOnly, Quartz.CGEventMaskBit(Quartz.kCGEventKeyDown),
                                      callback, None)
        if tap is None:
            ready.set()
            return
        src = Quartz.CFMachPortCreateRunLoopSource(None, tap, 0)
        loop = Quartz.CFRunLoopGetCurrent()
        Quartz.CFRunLoopAddSource(loop, src, Quartz.kCFRunLoopCommonModes)
        Quartz.CGEventTapEnable(tap, True)
        state["ok"] = True
        ready.set()
        while not halt.is_set():
            Quartz.CFRunLoopRunInMode(Quartz.kCFRunLoopDefaultMode, 0.25, False)
        Quartz.CGEventTapEnable(tap, False)
        Quartz.CFRunLoopRemoveSource(loop, src, Quartz.kCFRunLoopCommonModes)

    threading.Thread(target=run, daemon=True, name="escape-stop").start()
    ready.wait(2.0)
    return halt.set if state["ok"] else None
