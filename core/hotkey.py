"""A system-wide hotkey (default Option+Space) via a Quartz event tap.

An event tap, not an NSEvent monitor, because a monitor can only watch: the
key would still reach the browser and type a space into the page. The tap
sees the key first and swallows it. Needs Accessibility permission, which
this app already has; without it the tap simply is not created.

The callback runs on its own thread -- an event tap that blocks stalls every
keyboard on the machine, so the tap only recognises and hands off.
"""
from __future__ import annotations

import sys
import threading

try:
    import Quartz
    _OK = True
except Exception:
    _OK = False

KEYCODES = {
    "a": 0, "s": 1, "d": 2, "f": 3, "h": 4, "g": 5, "z": 6, "x": 7, "c": 8, "v": 9, "b": 11, "q": 12,
    "w": 13, "e": 14, "r": 15, "y": 16, "t": 17, "1": 18, "2": 19, "3": 20, "4": 21, "6": 22, "5": 23,
    "9": 25, "7": 26, "8": 28, "0": 29, "o": 31, "u": 32, "i": 34, "p": 35, "l": 37, "j": 38, "k": 40,
    "n": 45, "m": 46, "space": 49, "return": 36, "tab": 48, "escape": 53, "/": 44, ".": 47, ",": 43,
    "minus": 27, "equal": 24, "[": 33, "]": 30, ";": 41, "'": 39, "\\": 42, "`": 50, "delete": 51,
    "left": 123, "right": 124, "down": 125, "up": 126,
    "f1": 122, "f2": 120, "f3": 99, "f4": 118, "f5": 96, "f6": 97, "f7": 98, "f8": 100,
    "f9": 101, "f10": 109, "f11": 103, "f12": 111,
}
_MODS = {"cmd": "Command", "command": "Command", "alt": "Alternate", "option": "Alternate", "opt": "Alternate",
         "ctrl": "Control", "control": "Control", "shift": "Shift"}


def parse(combo: str) -> tuple[int, frozenset[str]] | None:
    parts = [p.strip().lower() for p in str(combo or "").replace("-", "+").split("+") if p.strip()]
    if not parts or parts[-1] not in KEYCODES:
        return None
    mods = frozenset(_MODS[p] for p in parts[:-1] if p in _MODS)
    if len(mods) != len(parts) - 1:
        return None
    return KEYCODES[parts[-1]], mods


class GlobalHotkey:
    def __init__(self, combo: str, callback):
        self.combo = combo
        self.callback = callback
        self.spec = parse(combo)
        self.active = False
        self._tap = None

    def start(self) -> bool:
        if not _OK or self.spec is None:
            return False
        threading.Thread(target=self._run, daemon=True, name="hotkey-tap").start()
        return True

    def _matches(self, keycode: int, flags: int) -> bool:
        code, want = self.spec
        if keycode != code:
            return False
        have = {name for name in ("Command", "Alternate", "Control", "Shift")
                if flags & getattr(Quartz, f"kCGEventFlagMask{name}")}
        return have == set(want)

    def _handle(self, proxy, etype, event, refcon):
        if etype in (Quartz.kCGEventTapDisabledByTimeout, Quartz.kCGEventTapDisabledByUserInput):
            if self._tap is not None:
                Quartz.CGEventTapEnable(self._tap, True)     # macOS paused us; carry on
            return event
        try:
            code = Quartz.CGEventGetIntegerValueField(event, Quartz.kCGKeyboardEventKeycode)
            if self._matches(int(code), int(Quartz.CGEventGetFlags(event))):
                if not Quartz.CGEventGetIntegerValueField(event, Quartz.kCGKeyboardEventAutorepeat):
                    threading.Thread(target=self._fire, daemon=True).start()
                return None                                  # swallowed: the page never sees it
        except Exception:
            pass
        return event

    def _fire(self) -> None:
        try:
            self.callback()
        except Exception as exc:
            print(f"[Hotkey] handler failed: {exc}")

    def _run(self) -> None:
        mask = Quartz.CGEventMaskBit(Quartz.kCGEventKeyDown)
        tap = Quartz.CGEventTapCreate(Quartz.kCGSessionEventTap, Quartz.kCGHeadInsertEventTap,
                                      Quartz.kCGEventTapOptionDefault, mask, self._handle, None)
        if tap is None:
            print("[Hotkey] could not create the event tap (Accessibility permission?)")
            return
        self._tap = tap
        src = Quartz.CFMachPortCreateRunLoopSource(None, tap, 0)
        Quartz.CFRunLoopAddSource(Quartz.CFRunLoopGetCurrent(), src, Quartz.kCFRunLoopCommonModes)
        Quartz.CGEventTapEnable(tap, True)
        self.active = True
        print(f"[Hotkey] {self.combo} ready")
        Quartz.CFRunLoopRun()


