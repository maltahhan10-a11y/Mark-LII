"""Where windows are and where they go: monitors, moving, sizing, staying on top, see-through.

Everything here is one or two calls to Windows and returns at once. Rectangles are
what the eye sees (left, top, width, height), without the invisible border Windows
counts, and the calls that move somebody else's window never wait for that program.
"""
from __future__ import annotations

import ctypes
import os
from collections import deque
from ctypes import wintypes

from core.win import IS_WIN, windows

_SHELL = {"Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd", "Windows.UI.Core.CoreWindow",
          "XamlExplorerHostIslandWindow", "ForegroundStaging", "MultitaskingViewFrame"}
_NOSIZE, _NOMOVE, _NOZORDER, _NOACTIVATE, _NOOWNER, _ASYNC = 0x1, 0x2, 0x4, 0x10, 0x200, 0x4000


class _Info(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("full", wintypes.RECT), ("work", wintypes.RECT), ("flags", wintypes.DWORD)]


class _Placement(ctypes.Structure):
    _fields_ = [("length", wintypes.UINT), ("flags", wintypes.UINT), ("show", wintypes.UINT),
                ("min", wintypes.POINT), ("max", wintypes.POINT), ("normal", wintypes.RECT)]


if IS_WIN:
    _u = ctypes.WinDLL("user32", use_last_error=True)          # our own: the types set here are nobody else's business
    H = wintypes.HWND
    _EACH = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HANDLE, wintypes.HDC, ctypes.POINTER(wintypes.RECT), wintypes.LPARAM)
    _u.EnumDisplayMonitors.argtypes = (wintypes.HDC, ctypes.c_void_p, _EACH, wintypes.LPARAM)
    _u.GetMonitorInfoW.argtypes = (wintypes.HANDLE, ctypes.c_void_p)
    _u.SetWindowPos.argtypes = (H, H, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_uint)
    _u.GetWindowRect.argtypes = (H, ctypes.POINTER(wintypes.RECT))
    _u.GetWindowLongPtrW.argtypes, _u.GetWindowLongPtrW.restype = (H, ctypes.c_int), ctypes.c_ssize_t
    _u.SetWindowLongPtrW.argtypes, _u.SetWindowLongPtrW.restype = (H, ctypes.c_int, ctypes.c_ssize_t), ctypes.c_ssize_t
    _u.SetLayeredWindowAttributes.argtypes = (H, wintypes.DWORD, ctypes.c_ubyte, wintypes.DWORD)
    _u.GetLayeredWindowAttributes.argtypes = (H, ctypes.c_void_p, ctypes.POINTER(ctypes.c_ubyte), ctypes.POINTER(wintypes.DWORD))
    _u.GetWindowPlacement.argtypes = _u.SetWindowPlacement.argtypes = (H, ctypes.c_void_p)
    _u.ShowWindowAsync.argtypes = (H, ctypes.c_int)
    for _n in ("IsZoomed", "IsIconic", "IsWindow", "IsHungAppWindow"):
        getattr(_u, _n).argtypes = (H,)


def _ltwh(r) -> tuple[int, int, int, int]:
    return r.left, r.top, r.right - r.left, r.bottom - r.top


def monitors() -> list[dict]:
    """Every screen, the main one first: `full` and `work` (without the taskbar)."""
    out = []

    def each(handle, _dc, _r, _l):
        i = _Info(ctypes.sizeof(_Info))
        if _u.GetMonitorInfoW(handle, ctypes.byref(i)):
            out.append({"full": _ltwh(i.full), "work": _ltwh(i.work), "main": bool(i.flags & 1)})
        return True
    _u.EnumDisplayMonitors(None, None, _EACH(each), 0)
    return sorted(out, key=lambda m: not m["main"])


def movable(w: windows.Window | None) -> bool:
    """A real program's window, not the desktop, the taskbar, a menu, or one of our floating things."""
    if w is None or w.cls in _SHELL:
        return False
    style = _u.GetWindowLongPtrW(w.hwnd, -16)
    if not style & (0x00C00000 | 0x00040000) or style & 0x40000000:       # neither a title nor a sizing edge, or a child
        return False
    return not _u.IsHungAppWindow(w.hwnd)


def under(x: int, y: int) -> windows.Window | None:
    w = windows.at(x, y)
    return w if movable(w) else None


def front() -> windows.Window | None:
    w = windows.working()
    return w if movable(w) else next((x for x in windows.top_level() if x.pid != os.getpid() and movable(x) and not _u.IsIconic(x.hwnd)), None)


def all_open() -> list[windows.Window]:
    """The windows on this desktop somebody could be working in, front to back."""
    return [w for w in windows.top_level() if w.pid != os.getpid() and movable(w) and not _u.IsIconic(w.hwnd)
            and not _u.GetWindowLongPtrW(w.hwnd, -20) & 0x80]


def rect(hwnd: int) -> tuple[int, int, int, int]:
    l, t, r, b = windows.rect_of(hwnd)
    return l, t, r - l, b - t


