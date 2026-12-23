"""Letting the voice model watch the screen while the user works.

A look is sent only when the picture has changed, at most once a second (the
Live API takes no more), so a still screen costs nothing. It is off until the
user asks, says so on the orb's log, and ends by itself after a while.
"""
from __future__ import annotations

import threading
import time

EVERY_S = 1.0
CHANGED = 0.004                                      # share of the picture; a blinking caret is less
FOR_S = 20 * 60


class ScreenShare:
    def __init__(self, send, may_send=lambda: True, ended=None, minutes: float = FOR_S / 60):
        """`send(jpeg)` hands a frame on; `may_send()` is False while the PC is
        locked or guarded; `ended(reason)` is called when it stops by itself."""
        self._send, self._may, self._ended = send, may_send, ended
        self._until = time.monotonic() + minutes * 60
        self._stop = threading.Event()
        self.frames = 0
        self._thread = threading.Thread(target=self._run, daemon=True, name="screen-share")

    def start(self) -> "ScreenShare":
        self._thread.start()
        return self

    @property
    def running(self) -> bool:
        return self._thread.is_alive() and not self._stop.is_set()

    def stop(self) -> None:
        self._stop.set()

    def _run(self) -> None:
        from actions.screen_agent import _moved
        from actions.screen_processor import _capture_screen, thumbnail, watched_area
        last, failed = None, 0
        while not self._stop.wait(EVERY_S):
            if time.monotonic() > self._until:
                self._stop.set()
                if self._ended:
                    self._ended("time")
                return
            if not self._may():
                last = None
                continue
            try:
                now = thumbnail(watched_area())
                if last is not None and _moved(last, now) < CHANGED:
                    continue
                data, _mime = _capture_screen()
                if self._stop.is_set():
                    return
                self._send(data)
                last, failed = now, 0
                self.frames += 1
            except Exception as exc:
                failed += 1
                if failed == 5:
                    print(f"[ScreenShare] stopped: {exc}")
                    self._stop.set()
                    if self._ended:
                        self._ended("error")
                    return
