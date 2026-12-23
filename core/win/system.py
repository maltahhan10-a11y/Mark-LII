"""Locking, volume, brightness, power, sounds, notifications, media sessions."""
from __future__ import annotations

import ctypes
import subprocess
import threading
import time
from ctypes import wintypes

from core.win import IS_WIN

if IS_WIN:
    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _wtsapi = ctypes.WinDLL("wtsapi32", use_last_error=True)
    _wtsapi.WTSQuerySessionInformationW.argtypes = (wintypes.HANDLE, wintypes.DWORD, ctypes.c_int,
                                                    ctypes.POINTER(ctypes.c_void_p),
                                                    ctypes.POINTER(wintypes.DWORD))
    _wtsapi.WTSFreeMemory.argtypes = (ctypes.c_void_p,)


# ── the lock ────────────────────────────────────────────────────────────────

def lock_workstation() -> bool:
    """The real Windows lock screen."""
    return bool(IS_WIN and _user32.LockWorkStation())


def is_locked() -> bool | None:
    """True locked, False not, None if Windows will not say."""
    if not IS_WIN:
        return None
    buf, size = ctypes.c_void_p(), wintypes.DWORD()
    if not _wtsapi.WTSQuerySessionInformationW(None, 0xFFFFFFFF, 25, ctypes.byref(buf), ctypes.byref(size)):
        return None
    try:
        # WTSINFOEXW: Level, then SessionId, SessionState, SessionFlags. The
        # union is 8-byte aligned, so there are 4 bytes of padding after Level.
        words = ctypes.cast(buf, ctypes.POINTER(ctypes.c_int32))
        flags = words[4]
        return {0: True, 1: False}.get(flags)
    finally:
        _wtsapi.WTSFreeMemory(buf)


# ── volume ──────────────────────────────────────────────────────────────────

def _endpoint(capture: bool = False):
    import comtypes
    try:
        comtypes.CoInitialize()
    except OSError:
        pass
    from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume
    if capture:
        dev = AudioUtilities.GetMicrophone()
    else:
        dev = AudioUtilities.GetDeviceEnumerator().GetDefaultAudioEndpoint(0, 1)
    return dev.Activate(IAudioEndpointVolume._iid_, comtypes.CLSCTX_ALL, None).QueryInterface(IAudioEndpointVolume)


def get_volume() -> int:
    return round(_endpoint().GetMasterVolumeLevelScalar() * 100)


def set_volume(percent: float) -> int:
    v = max(0, min(100, int(round(percent))))
    ep = _endpoint()
    ep.SetMasterVolumeLevelScalar(v / 100, None)
    if v:
        ep.SetMute(0, None)
    return v


def set_mute(on: bool | None = None) -> bool:
    """None toggles. Returns whether the sound is now off."""
    ep = _endpoint()
    now = (not ep.GetMute()) if on is None else bool(on)
    ep.SetMute(int(now), None)
    return now


# ── brightness ──────────────────────────────────────────────────────────────
# Built-in panels answer WMI, external monitors answer DDC/CI. The WMI object
# is kept because connecting is the slow part and gestures call this per frame.

_wmi = threading.local()


def _panel():
    svc = getattr(_wmi, "svc", None)
    if svc is None:
        from core.win import com
        svc = com.get(r"winmgmts:\\.\root\wmi")
        _wmi.svc = svc
    return svc


def _wmi_brightness() -> int | None:
    try:
        for m in _panel().ExecQuery("SELECT CurrentBrightness FROM WmiMonitorBrightness WHERE Active=TRUE"):
            return int(m.CurrentBrightness)
    except Exception:
        pass
    return None


def _wmi_set(percent: int) -> bool:
    done = False
    try:
        for m in _panel().ExecQuery("SELECT * FROM WmiMonitorBrightnessMethods WHERE Active=TRUE"):
            m.WmiSetBrightness(0, percent)
            done = True
    except Exception:
        return False
    return done


class _PHYSICAL(ctypes.Structure):
    _fields_ = [("handle", wintypes.HANDLE), ("description", ctypes.c_wchar * 128)]


