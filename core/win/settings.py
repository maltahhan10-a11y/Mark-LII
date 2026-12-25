"""Windows versions of the functions in actions/computer_settings.py that used
to go through PowerShell, simulated volume keys or administrator rights."""
from __future__ import annotations

import os
import subprocess

from core.win import input as _in
from core.win import system, windows

_step_b = 10


def volume_get() -> int | None:
    try:
        return system.get_volume()
    except Exception:
        return None


def volume_set(value: int):
    system.set_volume(value)


def volume_up():
    system.set_volume(system.get_volume() + 10)


def volume_down():
    system.set_volume(system.get_volume() - 10)


def volume_mute():
    system.set_mute(None)


def volume_silence():
    system.set_mute(True)


def volume_unmute():
    system.set_mute(False)


def brightness_get() -> int | None:
    try:
        return system.get_brightness()
    except Exception:
        return None


def brightness_set(value: int) -> None:
    if system.set_brightness(value) is None:
        raise RuntimeError("no display here lets Windows change its brightness")


def _brightness_step(by: int) -> None:
    now = brightness_get()
    if now is None:
        raise RuntimeError("no display here lets Windows change its brightness")
    brightness_set(now + by)


def brightness_up():
    _brightness_step(_step_b)


def brightness_down():
    _brightness_step(-_step_b)


def _front() -> windows.Window:
    """The user's window, even when one of ours has just taken the front."""
    w = windows.foreground()
    if w is None or w.pid == os.getpid():
        w = next((x for x in windows.top_level() if x.pid != os.getpid()), None)
        if w is None:
            raise RuntimeError("no window is open")
        windows.focus(w.hwnd)
    return w


def close_app():
    windows.close(_front().hwnd)


def minimize_window():
    windows.show(_front().hwnd, "minimize")


def maximize_window():
    windows.show(_front().hwnd, "maximize")


def pause_video():
    # The media session works whichever window is in front.
    if not system.media("toggle"):
        _in.press("playpause")


def take_screenshot():
    """A PNG in Pictures\\Screenshots, which is where Win+PrtSc puts them."""
    import time
    from pathlib import Path

    from core.win import capture
    folder = Path.home() / "Pictures" / "Screenshots"
    folder.mkdir(parents=True, exist_ok=True)
    capture.image(capture.monitor_of(windows.foreground().hwnd if windows.foreground() else None)).save(
        folder / time.strftime("Jarvis %Y-%m-%d %H%M%S.png"))


def lock_screen():
    # SendInput may not send Win+L; Windows keeps that one for real keyboards.
    if not system.lock_workstation():
        raise RuntimeError("Windows refused to lock")


def open_system_settings():
    os.startfile("ms-settings:")


def open_task_manager():
    subprocess.Popen(["taskmgr.exe"], shell=True)    # shell: it asks for its own rights


def open_file_explorer():
    subprocess.Popen(["explorer.exe"])


def sleep_display():
    system.display_off()


def dark_mode(want: str = ""):
    system.set_dark_mode({"dark": True, "light": False}.get(want))


def toggle_wifi(want: str = ""):
    if not system.set_radio("wifi", {"on": True, "off": False}.get(want)):
        raise RuntimeError("this PC has no Wi-Fi adapter")
