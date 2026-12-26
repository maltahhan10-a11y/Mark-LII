"""Windows' side of core/desk.py: the few calls the hand makes on the desktop."""
from __future__ import annotations

import os
import time

from core.win import arrange, windows
from core.win import input as keys


class Driver:
    def __init__(self):
        self._screens, self._at = [], -1e9
        self._admin: dict[int, bool] = {}

    # the mouse and the keyboard
    where = staticmethod(keys.position)
    pointer = staticmethod(keys.pointer)
    button = staticmethod(keys.button)
    wheel = staticmethod(keys.wheel)
    hold = staticmethod(keys.keys)

    def tap(self, *names) -> None:
        keys.keys(names, True)
        keys.keys(names, False)

    # windows
    rect = staticmethod(arrange.rect)
    edges = staticmethod(arrange.edges)
    put = staticmethod(arrange.put)
    maximised = staticmethod(arrange.maximised)
    maximise = staticmethod(arrange.maximise)
    minimise = staticmethod(arrange.minimise)
    restore = staticmethod(arrange.restore)
    alive = staticmethod(arrange.alive)
    sizable = staticmethod(arrange.sizable)
    remember = staticmethod(arrange.remember)

    def screens(self) -> list[dict]:
        now = time.monotonic()
        if now - self._at > 1:                       # asked many times a second while a window flies
            self._screens, self._at = arrange.monitors(), now
        return self._screens

    def under(self, x: int, y: int) -> int | None:
        w = arrange.under(x, y)
        return w.hwnd if w is not None else None

    def front(self) -> int | None:
        w = arrange.front()
        return w.hwnd if w is not None else None

    def open_windows(self) -> list[int]:
        return [w.hwnd for w in arrange.all_open()]

    on_top = staticmethod(arrange.on_top)
    to_back = staticmethod(arrange.to_back)
    ask_close = staticmethod(windows.close)
    go_back = staticmethod(arrange.go_back)
    opacity = staticmethod(arrange.opacity)
    set_opacity = staticmethod(arrange.set_opacity)

    def tab(self, hwnd: int) -> tuple[int, int, int, int] | None:
        """Where the open tab's handle is, in a browser, Explorer, Notepad or Terminal."""
        from core.win import uia
        return uia.open_tab(hwnd)

    def focus(self, hwnd: int) -> None:
        windows.focus(hwnd)

    def out_of_reach(self, x: int, y: int) -> bool:
        """Does the window here run as administrator while Jarvis does not? Windows then drops the click silently."""
        w = windows.at(x, y)
        if w is None or w.pid == os.getpid():
            return False
        if w.pid not in self._admin:
            self._admin[w.pid] = windows._elevated(w.pid) and not windows._elevated(os.getpid())
        return self._admin[w.pid]
