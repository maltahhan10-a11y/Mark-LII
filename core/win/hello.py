"""Windows Hello: the system's own "it's you" prompt.

Windows decides how it asks. With an infrared camera and an enrolled face that
is the face; the same dialog also accepts a fingerprint or the PIN, and no
program can switch those off. `face_ready()` says whether a face can answer it.

Written against the Windows Runtime ABI directly, so it needs no extra
package: the prompt has to be parented to a window, and the interop interface
that allows it is not part of the ordinary projection.
"""
from __future__ import annotations

import ctypes
import os
import threading
import time
import uuid
from ctypes import wintypes

from core.win import IS_WIN

_CLASS = "Windows.Security.Credentials.UI.UserConsentVerifier"
_IID_STATICS = "af4f3f91-564c-4ddc-b8b5-973447627c65"
_IID_INTEROP = "39e050c3-4e74-441a-8dc0-b81104df949c"
_IID_ASYNC_INFO = "00000036-0000-0000-c000-000000000046"
# IAsyncOperation<UserConsentVerificationResult>: a version 5 UUID over the
# type's signature, as the Windows Runtime defines for generic interfaces.
_NS_PINTERFACE = uuid.UUID("11f47ad5-7b73-42c0-abae-878b1e16adee")
_IID_RESULT_OP = str(uuid.uuid5(
    _NS_PINTERFACE, "pinterface({9fc2b0bb-e446-44e2-aa61-9cab8f636af2};"
                    "enum(Windows.Security.Credentials.UI.UserConsentVerificationResult;i4))"))

AVAILABLE = 0
_AVAILABILITY = {0: "ready", 1: "no device", 2: "not set up", 3: "disabled by policy", 4: "busy"}
_FACE = 0x2                                            # WINBIO_TYPE_FACIAL_FEATURES


class _GUID(ctypes.Structure):
    _fields_ = [("raw", ctypes.c_ubyte * 16)]

    @classmethod
    def of(cls, text: str) -> "_GUID":
        return cls((ctypes.c_ubyte * 16).from_buffer_copy(uuid.UUID(text).bytes_le))


class _HString:
    def __init__(self, combase, text: str):
        self._c, self.value = combase, ctypes.c_void_p()
        _check(combase.WindowsCreateString(text, len(text), ctypes.byref(self.value)))

    def __enter__(self):
        return self.value

    def __exit__(self, *_):
        self._c.WindowsDeleteString(self.value)


def _check(hr: int) -> None:
    if hr < 0:
        raise OSError(f"Windows Hello call failed (0x{hr & 0xFFFFFFFF:08X})")


def _method(ptr, index: int, *argtypes):
    """Entry `index` of a COM object's vtable, as a callable."""
    vtable = ctypes.cast(ptr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    fn = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, *argtypes)(vtable[index])
    return lambda *a: fn(ptr, *a)


def _release(ptr) -> None:
    if ptr:
        _method(ptr, 2)()


def _combase():
    c = ctypes.WinDLL("combase")
    c.RoInitialize.argtypes = (ctypes.c_int,)
    c.WindowsCreateString.argtypes = (ctypes.c_wchar_p, ctypes.c_uint32, ctypes.POINTER(ctypes.c_void_p))
    c.WindowsDeleteString.argtypes = (ctypes.c_void_p,)
    c.RoGetActivationFactory.argtypes = (ctypes.c_void_p, ctypes.POINTER(_GUID), ctypes.POINTER(ctypes.c_void_p))
    for f in (c.RoInitialize, c.WindowsCreateString, c.WindowsDeleteString, c.RoGetActivationFactory):
        f.restype = ctypes.c_long
    return c


def _factory(c, iid: str):
    out = ctypes.c_void_p()
    with _HString(c, _CLASS) as name:
        _check(c.RoGetActivationFactory(name, ctypes.byref(_GUID.of(iid)), ctypes.byref(out)))
    return out


def _wait(op, timeout: float, cancel: threading.Event | None = None) -> int | None:
    """Result of an IAsyncOperation<enum>, or None if it did not finish."""
    info = ctypes.c_void_p()
    _check(_method(op, 0, ctypes.POINTER(_GUID), ctypes.POINTER(ctypes.c_void_p))(
        ctypes.byref(_GUID.of(_IID_ASYNC_INFO)), ctypes.byref(info)))
    try:
        status = ctypes.c_int()
        end = time.monotonic() + timeout
        while True:
            _check(_method(info, 7, ctypes.POINTER(ctypes.c_int))(ctypes.byref(status)))
            if status.value != 0:
                break
            if time.monotonic() > end or (cancel is not None and cancel.is_set()):
                _method(info, 9)()                     # takes the dialog off the screen
                return None
            time.sleep(0.03)
        if status.value != 1:
            return None
        result = ctypes.c_int(-1)
        _check(_method(op, 8, ctypes.POINTER(ctypes.c_int))(ctypes.byref(result)))
        return result.value
    finally:
        _release(info)


def _on_thread(fn, timeout: float):
    """COM state is per thread; a helper thread leaves the caller's alone."""
    box: dict = {}

    def run():
        try:
            c = _combase()
            c.RoInitialize(1)
            box["value"] = fn(c)
        except Exception as exc:
            box["error"] = exc
    t = threading.Thread(target=run, daemon=True, name="windows-hello")
    t.start()
    t.join(timeout)
    if "error" in box:
        print(f"[Hello] {box['error']}")
    return box.get("value")