class HotkeyHub:
    """Many global hotkeys on one event tap, rebindable while running.

    bindings: {name: combo}. on_press(name) fires on key-down; on_release(name)
    on the matching key-up, which is what hold-to-mute and push-to-talk need.
    Both run on a fresh thread. `suspended` lets every key through (while the
    settings page is recording a new combo, say).
    """

    def __init__(self, on_press, on_release=None):
        self.on_press, self.on_release = on_press, on_release
        self.suspended = False
        self.active = False
        self._specs: dict[tuple[int, frozenset[str]], str] = {}
        self._held: dict[int, str] = {}              # keycode -> binding currently held down
        self._tap = None
        self._started = False

    def rebind(self, bindings: dict[str, str]) -> None:
        specs = {}
        for name, combo in (bindings or {}).items():
            spec = parse(combo) if combo else None
            if spec is not None and spec not in specs:
                specs[spec] = name
        self._specs = specs                           # one atomic swap; the tap reads it lock-free

    def start(self) -> bool:
        if not _OK:
            return False
        if not self._started:
            self._started = True
            threading.Thread(target=self._run, daemon=True, name="hotkey-hub").start()
        return True

    def _spawn(self, fn, name) -> None:
        if fn is None:
            return
        def go():
            try:
                fn(name)
            except Exception as exc:
                print(f"[Hotkey] {name} failed: {exc}")
        threading.Thread(target=go, daemon=True).start()

    def _handle(self, proxy, etype, event, refcon):
        if etype in (Quartz.kCGEventTapDisabledByTimeout, Quartz.kCGEventTapDisabledByUserInput):
            if self._tap is not None:
                Quartz.CGEventTapEnable(self._tap, True)
            return event
        try:
            code = int(Quartz.CGEventGetIntegerValueField(event, Quartz.kCGKeyboardEventKeycode))
            if etype == Quartz.kCGEventKeyUp:
                name = self._held.pop(code, None)
                if name is None:
                    return event
                self._spawn(self.on_release, name)
                return None
            if self.suspended or not self._specs:
                return event
            flags = int(Quartz.CGEventGetFlags(event))
            have = frozenset(n for n in ("Command", "Alternate", "Control", "Shift")
                             if flags & getattr(Quartz, f"kCGEventFlagMask{n}"))
            name = self._specs.get((code, have))
            if name is None:
                return event
            if not Quartz.CGEventGetIntegerValueField(event, Quartz.kCGKeyboardEventAutorepeat):
                self._held[code] = name
                self._spawn(self.on_press, name)
            return None
        except Exception:
            return event

    def _run(self) -> None:
        mask = Quartz.CGEventMaskBit(Quartz.kCGEventKeyDown) | Quartz.CGEventMaskBit(Quartz.kCGEventKeyUp)
        tap = Quartz.CGEventTapCreate(Quartz.kCGSessionEventTap, Quartz.kCGHeadInsertEventTap,
                                      Quartz.kCGEventTapOptionDefault, mask, self._handle, None)
        if tap is None:
            print("[Hotkey] could not create the event tap (Accessibility permission?)")
            return
        self._tap = tap
        src = Quartz.CFMachPortCreateRunLoopSource(None, tap, 0)
        Quartz.CFRunLoopAddSource(Quartz.CFRunLoopGetCurrent(), src, Quartz.kCFRunLoopCommonModes)
        Quartz.CGEventTapEnable(tap, True)
        self.active = True
        print(f"[Hotkey] {len(self._specs)} global hotkeys ready")
        Quartz.CFRunLoopRun()


if sys.platform == "win32":
    # Same two classes, on RegisterHotKey instead of an event tap.
    from core.win.hotkeys import GlobalHotkey, HotkeyHub  # noqa: E402,F401,F811
