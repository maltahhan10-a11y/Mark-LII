"""Top-level windows: which one is in front, focusing one, whose it is."""
from __future__ import annotations

import ctypes
import os
from ctypes import wintypes
from dataclasses import dataclass

from core.win import IS_WIN

if IS_WIN:
    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    _dwmapi = ctypes.WinDLL("dwmapi")
    HWND = wintypes.HWND
    _user32.GetForegroundWindow.restype = HWND
    _user32.GetWindowTextW.argtypes = (HWND, wintypes.LPWSTR, ctypes.c_int)
    _user32.GetWindowTextLengthW.argtypes = (HWND,)
    _user32.GetClassNameW.argtypes = (HWND, wintypes.LPWSTR, ctypes.c_int)
    _user32.GetWindowThreadProcessId.argtypes = (HWND, ctypes.POINTER(wintypes.DWORD))
    _user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    for _n in ("IsWindowVisible", "IsIconic", "SetForegroundWindow", "BringWindowToTop", "IsWindow"):
        getattr(_user32, _n).argtypes = (HWND,)
    _user32.ShowWindow.argtypes = (HWND, ctypes.c_int)
    _user32.GetWindowRect.argtypes = (HWND, ctypes.POINTER(wintypes.RECT))
    _user32.GetWindow.argtypes = (HWND, ctypes.c_uint)
    _user32.GetWindow.restype = HWND
    _user32.GetWindowDisplayAffinity.argtypes = (HWND, ctypes.POINTER(wintypes.DWORD))
    _user32.WindowFromPoint.argtypes = (wintypes.POINT,)
    _user32.WindowFromPoint.restype = HWND
    _user32.GetAncestor.argtypes = (HWND, ctypes.c_uint)
    _user32.GetAncestor.restype = HWND
    _user32.GetWindowLongPtrW.argtypes = (HWND, ctypes.c_int)
    _user32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
    _user32.SetWindowLongPtrW.argtypes = (HWND, ctypes.c_int, ctypes.c_ssize_t)
    _user32.SetWindowLongPtrW.restype = ctypes.c_ssize_t
    _user32.SetLayeredWindowAttributes.argtypes = (HWND, wintypes.DWORD, ctypes.c_ubyte, wintypes.DWORD)
    _user32.PostMessageW.argtypes = (HWND, ctypes.c_uint, wintypes.WPARAM, wintypes.LPARAM)
    _user32.AttachThreadInput.argtypes = (wintypes.DWORD, wintypes.DWORD, wintypes.BOOL)
    _WNDENUM = ctypes.WINFUNCTYPE(wintypes.BOOL, HWND, wintypes.LPARAM)
    _user32.EnumWindows.argtypes = (_WNDENUM, wintypes.LPARAM)
    _dwmapi.DwmGetWindowAttribute.argtypes = (HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD)
    _kernel32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    _kernel32.OpenProcess.restype = wintypes.HANDLE
    _kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
    _kernel32.QueryFullProcessImageNameW.argtypes = (wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                                     ctypes.POINTER(wintypes.DWORD))
    _advapi32.OpenProcessToken.argtypes = (wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE))
    _advapi32.GetTokenInformation.argtypes = (wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
                                              ctypes.POINTER(wintypes.DWORD))


@dataclass
class Window:
    hwnd: int
    title: str
    pid: int
    cls: str
    rect: tuple[int, int, int, int]        # left, top, right, bottom


def title_of(hwnd) -> str:
    n = _user32.GetWindowTextLengthW(hwnd)
    buf = ctypes.create_unicode_buffer(n + 1)
    _user32.GetWindowTextW(hwnd, buf, n + 1)
    return buf.value


def class_of(hwnd) -> str:
    buf = ctypes.create_unicode_buffer(256)
    _user32.GetClassNameW(hwnd, buf, 256)
    return buf.value


def pid_of(hwnd) -> int:
    pid = wintypes.DWORD()
    _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value


def rect_of(hwnd) -> tuple[int, int, int, int]:
    r = wintypes.RECT()
    # The DWM frame leaves out the invisible resize border GetWindowRect counts.
    if _dwmapi.DwmGetWindowAttribute(hwnd, 9, ctypes.byref(r), ctypes.sizeof(r)) != 0:
        _user32.GetWindowRect(hwnd, ctypes.byref(r))
    return r.left, r.top, r.right, r.bottom


def _cloaked(hwnd) -> bool:
    """Suspended Store apps and other virtual desktops: visible on paper only."""
    v = wintypes.DWORD()
    _dwmapi.DwmGetWindowAttribute(hwnd, 14, ctypes.byref(v), 4)
    return bool(v.value)


