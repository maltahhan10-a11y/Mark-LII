"""Fast screen capture.

One BitBlt context is kept per thread, so a shot costs the copy alone (a few
milliseconds) instead of setting everything up each time.
"""
from __future__ import annotations

import ctypes
import threading
from ctypes import wintypes
from dataclasses import dataclass

import numpy as np

from core.win import IS_WIN

_tls = threading.local()

if IS_WIN:
    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
    for _f, _res, _args in (
            (_user32.GetDC, wintypes.HDC, (wintypes.HWND,)),
            (_gdi32.CreateCompatibleDC, wintypes.HDC, (wintypes.HDC,)),
            (_gdi32.CreateDIBSection, wintypes.HBITMAP, (wintypes.HDC, ctypes.c_void_p, ctypes.c_uint,
                                                         ctypes.POINTER(ctypes.c_void_p), wintypes.HANDLE,
                                                         wintypes.DWORD)),
            (_gdi32.SelectObject, wintypes.HGDIOBJ, (wintypes.HDC, wintypes.HGDIOBJ)),
            (_gdi32.DeleteObject, wintypes.BOOL, (wintypes.HGDIOBJ,)),
            (_gdi32.BitBlt, wintypes.BOOL, (wintypes.HDC,) + (ctypes.c_int,) * 4
             + (wintypes.HDC, ctypes.c_int, ctypes.c_int, wintypes.DWORD)),
            (_gdi32.StretchBlt, wintypes.BOOL, (wintypes.HDC,) + (ctypes.c_int,) * 4
             + (wintypes.HDC,) + (ctypes.c_int,) * 4 + (wintypes.DWORD,)),
            (_gdi32.SetStretchBltMode, ctypes.c_int, (wintypes.HDC, ctypes.c_int)),
            (_gdi32.DeleteDC, wintypes.BOOL, (wintypes.HDC,)),
            (_user32.ReleaseDC, ctypes.c_int, (wintypes.HWND, wintypes.HDC)),
            (_user32.MonitorFromWindow, wintypes.HANDLE, (wintypes.HWND, wintypes.DWORD)),
            (_user32.GetMonitorInfoW, wintypes.BOOL, (wintypes.HANDLE, ctypes.c_void_p))):
        _f.restype, _f.argtypes = _res, _args


@dataclass
class Frame:
    pixels: np.ndarray                               # height x width x 4, BGRA
    left: int
    top: int

    @property
    def size(self) -> tuple[int, int]:
        return self.pixels.shape[1], self.pixels.shape[0]


class _BITMAPINFO(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("width", ctypes.c_long), ("height", ctypes.c_long),
                ("planes", wintypes.WORD), ("bits", wintypes.WORD), ("compression", wintypes.DWORD),
                ("rest", wintypes.DWORD * 5), ("colors", wintypes.DWORD * 3)]


class _MONITORINFO(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("monitor", wintypes.RECT), ("work", wintypes.RECT),
                ("flags", wintypes.DWORD)]


class _Surface:
    def __init__(self, w: int, h: int):
        self.w, self.h = w, h
        self.screen = _user32.GetDC(None)
        self.mem = _gdi32.CreateCompatibleDC(self.screen)
        info = _BITMAPINFO(40, w, -h, 1, 32, 0)
        bits = ctypes.c_void_p()
        self.bitmap = _gdi32.CreateDIBSection(self.screen, ctypes.byref(info), 0, ctypes.byref(bits), None, 0)
        if not self.bitmap:
            raise OSError("no memory for a screen capture")
        _gdi32.SelectObject(self.mem, self.bitmap)
        self.view = np.ctypeslib.as_array(ctypes.cast(bits, ctypes.POINTER(ctypes.c_ubyte)), (h, w, 4))

    def shoot(self, left: int, top: int) -> np.ndarray:
        # SRCCOPY | CAPTUREBLT: layered windows (menus, tooltips) included.
        if not _gdi32.BitBlt(self.mem, 0, 0, self.w, self.h, self.screen, left, top, 0x40CC0020):
            raise OSError("the screen could not be read (is it locked?)")
        return self.view

    def shrink(self, left: int, top: int, w: int, h: int) -> np.ndarray:
        """Every n-th pixel of a larger area, picked by the graphics driver, so
        a 4K screen never has to be copied into this process to see it move."""
        _gdi32.SetStretchBltMode(self.mem, 3)                     # COLORONCOLOR: pick, do not blend
        if not _gdi32.StretchBlt(self.mem, 0, 0, self.w, self.h, self.screen, left, top, w, h, 0x40CC0020):
            raise OSError("the screen could not be read (is it locked?)")
        return self.view

    def close(self) -> None:
        _gdi32.DeleteDC(self.mem)
        _gdi32.DeleteObject(self.bitmap)
        _user32.ReleaseDC(None, self.screen)


def _surface(kind: str, w: int, h: int) -> _Surface:
    s = getattr(_tls, kind, None)
    if s is None or (s.w, s.h) != (w, h):
        if s is not None:
            s.close()
        s = _Surface(w, h)
        setattr(_tls, kind, s)
    return s


def monitor_of(hwnd: int | None) -> tuple[int, int, int, int]:
    """(left, top, width, height) of the monitor `hwnd` is on; the primary for None."""
    mon = _user32.MonitorFromWindow(hwnd or 0, 2 if hwnd else 1)
    info = _MONITORINFO(ctypes.sizeof(_MONITORINFO))
    _user32.GetMonitorInfoW(mon, ctypes.byref(info))
    r = info.monitor
    return r.left, r.top, r.right - r.left, r.bottom - r.top


def grab(region: tuple[int, int, int, int] | None = None, keep: bool = True) -> Frame:
    """`region` is (left, top, width, height) in desktop pixels; the primary monitor for None.

    With `keep` False the pixels are only good until this thread's next shot,
    which saves copying a whole screen for a picture that is encoded at once.
    """
    left, top, w, h = region or monitor_of(None)
    px = _surface("surface", w, h).shoot(left, top)
    return Frame(px.copy() if keep else px, left, top)


def small(region: tuple[int, int, int, int] | None = None, step: int = 8) -> np.ndarray:
    """One channel of every `step`-th pixel, for spotting change."""
    left, top, w, h = region or monitor_of(None)
    return _surface("tiny", max(1, w // step), max(1, h // step)).shrink(left, top, w, h)[:, :, 1].copy()


def image(region=None):
    import PIL.Image
    f = grab(region)
    return PIL.Image.frombuffer("RGB", f.size, f.pixels.tobytes(), "raw", "BGRX", 0, 1)
