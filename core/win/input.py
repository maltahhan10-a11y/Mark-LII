"""Mouse and keyboard through SendInput.

pyautogui sleeps 100 ms after every call, types ASCII only, counts a scroll
"click" as 1/120 of a wheel notch on Windows and works on the primary monitor.
This talks to the OS directly: events go out in one batch, any Unicode text
can be typed, and coordinates are physical pixels on the whole desktop.

Pushing the mouse into the top-left corner of the primary screen stops
whatever is driving, the same escape hatch pyautogui offers.
"""
from __future__ import annotations

import ctypes
import time
from ctypes import wintypes

from core.win import IS_WIN

VK = {
    "backspace": 0x08, "tab": 0x09, "enter": 0x0D, "shift": 0x10, "ctrl": 0x11, "alt": 0x12,
    "pause": 0x13, "capslock": 0x14, "escape": 0x1B, "space": 0x20, "pageup": 0x21, "pagedown": 0x22,
    "end": 0x23, "home": 0x24, "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28,
    "printscreen": 0x2C, "insert": 0x2D, "delete": 0x2E, "win": 0x5B, "apps": 0x5D,
    "numlock": 0x90, "scrolllock": 0x91,
    "volumemute": 0xAD, "volumedown": 0xAE, "volumeup": 0xAF, "nexttrack": 0xB0, "prevtrack": 0xB1,
    "stop": 0xB2, "playpause": 0xB3,
    ";": 0xBA, "=": 0xBB, ",": 0xBC, "-": 0xBD, ".": 0xBE, "/": 0xBF, "`": 0xC0,
    "[": 0xDB, "\\": 0xDC, "]": 0xDD, "'": 0xDE,
    **{chr(c): c - 32 for c in range(ord("a"), ord("z") + 1)},
    **{str(d): 0x30 + d for d in range(10)},
    **{f"f{n}": 0x6F + n for n in range(1, 25)},
}
ALIASES = {
    "cmd": "win", "command": "win", "windows": "win", "super": "win", "meta": "win",
    "winleft": "win", "winright": "win", "control": "ctrl", "ctrlleft": "ctrl", "ctrlright": "ctrl",
    "option": "alt", "altleft": "alt", "return": "enter", "esc": "escape", "del": "delete",
    "ins": "insert", "pgup": "pageup", "pgdn": "pagedown", "prtsc": "printscreen", "prtscr": "printscreen",
    "back": "backspace", "spacebar": "space", "plus": "=", "minus": "-", "equal": "=", "menu": "apps",
    "arrowleft": "left", "arrowright": "right", "arrowup": "up", "arrowdown": "down",
}
# These live on the extended half of the keyboard; without the flag some
# programs read them as the numeric keypad.
_EXTENDED = {0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2C, 0x2D, 0x2E, 0x5B, 0x5D,
             0xAD, 0xAE, 0xAF, 0xB0, 0xB1, 0xB2, 0xB3}

_MOVE, _LDOWN, _LUP, _RDOWN, _RUP, _MDOWN, _MUP = 0x01, 0x02, 0x04, 0x08, 0x10, 0x20, 0x40
_WHEEL, _HWHEEL, _VDESK, _ABS = 0x0800, 0x1000, 0x4000, 0x8000
_KEXT, _KUP, _KUNICODE = 0x01, 0x02, 0x04
_BUTTONS = {"left": (_LDOWN, _LUP), "right": (_RDOWN, _RUP), "middle": (_MDOWN, _MUP)}

ULONG_PTR = ctypes.c_size_t


class _MOUSE(ctypes.Structure):
    _fields_ = [("dx", ctypes.c_long), ("dy", ctypes.c_long), ("mouseData", ctypes.c_uint32),
                ("dwFlags", ctypes.c_uint32), ("time", ctypes.c_uint32), ("dwExtraInfo", ULONG_PTR)]


class _KEYBD(ctypes.Structure):
    _fields_ = [("wVk", ctypes.c_uint16), ("wScan", ctypes.c_uint16), ("dwFlags", ctypes.c_uint32),
                ("time", ctypes.c_uint32), ("dwExtraInfo", ULONG_PTR)]


class _UNION(ctypes.Union):
    _fields_ = [("mi", _MOUSE), ("ki", _KEYBD)]