def describe(hwnd) -> Window:
    return Window(int(hwnd), title_of(hwnd), pid_of(hwnd), class_of(hwnd), rect_of(hwnd))


def top_level(titled: bool = True) -> list[Window]:
    """Visible top-level windows, front to back."""
    if not IS_WIN:
        return []
    found: list[Window] = []

    def each(hwnd, _):
        if _user32.IsWindowVisible(hwnd) and not _cloaked(hwnd):
            w = describe(hwnd)
            if w.title or not titled:
                found.append(w)
        return True
    _user32.EnumWindows(_WNDENUM(each), 0)
    return found


def foreground() -> Window | None:
    if not IS_WIN:
        return None
    hwnd = _user32.GetForegroundWindow()
    return describe(hwnd) if hwnd else None


def working() -> Window | None:
    """The window the user is working in: the front one, or the one behind it
    when that is a window of ours (the hub, the orb, a card)."""
    w = foreground()
    if w is not None and w.pid != os.getpid():
        return w
    return next((x for x in top_level() if x.pid != os.getpid()), None)


def exe_of(pid: int) -> str:
    h = _kernel32.OpenProcess(0x1000, False, pid)
    if not h:
        return ""
    try:
        size = wintypes.DWORD(1024)
        buf = ctypes.create_unicode_buffer(1024)
        return buf.value if _kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)) else ""
    finally:
        _kernel32.CloseHandle(h)


_NAMES = {"msedge": "Microsoft Edge", "chrome": "Google Chrome", "firefox": "Firefox", "brave": "Brave Browser",
          "code": "Visual Studio Code", "explorer": "File Explorer", "winword": "Microsoft Word",
          "excel": "Microsoft Excel", "powerpnt": "Microsoft PowerPoint", "outlook": "Outlook",
          "olk": "Outlook", "ms-teams": "Microsoft Teams", "windowsterminal": "Terminal"}


def app_name(w: Window | None) -> str:
    if w is None:
        return ""
    stem = os.path.splitext(os.path.basename(exe_of(w.pid)))[0]
    if stem.lower() == "applicationframehost":          # Store apps share one host; the title is the name
        return w.title.rsplit(" - ", 1)[-1]
    return _NAMES.get(stem.lower(), stem)


def _elevated(pid: int) -> bool:
    h = _kernel32.OpenProcess(0x1000, False, pid)
    if not h:
        return ctypes.get_last_error() == 5
    token = wintypes.HANDLE()
    try:
        if not _advapi32.OpenProcessToken(h, 0x0008, ctypes.byref(token)):
            return ctypes.get_last_error() == 5         # access denied: it outranks us
        val, got = wintypes.DWORD(), wintypes.DWORD()
        _advapi32.GetTokenInformation(token, 20, ctypes.byref(val), 4, ctypes.byref(got))
        return bool(val.value)
    finally:
        if token:
            _kernel32.CloseHandle(token)
        _kernel32.CloseHandle(h)


def out_of_reach() -> bool:
    """True when the window in front runs as administrator and we do not.

    Windows drops input aimed at such a window without any error, so an agent
    has to ask first or it will click at nothing for ever.
    """
    w = working()
    return bool(w and not _elevated(os.getpid()) and _elevated(w.pid))


def find(query: str) -> Window | None:
    """The front-most window whose title or program matches `query`."""
    q = " ".join(str(query or "").lower().split())
    if not q:
        return None
    wins = [w for w in top_level() if w.pid != os.getpid()]
    for test in (lambda w: w.title.lower() == q, lambda w: q in w.title.lower(),
                 lambda w: q in app_name(w).lower() or q in os.path.basename(exe_of(w.pid)).lower()):
        hit = next((w for w in wins if test(w)), None)
        if hit:
            return hit
    return None


def focus(hwnd: int) -> bool:
    """Bring a window to the front, past the foreground lock."""
    if _user32.IsIconic(hwnd):
        _user32.ShowWindow(hwnd, 9)
    if _user32.GetForegroundWindow() == hwnd:
        return True
    if not _user32.SetForegroundWindow(hwnd) or _user32.GetForegroundWindow() != hwnd:
        # Windows only lets the thread that owns the foreground hand it over;
        # sharing its input queue for a moment makes us that thread.
        me = _kernel32.GetCurrentThreadId()
        fg = _user32.GetForegroundWindow()
        other = _user32.GetWindowThreadProcessId(fg, None) if fg else 0
        joined = bool(other and other != me and _user32.AttachThreadInput(me, other, True))
        try:
            _user32.BringWindowToTop(hwnd)
            _user32.SetForegroundWindow(hwnd)
        finally:
            if joined:
                _user32.AttachThreadInput(me, other, False)
    return _user32.GetForegroundWindow() == hwnd