def _ddc(fn) -> list:
    """Run `fn(dxva2, handle)` for every monitor that speaks DDC/CI."""
    dxva2 = ctypes.WinDLL("dxva2")
    dxva2.GetNumberOfPhysicalMonitorsFromHMONITOR.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
    dxva2.GetPhysicalMonitorsFromHMONITOR.argtypes = (wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(_PHYSICAL))
    dxva2.GetMonitorBrightness.argtypes = (wintypes.HANDLE,) + (ctypes.POINTER(wintypes.DWORD),) * 3
    dxva2.SetMonitorBrightness.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    dxva2.DestroyPhysicalMonitors.argtypes = (wintypes.DWORD, ctypes.POINTER(_PHYSICAL))
    handles: list[int] = []
    proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HANDLE, wintypes.HDC, ctypes.POINTER(wintypes.RECT),
                              wintypes.LPARAM)
    _user32.EnumDisplayMonitors.argtypes = (wintypes.HDC, ctypes.c_void_p, proc, wintypes.LPARAM)
    _user32.EnumDisplayMonitors(None, None, proc(lambda h, *_: handles.append(h) or True), 0)
    out = []
    for h in handles:
        n = wintypes.DWORD()
        if not dxva2.GetNumberOfPhysicalMonitorsFromHMONITOR(h, ctypes.byref(n)) or not n.value:
            continue
        arr = (_PHYSICAL * n.value)()
        if not dxva2.GetPhysicalMonitorsFromHMONITOR(h, n.value, arr):
            continue
        try:
            out += [r for r in (fn(dxva2, m.handle) for m in arr) if r is not None]
        finally:
            dxva2.DestroyPhysicalMonitors(n.value, arr)
    return out


def _ddc_range(dxva2, handle):
    lo, now, hi = wintypes.DWORD(), wintypes.DWORD(), wintypes.DWORD()
    if not dxva2.GetMonitorBrightness(handle, ctypes.byref(lo), ctypes.byref(now), ctypes.byref(hi)):
        return None
    return lo.value, now.value, hi.value


def get_brightness() -> int | None:
    level = _wmi_brightness()
    if level is not None:
        return level
    for lo, now, hi in _ddc(_ddc_range):
        if hi > lo:
            return round((now - lo) * 100 / (hi - lo))
    return None


def set_brightness(percent: float) -> int | None:
    """Returns the level set, or None when no display takes orders."""
    p = max(0, min(100, int(round(percent))))
    if _wmi_set(p):
        return p

    def one(dxva2, handle):
        r = _ddc_range(dxva2, handle)
        if r is None or r[2] <= r[0]:
            return None
        return dxva2.SetMonitorBrightness(handle, r[0] + round((r[2] - r[0]) * p / 100)) or None
    return p if _ddc(one) else None


# ── power, sound, theme ─────────────────────────────────────────────────────

class _POWER(ctypes.Structure):
    _fields_ = [("ac", ctypes.c_ubyte), ("flag", ctypes.c_ubyte), ("percent", ctypes.c_ubyte),
                ("saver", ctypes.c_ubyte), ("life", ctypes.c_uint32), ("full", ctypes.c_uint32)]


def battery_saver() -> bool:
    if not IS_WIN:
        return False
    s = _POWER()
    ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(s))
    return s.saver == 1


def display_off() -> None:
    _user32.PostMessageW(0xFFFF, 0x0112, 0xF170, 2)


_SOUNDS = {"Glass": "SystemAsterisk", "Ping": "SystemNotification", "Hero": "SystemAsterisk",
           "Sosumi": "SystemExclamation", "Basso": "SystemHand", "Submarine": "SystemNotification"}


def chime(name: str = "Glass") -> None:
    if not IS_WIN:
        return
    import winsound
    try:
        winsound.PlaySound(_SOUNDS.get(name, "SystemAsterisk"),
                           winsound.SND_ALIAS | winsound.SND_ASYNC | winsound.SND_NODEFAULT)
    except RuntimeError:
        pass


def set_dark_mode(on: bool | None = None) -> bool:
    """None toggles. Returns whether Windows is now dark."""
    import winreg
    path = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path, 0, winreg.KEY_READ | winreg.KEY_WRITE) as k:
        if on is None:
            try:
                on = bool(winreg.QueryValueEx(k, "AppsUseLightTheme")[0])
            except FileNotFoundError:
                on = True
        for name in ("AppsUseLightTheme", "SystemUsesLightTheme"):
            winreg.SetValueEx(k, name, 0, winreg.REG_DWORD, 0 if on else 1)
    _user32.SendNotifyMessageW(0xFFFF, 0x001A, 0, "ImmersiveColorSet")
    return bool(on)


# ── radios ──────────────────────────────────────────────────────────────────