class INPUT(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [("type", ctypes.c_uint32), ("u", _UNION)]


class FailSafe(RuntimeError):
    """The user pushed the mouse into the corner to take over."""


class Blocked(RuntimeError):
    """Windows refused the input: the window in front runs as administrator."""


if IS_WIN:
    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _user32.SendInput.argtypes = (ctypes.c_uint, ctypes.POINTER(INPUT), ctypes.c_int)
    _user32.SendInput.restype = ctypes.c_uint
    _user32.GetCursorPos.argtypes = (ctypes.POINTER(wintypes.POINT),)
    _user32.VkKeyScanW.argtypes = (ctypes.c_wchar,)
    _user32.VkKeyScanW.restype = ctypes.c_short

_last_target: tuple[int, int] | None = None


def make_dpi_aware() -> None:
    """Physical pixels everywhere. Harmless when Qt has already asked for it."""
    if not IS_WIN:
        return
    try:
        _user32.SetProcessDpiAwarenessContext.argtypes = (ctypes.c_void_p,)
        _user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    except Exception:
        pass


# ── sending ─────────────────────────────────────────────────────────────────

def _send(events: list[INPUT]) -> None:
    if not events:
        return
    arr = (INPUT * len(events))(*events)
    sent = _user32.SendInput(len(events), arr, ctypes.sizeof(INPUT))
    if sent != len(events):
        raise Blocked("Windows blocked the input. The window in front probably runs as administrator; "
                      "start Jarvis as administrator to control it.")


def _mouse(flags: int, dx: int = 0, dy: int = 0, data: int = 0) -> INPUT:
    ev = INPUT(type=0)
    ev.mi = _MOUSE(dx, dy, data & 0xFFFFFFFF, flags, 0, 0)
    return ev


def _key(vk: int, up: bool = False) -> INPUT:
    ev = INPUT(type=1)
    ev.ki = _KEYBD(vk, 0, (_KEXT if vk in _EXTENDED else 0) | (_KUP if up else 0), 0, 0)
    return ev


def _char(unit: int, up: bool) -> INPUT:
    ev = INPUT(type=1)
    ev.ki = _KEYBD(0, unit, _KUNICODE | (_KUP if up else 0), 0, 0)
    return ev


def virtual_screen() -> tuple[int, int, int, int]:
    """(left, top, width, height) of all monitors together."""
    g = _user32.GetSystemMetrics
    return g(76), g(77), g(78), g(79)


def primary_size() -> tuple[int, int]:
    return _user32.GetSystemMetrics(0), _user32.GetSystemMetrics(1)


def normalise(x: int, y: int, desk: tuple[int, int, int, int]) -> tuple[int, int]:
    """A desktop pixel as the 0 to 65535 coordinate SendInput wants."""
    left, top, w, h = desk
    # Aim at the middle of the pixel; plain truncation lands one short.
    nx = ((x - left) * 65536 + 32768) // max(1, w)
    ny = ((y - top) * 65536 + 32768) // max(1, h)
    return max(0, min(nx, 65535)), max(0, min(ny, 65535))


def _goto(x: int, y: int) -> INPUT:
    nx, ny = normalise(int(x), int(y), virtual_screen())
    return _mouse(_MOVE | _ABS | _VDESK, nx, ny)


# ── the escape hatch ────────────────────────────────────────────────────────

def position() -> tuple[int, int]:
    pt = wintypes.POINT()
    _user32.GetCursorPos(ctypes.byref(pt))
    return pt.x, pt.y


def check_failsafe() -> None:
    x, y = position()
    if x <= 1 and y <= 1 and _last_target != (x, y):
        raise FailSafe("fail-safe: the mouse was moved to the corner")


# ── actions ─────────────────────────────────────────────────────────────────

def move(x: int, y: int) -> None:
    global _last_target
    check_failsafe()
    _last_target = (int(x), int(y))
    _send([_goto(x, y)])


def click(x: int | None = None, y: int | None = None, button: str = "left", clicks: int = 1) -> None:
    if x is not None and y is not None:
        move(x, y)
        time.sleep(0.012)              # one frame, so hover-revealed controls exist before the press
    else:
        check_failsafe()
    down, up = _BUTTONS.get(button, _BUTTONS["left"])
    _send([_mouse(f) for _ in range(max(1, clicks)) for f in (down, up)])


def drag(x1: int, y1: int, x2: int, y2: int, duration: float = 0.25, button: str = "left") -> None:
    global _last_target
    down, up = _BUTTONS.get(button, _BUTTONS["left"])
    move(x1, y1)
    time.sleep(0.03)
    _send([_mouse(down)])
    try:
        steps = max(8, int(duration / 0.01))
        for i in range(1, steps + 1):  # a jump is not a drag to most programs
            _last_target = (int(x1 + (x2 - x1) * i / steps), int(y1 + (y2 - y1) * i / steps))
            _send([_goto(*_last_target)])
            time.sleep(duration / steps)
        time.sleep(0.03)
    finally:
        _send([_mouse(up)])


def scroll(direction: str = "down", notches: int = 3) -> None:
    check_failsafe()
    amount = 120 * max(1, abs(int(notches)))
    flag = _HWHEEL if direction in ("left", "right") else _WHEEL
    _send([_mouse(flag, data=amount if direction in ("up", "right") else -amount)])


# ── held by hand (core/desk.py) ─────────────────────────────────────────────
# These have no corner check: the hand puts the mouse in the corner itself, and
# a real mouse that moves takes over at once (desk.Cursor).

def pointer(x: int, y: int) -> None:
    global _last_target
    _last_target = (int(x), int(y))
    _send([_goto(x, y)])


def button(name: str, down: bool) -> None:
    _send([_mouse(_BUTTONS[name][0 if down else 1])])


def wheel(amount: int, sideways: bool = False) -> None:
    """120 is one notch of a wheel; anything smaller is a touchpad's fine step. Up and right are positive."""
    if amount:
        _send([_mouse(_HWHEEL if sideways else _WHEEL, data=int(amount))])


def keys(names, down: bool) -> None:
    """Hold keys down, or let them go again (in the opposite order)."""
    codes = [key_code(n) for n in names]
    if None in codes:
        raise ValueError(f"unknown key in {names!r}")
    if down:
        pressed_at.update(dict.fromkeys(codes, time.monotonic()))
    _send([_key(c, up=not down) for c in (codes if down else reversed(codes))])


def key_code(name: str) -> int | None:
    name = str(name or "").strip()
    low = name.lower()
    low = ALIASES.get(low, low)
    if low in VK:
        return VK[low]
    if IS_WIN and len(name) == 1:
        code = _user32.VkKeyScanW(name)
        if code != -1:
            return code & 0xFF
    return None


pressed_at: dict[int, float] = {}        # when we last pressed each key ourselves (core/escape_stop.py)


def hotkey(*names: str) -> None:
    check_failsafe()
    codes = []
    for n in names:
        vk = key_code(n)
        if vk is None:
            raise ValueError(f"unknown key {n!r}")
        codes.append(vk)
    pressed_at.update(dict.fromkeys(codes, time.monotonic()))
    _send([_key(c) for c in codes] + [_key(c, up=True) for c in reversed(codes)])


def press(name: str, times: int = 1) -> None:
    for _ in range(max(1, times)):
        hotkey(name)


def text_events(text: str) -> list[tuple[str, int]]:
    """`text` as ("vk"|"char", code) steps. UTF-16, so emoji are two units."""
    out: list[tuple[str, int]] = []
    for ch in text.replace("\r\n", "\n").replace("\r", "\n"):
        if ch == "\n":
            out.append(("vk", VK["enter"]))
        elif ch == "\t":
            out.append(("vk", VK["tab"]))
        else:
            raw = ch.encode("utf-16-le")
            out += [("char", int.from_bytes(raw[i:i + 2], "little")) for i in range(0, len(raw), 2)]
    return out


def type_text(text: str, burst: int = 24, pause: float = 0.004) -> None:
    """Type any Unicode text. Bursts with a breath between them, because a few
    programs drop characters when a whole paragraph arrives in one go."""
    check_failsafe()
    steps = text_events(text)
    for i in range(0, len(steps), burst):
        events = []
        for kind, code in steps[i:i + burst]:
            make = _key if kind == "vk" else _char
            events += [make(code, False), make(code, True)]
        _send(events)
        if i + burst < len(steps):
            time.sleep(pause)