def edges(hwnd: int) -> tuple[int, int, int, int]:
    """How far the invisible border sticks out on each side."""
    r = wintypes.RECT()
    _u.GetWindowRect(hwnd, ctypes.byref(r))
    l, t, w, h = rect(hwnd)
    return l - r.left, t - r.top, r.right - (l + w), r.bottom - (t + h)


def put(hwnd: int, x: float, y: float, w: float | None = None, h: float | None = None, edge=(0, 0, 0, 0)) -> None:
    """Move (and size) it, as the eye sees it. Never waits for the program."""
    flags = _NOZORDER | _NOACTIVATE | _NOOWNER | _ASYNC
    x, y = round(x) - edge[0], round(y) - edge[1]
    if w is None:
        _u.SetWindowPos(hwnd, None, x, y, 0, 0, flags | _NOSIZE)
    else:
        _u.SetWindowPos(hwnd, None, x, y, round(w) + edge[0] + edge[2], round(h) + edge[1] + edge[3], flags)


def maximised(hwnd: int) -> bool:
    return bool(_u.IsZoomed(hwnd))


def alive(hwnd: int) -> bool:
    return bool(_u.IsWindow(hwnd))


def sizable(hwnd: int) -> bool:
    return bool(_u.GetWindowLongPtrW(hwnd, -16) & 0x00040000)


def _show(hwnd: int, how: int) -> None:
    _u.ShowWindowAsync(hwnd, how)


def maximise(hwnd: int) -> None:
    _show(hwnd, 3)


def minimise(hwnd: int) -> None:
    _show(hwnd, 6)


def restore(hwnd: int) -> None:
    _show(hwnd, 9)


# ── going back ───────────────────────────────────────────────────────────────

_was: deque = deque(maxlen=30)


def remember(hwnds) -> None:
    """Where these are now, so `go_back` can undo the next move."""
    step = []
    for h in hwnds:
        p = _Placement(ctypes.sizeof(_Placement))
        if _u.GetWindowPlacement(h, ctypes.byref(p)):
            step.append((h, p, rect(h)))
    if step:
        _was.append(step)


def go_back() -> list[tuple[int, tuple]]:
    """The last thing remembered: [(window, rectangle)] still to be moved; a maximised one is put back here."""
    while _was:
        step, out = _was.pop(), []
        for h, p, r in step:
            if not _u.IsWindow(h):
                continue
            if p.show == 3:
                _show(h, 3)
            else:
                if _u.IsIconic(h) or _u.IsZoomed(h):
                    _show(h, 9)
                out.append((h, r))
        if out or step:
            return out
    return []


# ── on top, see-through ──────────────────────────────────────────────────────

def on_top(hwnd: int, on: bool | None = None) -> bool:
    was = bool(_u.GetWindowLongPtrW(hwnd, -20) & 0x8)
    on = not was if on is None else on
    _u.SetWindowPos(hwnd, H(-1 if on else -2), 0, 0, 0, 0, _NOMOVE | _NOSIZE | _NOACTIVATE | _ASYNC)
    return on


def to_back(hwnd: int) -> None:
    _u.SetWindowPos(hwnd, H(1), 0, 0, 0, 0, _NOMOVE | _NOSIZE | _NOACTIVATE | _ASYNC)


def opacity(hwnd: int) -> float:
    if not _u.GetWindowLongPtrW(hwnd, -20) & 0x80000:
        return 1.0
    a, f = ctypes.c_ubyte(255), wintypes.DWORD()
    ok = _u.GetLayeredWindowAttributes(hwnd, None, ctypes.byref(a), ctypes.byref(f))
    return a.value / 255 if ok and f.value & 2 else 1.0


def set_opacity(hwnd: int, to: float) -> float:
    to = max(.2, min(1.0, to))
    ex = _u.GetWindowLongPtrW(hwnd, -20)
    if not ex & 0x80000:
        _u.SetWindowLongPtrW(hwnd, -20, ex | 0x80000)
    _u.SetLayeredWindowAttributes(hwnd, 0, round(to * 255), 2)
    return to


def desktop_icons() -> bool:
    """Show or hide the icons on the desktop. True when they are shown now."""
    _u.FindWindowExW.argtypes, _u.FindWindowExW.restype = (H, H, wintypes.LPCWSTR, wintypes.LPCWSTR), H
    _u.IsWindowVisible.argtypes = (H,)
    _u.SendMessageTimeoutW.argtypes = (H, ctypes.c_uint, wintypes.WPARAM, wintypes.LPARAM, ctypes.c_uint, ctypes.c_uint, ctypes.c_void_p)
    view, last = None, None
    for cls in ("Progman", "WorkerW"):
        while view is None:
            last = _u.FindWindowExW(None, last, cls, None)
            if not last:
                break
            view = _u.FindWindowExW(last, None, "SHELLDLL_DefView", None)
        if view:
            break
    if not view:
        raise RuntimeError("the desktop does not answer")
    icons = _u.FindWindowExW(view, None, "SysListView32", None)
    was = bool(icons and _u.IsWindowVisible(icons))
    _u.SendMessageTimeoutW(view, 0x111, 0x7402, 0, 2, 500, None)          # "Show desktop icons" of the desktop's own menu
    return not was