def place(hwnd: int, side: str) -> bool:
    """Put a window on the left or right half of the monitor it is on. True once it is there."""
    class Info(ctypes.Structure):
        _fields_ = [("size", wintypes.DWORD), ("monitor", wintypes.RECT), ("work", wintypes.RECT), ("flags", wintypes.DWORD)]
    _user32.MonitorFromWindow.argtypes, _user32.MonitorFromWindow.restype = (HWND, wintypes.DWORD), wintypes.HANDLE
    _user32.GetMonitorInfoW.argtypes = (wintypes.HANDLE, ctypes.c_void_p)
    _user32.SetWindowPos.argtypes = (HWND, HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_uint)
    if _user32.IsIconic(hwnd) or _user32.IsZoomed(hwnd):
        _user32.ShowWindow(hwnd, 9)                    # a maximised window ignores being moved
    info = Info(ctypes.sizeof(Info))
    _user32.GetMonitorInfoW(_user32.MonitorFromWindow(hwnd, 2), ctypes.byref(info))
    r = info.work
    half = (r.right - r.left) // 2
    left = r.left if side == "left" else r.right - half
    _user32.SetWindowPos(hwnd, None, left, r.top, half, r.bottom - r.top, 0x0004)
    focus(hwnd)
    got = rect_of(hwnd)
    return abs(got[0] - left) < 40


def show(hwnd: int, how: str) -> None:
    _user32.ShowWindow(hwnd, {"minimize": 6, "maximize": 3, "restore": 9}[how])


def close(hwnd: int) -> None:
    """Ask, never kill: the program still offers to save."""
    _user32.PostMessageW(hwnd, 0x0010, 0, 0)


def popups_over(front: Window) -> list[Window]:
    """Menus, drop-downs and dialogs of the same program above `front`."""
    out = []
    for w in top_level(titled=False):
        if w.hwnd == front.hwnd:
            break
        l, t, r, b = w.rect
        if r - l > 4 and b - t > 4 and (w.pid == front.pid or w.cls in ("#32768", "Xaml_WindowedPopupClass")):
            out.append(w)
    return out[:3]


def at(x: int, y: int) -> Window | None:
    """The top-level window a click at this point would reach."""
    hwnd = _user32.WindowFromPoint(wintypes.POINT(int(x), int(y)))
    hwnd = _user32.GetAncestor(hwnd, 2) if hwnd else None
    return describe(hwnd) if hwnd else None


def step_aside(x: int, y: int) -> list[tuple[int, int]]:
    """Let input at this point pass through our own windows (the orb, a card).
    Returns what `step_back` needs to undo it."""
    moved = []
    for _ in range(4):
        w = at(x, y)
        if w is None or w.pid != os.getpid():
            break
        style = _user32.GetWindowLongPtrW(w.hwnd, -20)
        moved.append((w.hwnd, style))
        _user32.SetWindowLongPtrW(w.hwnd, -20, style | 0x20 | 0x80000)       # TRANSPARENT | LAYERED
        if not style & 0x80000:
            _user32.SetLayeredWindowAttributes(w.hwnd, 0, 255, 2)            # stays visible
    return moved


def step_back(moved: list[tuple[int, int]]) -> None:
    for hwnd, style in moved:
        _user32.SetWindowLongPtrW(hwnd, -20, style)


def not_captured(hwnd: int, hidden: bool = True) -> bool:
    """Leave one of our own windows out of every screenshot (Windows 10 2004+)."""
    if not IS_WIN:
        return False
    _user32.SetWindowDisplayAffinity.argtypes = (HWND, wintypes.DWORD)
    return bool(_user32.SetWindowDisplayAffinity(hwnd, 0x11 if hidden else 0))


def without_us(grab):
    """Run `grab()` with every window of this process left out of the picture."""
    hidden = hide_us()
    try:
        return grab()
    finally:
        show_us(hidden)


def hide_us() -> list[int]:
    """Leave our windows out of every capture. Returns the ones this call
    changed: the hub's screen view keeps itself out for good, and undoing that
    would make it film itself."""
    out = []
    for w in top_level(titled=False):
        if w.pid == os.getpid():
            now = wintypes.DWORD()
            _user32.GetWindowDisplayAffinity(HWND(w.hwnd), ctypes.byref(now))
            if not now.value and not_captured(w.hwnd, True):
                out.append(w.hwnd)
    return out


def show_us(hidden: list[int]) -> None:
    for h in hidden:
        not_captured(h, False)