def set_radio(kind: str, on: bool | None = None) -> str:
    """Wi-Fi or Bluetooth through the same switch the Settings app uses, which
    needs no administrator rights. Returns 'on', 'off' or '' if there is none."""
    import asyncio

    async def go():
        from winrt.windows.devices.radios import Radio, RadioAccessStatus, RadioKind, RadioState
        if await Radio.request_access_async() != RadioAccessStatus.ALLOWED:
            raise PermissionError("Windows does not let apps control radios (Settings, Privacy, Radios)")
        want = {"wifi": RadioKind.WI_FI, "bluetooth": RadioKind.BLUETOOTH}[kind]
        state = ""
        for r in await Radio.get_radios_async():
            if r.kind == want:
                target = (r.state != RadioState.ON) if on is None else on
                await r.set_state_async(RadioState.ON if target else RadioState.OFF)
                state = "on" if target else "off"
        return state
    return asyncio.run(go())


# ── media ───────────────────────────────────────────────────────────────────

def now_playing() -> dict:
    """What any player on the PC reports: title, artist, position, state."""
    import asyncio

    async def go():
        from winrt.windows.media.control import (
            GlobalSystemMediaTransportControlsSessionManager as Manager,
            GlobalSystemMediaTransportControlsSessionPlaybackStatus as Status)
        s = (await Manager.request_async()).get_current_session()
        if s is None:
            return {}
        p = await s.try_get_media_properties_async()
        t, info = s.get_timeline_properties(), s.get_playback_info()
        return {"title": p.title or "", "artist": p.artist or "", "album": p.album_title or "",
                "app": s.source_app_user_model_id or "",
                "playing": info.playback_status == Status.PLAYING,
                "position": t.position.total_seconds(), "duration": t.end_time.total_seconds()}
    try:
        return asyncio.run(go())
    except Exception:
        return {}


def media(action: str, seconds: float | None = None) -> bool:
    """play, pause, toggle, next, previous, or seek to `seconds`."""
    import asyncio

    async def go():
        from winrt.windows.media.control import GlobalSystemMediaTransportControlsSessionManager as Manager
        s = (await Manager.request_async()).get_current_session()
        if s is None:
            return False
        if action == "seek":
            return await s.try_change_playback_position_async(int(max(0.0, seconds or 0.0) * 10_000_000))
        return await {"play": s.try_play_async, "pause": s.try_pause_async,
                      "toggle": s.try_toggle_play_pause_async, "next": s.try_skip_next_async,
                      "previous": s.try_skip_previous_async}[action]()
    try:
        return bool(asyncio.run(go()))
    except Exception:
        return False


# ── notifications ───────────────────────────────────────────────────────────

def toast(title: str, body: str = "") -> bool:
    """A notification in the Windows action centre, through PowerShell's own
    registered app id so that nothing has to be installed first."""
    from xml.sax.saxutils import escape
    xml = (f"<toast><visual><binding template='ToastGeneric'><text>{escape(title)}</text>"
           f"<text>{escape(body)}</text></binding></visual></toast>")
    return run_powershell(
        "[void][Windows.UI.Notifications.ToastNotificationManager,Windows.UI.Notifications,ContentType=WindowsRuntime];"
        "[void][Windows.Data.Xml.Dom.XmlDocument,Windows.Data.Xml.Dom,ContentType=WindowsRuntime];"
        "$x=New-Object Windows.Data.Xml.Dom.XmlDocument;$x.LoadXml($env:JARVIS_TOAST);"
        "$a='{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\\WindowsPowerShell\\v1.0\\powershell.exe';"
        "[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($a).Show("
        "(New-Object Windows.UI.Notifications.ToastNotification $x))",
        env={"JARVIS_TOAST": xml}, timeout=15)[0] == 0


def run_powershell(script: str, env: dict | None = None, timeout: float = 20.0) -> tuple[int, str]:
    """(exit code, output). Pass anything the user or the model wrote through
    `env`, never inside `script`: an environment variable cannot be code."""
    import os
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                            "-Command", script], capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=timeout, env={**os.environ, **(env or {})},
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return r.returncode, (r.stdout or r.stderr or "").strip()
    except Exception as exc:
        return 1, str(exc)


def idle_seconds() -> float:
    class _LII(ctypes.Structure):
        _fields_ = [("size", ctypes.c_uint), ("tick", ctypes.c_uint32)]
    info = _LII(8, 0)
    _user32.GetLastInputInfo(ctypes.byref(info))
    return ((ctypes.windll.kernel32.GetTickCount() - info.tick) & 0xFFFFFFFF) / 1000


def wait_until(test, timeout: float, every: float = 0.05) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if test():
            return True
        time.sleep(every)
    return bool(test())
