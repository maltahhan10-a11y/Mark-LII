"""The clipboard: read it, set it, and borrow it without losing what was there."""
from __future__ import annotations

import ctypes
import time
from ctypes import wintypes

from core.win import IS_WIN

_UNICODE, _MOVEABLE = 13, 0x0002

if IS_WIN:
    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _user32.OpenClipboard.argtypes = (wintypes.HWND,)
    _user32.GetClipboardData.argtypes = (ctypes.c_uint,)
    _user32.GetClipboardData.restype = wintypes.HANDLE
    _user32.SetClipboardData.argtypes = (ctypes.c_uint, wintypes.HANDLE)
    _user32.SetClipboardData.restype = wintypes.HANDLE
    _user32.EnumClipboardFormats.argtypes = (ctypes.c_uint,)
    _kernel32.GlobalAlloc.argtypes = (ctypes.c_uint, ctypes.c_size_t)
    _kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
    _kernel32.GlobalLock.argtypes = (wintypes.HGLOBAL,)
    _kernel32.GlobalLock.restype = ctypes.c_void_p
    _kernel32.GlobalUnlock.argtypes = (wintypes.HGLOBAL,)
    _kernel32.GlobalSize.argtypes = (wintypes.HGLOBAL,)
    _kernel32.GlobalSize.restype = ctypes.c_size_t
    _kernel32.GlobalFree.argtypes = (wintypes.HGLOBAL,)

# Formats that are handles to GDI objects, not blocks of memory to copy.
# Windows rebuilds the bitmap ones from CF_DIB by itself.
_NOT_MEMORY = {2, 3, 9, 14, 0x80, 0x82, 0x83, 0x8E}


class _Open:
    def __enter__(self):
        for _ in range(25):                          # another program may hold it for a moment
            if _user32.OpenClipboard(None):
                return self
            time.sleep(0.01)
        raise OSError("the clipboard is busy")

    def __exit__(self, *_):
        _user32.CloseClipboard()


def sequence() -> int:
    """Changes whenever anything is copied."""
    return _user32.GetClipboardSequenceNumber()


def _read(fmt: int) -> bytes | None:
    h = _user32.GetClipboardData(fmt)
    if not h:
        return None
    p = _kernel32.GlobalLock(h)
    if not p:
        return None
    try:
        return ctypes.string_at(p, _kernel32.GlobalSize(h))
    finally:
        _kernel32.GlobalUnlock(h)


def _write(fmt: int, data: bytes) -> None:
    h = _kernel32.GlobalAlloc(_MOVEABLE, max(1, len(data)))
    p = _kernel32.GlobalLock(h)
    ctypes.memmove(p, data, len(data))
    _kernel32.GlobalUnlock(h)
    if not _user32.SetClipboardData(fmt, h):
        _kernel32.GlobalFree(h)


def get_text() -> str:
    with _Open():
        raw = _read(_UNICODE)
    return raw.decode("utf-16-le", "replace").split("\x00", 1)[0] if raw else ""


def set_text(text: str) -> None:
    with _Open():
        _user32.EmptyClipboard()
        _write(_UNICODE, text.replace("\r\n", "\n").replace("\n", "\r\n").encode("utf-16-le") + b"\x00\x00")


def save(limit: int = 32_000_000) -> list[tuple[int, bytes]]:
    """Everything on the clipboard, pictures and formatted text included."""
    out, total, fmt = [], 0, 0
    with _Open():
        while True:
            fmt = _user32.EnumClipboardFormats(fmt)
            if not fmt:
                break
            if fmt in _NOT_MEMORY:
                continue
            data = _read(fmt)
            if data is not None and total + len(data) <= limit:
                total += len(data)
                out.append((fmt, data))
    return out


def restore(saved: list[tuple[int, bytes]]) -> None:
    with _Open():
        _user32.EmptyClipboard()
        for fmt, data in saved:
            _write(fmt, data)


def paste(text: str, settle: float = 0.18) -> None:
    """Ctrl+V `text` into the program in front, then put the clipboard back."""
    from core.win import input as winput
    kept = save()
    set_text(text)
    winput.hotkey("ctrl", "v")
    time.sleep(settle)                               # the program reads it when it gets round to it
    restore(kept)


def copy_selection(timeout: float = 0.4) -> str:
    """Ctrl+C in the program in front; '' when nothing was selected."""
    from core.win import input as winput
    kept, before = save(), sequence()
    winput.hotkey("ctrl", "c")
    end = time.monotonic() + timeout
    while sequence() == before:
        if time.monotonic() > end:
            return ""
        time.sleep(0.01)
    time.sleep(0.02)                                 # some programs publish several formats in turn
    text = get_text()
    restore(kept)
    return text