_state: tuple[float, str] = (0.0, "")


def availability() -> str:
    """'ready', or why not. Cached for a minute."""
    global _state
    if not IS_WIN:
        return "not Windows"
    at, known = _state
    if known and time.monotonic() - at < 60:
        return known

    def ask(c):
        factory, op = _factory(c, _IID_STATICS), ctypes.c_void_p()
        try:
            _check(_method(factory, 6, ctypes.POINTER(ctypes.c_void_p))(ctypes.byref(op)))
            return _wait(op, 5.0)
        finally:
            _release(op)
            _release(factory)
    code = _on_thread(ask, 8.0)
    known = _AVAILABILITY.get(code, "unavailable") if code is not None else "unavailable"
    _state = (time.monotonic(), known)
    return known


def available() -> bool:
    return availability() == "ready"


def _own_window() -> int:
    from core.win import windows
    mine = [w for w in windows.top_level(titled=False) if w.pid == os.getpid()]
    return mine[0].hwnd if mine else 0


def verify(reason: str, timeout: float = 45.0, hwnd: int = 0, cancel: threading.Event | None = None) -> bool:
    """Show the Windows Hello prompt. True only when the user passed it."""
    if not available():
        return False

    def ask(c):
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.CreateWindowExW.restype = wintypes.HWND
        user32.DestroyWindow.argtypes = (wintypes.HWND,)
        parent, made = hwnd or _own_window(), 0
        if not parent:
            made = parent = user32.CreateWindowExW(0, "Static", "Jarvis", 0x80000000, 0, 0, 1, 1,
                                                   None, None, None, None)
        user32.AllowSetForegroundWindow(0xFFFFFFFF)    # so the dialog can come to the front
        factory, op = _factory(c, _IID_INTEROP), ctypes.c_void_p()
        try:
            with _HString(c, (reason or "Confirm it's you")[:200]) as text:
                _check(_method(factory, 6, wintypes.HWND, ctypes.c_void_p, ctypes.POINTER(_GUID),
                               ctypes.POINTER(ctypes.c_void_p))(
                    parent, text, ctypes.byref(_GUID.of(_IID_RESULT_OP)), ctypes.byref(op)))
            return _wait(op, timeout, cancel)
        finally:
            _release(op)
            _release(factory)
            if made:
                user32.DestroyWindow(made)
    return _on_thread(ask, timeout + 5.0) == 0


# ── is there a face behind it ───────────────────────────────────────────────

def _face_units() -> int:
    try:
        winbio = ctypes.WinDLL("winbio")
        winbio.WinBioEnumBiometricUnits.argtypes = (ctypes.c_uint32, ctypes.POINTER(ctypes.c_void_p),
                                                    ctypes.POINTER(ctypes.c_size_t))
        winbio.WinBioFree.argtypes = (ctypes.c_void_p,)
        units, n = ctypes.c_void_p(), ctypes.c_size_t()
        if winbio.WinBioEnumBiometricUnits(_FACE, ctypes.byref(units), ctypes.byref(n)) != 0:
            return 0
        if units:
            winbio.WinBioFree(units)
        return n.value
    except Exception:
        return 0


def _enrolled_factors() -> int | None:
    """Biometric types this account has enrolled, or None if Windows won't say."""
    class _Identity(ctypes.Structure):
        _fields_ = [("type", ctypes.c_uint32), ("size", ctypes.c_uint32), ("sid", ctypes.c_ubyte * 68)]
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
        kernel32.GetCurrentProcess.restype = wintypes.HANDLE
        kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
        advapi32.OpenProcessToken.argtypes = (wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE))
        advapi32.GetTokenInformation.argtypes = (wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p,
                                                 wintypes.DWORD, ctypes.POINTER(wintypes.DWORD))
        advapi32.GetLengthSid.argtypes = (ctypes.c_void_p,)
        token, got = wintypes.HANDLE(), wintypes.DWORD()
        if not advapi32.OpenProcessToken(kernel32.GetCurrentProcess(), 0x0008, ctypes.byref(token)):
            return None
        buf = ctypes.create_string_buffer(256)
        ok = advapi32.GetTokenInformation(token, 1, buf, 256, ctypes.byref(got))
        kernel32.CloseHandle(token)
        if not ok:
            return None
        sid = ctypes.cast(buf, ctypes.POINTER(ctypes.c_void_p)).contents.value
        who = _Identity(type=3, size=advapi32.GetLengthSid(sid))
        ctypes.memmove(who.sid, sid, min(who.size, 68))
        factors = ctypes.c_uint32()
        winbio = ctypes.WinDLL("winbio")
        if winbio.WinBioGetEnrolledFactors(ctypes.byref(who), ctypes.byref(factors)) != 0:
            return None
        return factors.value
    except Exception:
        return None


def face_ready() -> bool:
    """Windows Hello is set up and a face can answer it."""
    if not available() or not _face_units():
        return False
    factors = _enrolled_factors()
    return True if factors is None else bool(factors & _FACE)
