"""Global hotkeys with RegisterHotKey.

A keyboard hook would work too, but every keystroke on the machine would then
wait for Python. RegisterHotKey costs nothing until the combination is
pressed, and the key never reaches the program in front. It only reports the
press, so the release (hold-to-mute, push-to-talk) is watched for from then on.
"""
from __future__ import annotations

import ctypes
import threading
import time
from ctypes import wintypes

from core.win import IS_WIN
from core.win.input import VK

_WM_HOTKEY, _WM_APP = 0x0312, 0x8000
_NOREPEAT = 0x4000
_MOD = {"Alternate": 0x1, "Control": 0x2, "Shift": 0x4, "Command": 0x8}
# core/hotkey.py key names whose Windows key has another name. "delete" is the
# Mac's backspace key, and Ctrl+Alt+Delete is not ours to take.
# The two everyone reaches for, when another program (the Claude app, a mixer) already has the usual one.
SPARE = {"ask": "ctrl+alt+a", "mute": "ctrl+alt+u"}
_NAMES = {"return": "enter", "delete": "backspace", "minus": "-", "equal": "="}

if IS_WIN:
    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _user32.RegisterHotKey.argtypes = (wintypes.HWND, ctypes.c_int, ctypes.c_uint, ctypes.c_uint)
    _user32.UnregisterHotKey.argtypes = (wintypes.HWND, ctypes.c_int)
    _user32.GetMessageW.argtypes = (ctypes.POINTER(wintypes.MSG), wintypes.HWND, ctypes.c_uint, ctypes.c_uint)
    _user32.PostThreadMessageW.argtypes = (wintypes.DWORD, ctypes.c_uint, wintypes.WPARAM, wintypes.LPARAM)
    _user32.GetAsyncKeyState.argtypes = (ctypes.c_int,)
    _user32.GetAsyncKeyState.restype = ctypes.c_short


def translate(spec) -> tuple[int, int] | None:
    """(keycode, modifiers) from core.hotkey.parse as (virtual key, MOD_ flags)."""
    from core.hotkey import KEYCODES, parse
    if isinstance(spec, str):
        spec = parse(spec)
    if spec is None:
        return None
    code, mods = spec
    name = next((k for k, v in KEYCODES.items() if v == code), "")
    vk = VK.get(_NAMES.get(name, name))
    if vk is None:
        return None
    flags = 0
    for m in mods:
        flags |= _MOD[m]
    return vk, flags


def _down(vk: int) -> bool:
    return bool(_user32.GetAsyncKeyState(vk) & 0x8000)


class HotkeyHub:
    """Same interface as the macOS hub: rebind(), start(), suspended, on_press, on_release."""

    def __init__(self, on_press, on_release=None):
        self.on_press, self.on_release = on_press, on_release
        self.active = False
        self.unavailable: list[str] = []            # combos another program already owns
        self._want: dict[tuple[int, int], tuple[str, str]] = {}   # (vk, mods) -> (binding, combo)
        self._live: dict[int, tuple[int, int, str]] = {}          # registered id -> (vk, mods, binding)
        self._suspended = False
        self._thread_id = 0
        self._started = False

    @property
    def suspended(self) -> bool:
        return self._suspended

    @suspended.setter
    def suspended(self, value: bool) -> None:
        if bool(value) != self._suspended:
            self._suspended = bool(value)
            self._refresh()

    def rebind(self, bindings: dict[str, str]) -> None:
        from core.hotkey import parse
        want = {}
        for name, combo in (bindings or {}).items():
            spec = translate(parse(combo)) if combo else None
            if spec is not None and spec not in want:
                want[spec] = (name, combo)
        self._want = want
        self._refresh()

    def start(self) -> bool:
        if not IS_WIN:
            return False
        if not self._started:
            self._started = True
            threading.Thread(target=self._run, daemon=True, name="hotkey-hub").start()
        return True

    def _refresh(self) -> None:
        if self._thread_id:
            _user32.PostThreadMessageW(self._thread_id, _WM_APP, 0, 0)

    def _register(self) -> None:
        """On the hub's own thread: hotkeys belong to the thread that asked."""
        for i in self._live:
            _user32.UnregisterHotKey(None, i)
        self._live, self.unavailable = {}, []
        if self._suspended:
            return
        for i, ((vk, mods), (name, combo)) in enumerate(self._want.items(), 1):
            if _user32.RegisterHotKey(None, i, mods | _NOREPEAT, vk):
                self._live[i] = (vk, mods, name)
                continue
            self.unavailable.append(combo)
            spare = translate(SPARE.get(name, ""))
            if spare and spare not in self._want and _user32.RegisterHotKey(None, i, spare[1] | _NOREPEAT, spare[0]):
                self._live[i] = (*spare, name)
                print(f"[Hotkey] {combo} belongs to another program, so {name} is on {SPARE[name]}")
            else:
                print(f"[Hotkey] {combo} ({name}) belongs to another program")

    def _run(self) -> None:
        self._thread_id = _kernel32.GetCurrentThreadId()
        self._register()
        self.active = True
        print(f"[Hotkey] {len(self._live)} global hotkeys ready")
        msg = wintypes.MSG()
        while _user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message == _WM_APP:
                self._register()
            elif msg.message == _WM_HOTKEY:
                hit = self._live.get(int(msg.wParam))
                if hit is None:
                    continue
                vk, mods, name = hit
                if mods & 0x3 == 0x3 and _down(0xA5):
                    self._give_back(int(msg.wParam), vk, mods)
                    continue
                threading.Thread(target=self._fire, args=(vk, name), daemon=True).start()

    def _give_back(self, hotkey_id: int, vk: int, mods: int) -> None:
        """AltGr looks like Ctrl+Alt to Windows. Somebody typing a Polish "o"
        with an accent did not ask for the orb, so the key is sent on."""
        from core.win import input as winput
        _user32.UnregisterHotKey(None, hotkey_id)
        try:
            winput._send([winput._key(vk), winput._key(vk, up=True)])
            time.sleep(0.02)
        except Exception:
            pass
        _user32.RegisterHotKey(None, hotkey_id, mods | _NOREPEAT, vk)

    def _fire(self, vk: int, name: str) -> None:
        try:
            if self.on_press is not None:
                self.on_press(name)
        except Exception as exc:
            print(f"[Hotkey] {name} failed: {exc}")
        if self.on_release is None:
            return
        while _down(vk):
            time.sleep(0.015)
        try:
            self.on_release(name)
        except Exception as exc:
            print(f"[Hotkey] {name} release failed: {exc}")


class GlobalHotkey:
    """One combination, one callback."""

    def __init__(self, combo: str, callback):
        from core.hotkey import parse
        self.combo, self.callback = combo, callback
        self.spec = parse(combo)
        self._hub = HotkeyHub(lambda _name: callback())
        self._hub.rebind({"only": combo})

    @property
    def active(self) -> bool:
        return self._hub.active

    def start(self) -> bool:
        return self.spec is not None and self._hub.start()
