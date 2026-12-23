"""The part of pyautogui this app uses, on core.win.input.

core/lazy_import.py registers this module under the name "pyautogui" on
Windows, so every existing `pyautogui.click(...)` runs on SendInput: no pause
after each call, any language typed as it is, and every monitor reachable.
"""
from __future__ import annotations

import time

from core.win import input as _in

FAILSAFE = True                                      # always on here; kept because callers set it
PAUSE = 0.0
FailSafeException = _in.FailSafe


def position():
    return _in.position()


def size():
    return _in.primary_size()


def moveTo(x, y, duration: float = 0.0, **_kw):
    _in.move(x, y)


def click(x=None, y=None, clicks: int = 1, interval: float = 0.0, button: str = "left", **_kw):
    _in.click(x, y, button if button in ("left", "right", "middle") else "left", clicks)


def doubleClick(x=None, y=None, **_kw):
    _in.click(x, y, "left", 2)


def rightClick(x=None, y=None, **_kw):
    _in.click(x, y, "right")


def dragTo(x, y, duration: float = 0.25, button: str = "left", **_kw):
    x0, y0 = _in.position()
    _in.drag(x0, y0, x, y, max(0.1, duration), button)


def scroll(clicks, x=None, y=None, **_kw):
    """Whole wheel notches, at least one. pyautogui passes the raw number on
    Windows, where 120 is one notch, so a "scroll 3" there did nothing."""
    if x is not None and y is not None:
        _in.move(x, y)
    _in.scroll("up" if clicks > 0 else "down", _notches(clicks))


def hscroll(clicks, **_kw):
    _in.scroll("right" if clicks > 0 else "left", _notches(clicks))


def _notches(n) -> int:
    n = abs(int(n))
    return max(1, round(n / 120) if n >= 120 else n)


def press(keys, presses: int = 1, interval: float = 0.0, **_kw):
    for _ in range(max(1, presses)):
        for k in ([keys] if isinstance(keys, str) else keys):
            _in.press(k)
        if interval:
            time.sleep(interval)


def hotkey(*keys, **_kw):
    _in.hotkey(*(keys[0] if len(keys) == 1 and not isinstance(keys[0], str) else keys))


def write(text, interval: float = 0.0, **_kw):
    _in.type_text(str(text))


typewrite = write


def keyDown(key, **_kw):
    _in._send([_in._key(_in.key_code(key))])


def keyUp(key, **_kw):
    _in._send([_in._key(_in.key_code(key), up=True)])


def screenshot(imageFilename=None, region=None):
    from core.win import capture
    img = capture.image(region)
    if imageFilename:
        img.save(imageFilename)
    return img
