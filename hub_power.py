"""How hard the graphics should work, decided once for the orb, hub and globe.

    eco      on battery, in Low Power Mode, or in meeting mode: fewer frames,
             1x pixels. The user can force it on ("eco") or off ("full").
    paused   screen locked or display asleep: nothing renders at all -- a
             locked Mac was still drawing an arc reactor 20 times a second.

Polling is cheap: psutil for the charger, one `pmset -g` every 20 s for Low
Power Mode (it has no API), Quartz for the lock and display state every 4 s.
Only a change is emitted, so the pages are not poked when nothing moved.
"""
from __future__ import annotations

import subprocess
import sys

from PyQt6.QtCore import QObject, QTimer, pyqtSignal

MODES = ("auto", "eco", "full")


def _on_battery() -> bool:
    try:
        import psutil
        b = psutil.sensors_battery()
        return bool(b is not None and not b.power_plugged)
    except Exception:
        return False


def _low_power() -> bool:
    if sys.platform == "win32":
        from core.win import system
        return system.battery_saver()
    if sys.platform != "darwin":
        return False
    try:
        out = subprocess.run(["pmset", "-g"], capture_output=True, text=True, timeout=2).stdout
        for line in out.splitlines():
            parts = line.split()
            if len(parts) >= 2 and parts[0] == "lowpowermode":
                return parts[1] == "1"
    except Exception:
        pass
    return False


def _screen_off() -> bool:
    """Locked, or the main display asleep."""
    if sys.platform == "win32":
        from core.win import system
        return system.is_locked() is True
    if sys.platform != "darwin":
        return False
    try:
        import Quartz
        d = Quartz.CGSessionCopyCurrentDictionary() or {}
        if d.get("CGSSessionScreenIsLocked", False):
            return True
        return bool(Quartz.CGDisplayIsAsleep(Quartz.CGMainDisplayID()))
    except Exception:
        return False


class PowerWatch(QObject):
    changed = pyqtSignal(dict)

    def __init__(self, mode: str = "auto", parent=None):
        super().__init__(parent)
        self.mode = mode if mode in MODES else "auto"
        self.meeting = False
        self.battery = _on_battery()
        self.low_power = _low_power()
        self.screen_off = False
        self._last: dict | None = None
        self._t_power = QTimer(self, timeout=self._poll_power)
        self._t_power.start(20_000)
        self._t_screen = QTimer(self, timeout=self._poll_screen)
        self._t_screen.start(4_000)

    def state(self) -> dict:
        auto_eco = self.battery or self.low_power or self.meeting
        eco = {"eco": True, "full": False}.get(self.mode, auto_eco) or self.meeting
        return {"eco": bool(eco), "paused": bool(self.screen_off), "battery": self.battery,
                "low_power": self.low_power, "meeting": self.meeting, "mode": self.mode}

    def emit_now(self, force: bool = False) -> None:
        s = self.state()
        if force or s != self._last:
            self._last = s
            self.changed.emit(s)

    def set_mode(self, mode: str) -> None:
        self.mode = mode if mode in MODES else "auto"
        self.emit_now()

    def set_meeting(self, on: bool) -> None:
        self.meeting = bool(on)
        self.emit_now()

    def _poll_power(self) -> None:
        self.battery = _on_battery()
        self.low_power = _low_power()
        self.emit_now()

    def _poll_screen(self) -> None:
        self.screen_off = _screen_off()
        self.emit_now()

    def summary(self) -> str:
        s = self.state()
        why = [w for w, on in (("battery", s["battery"]), ("Low Power Mode", s["low_power"]),
                               ("meeting mode", s["meeting"])) if on]
        level = "eco" if s["eco"] else "full"
        return f"Graphics {s['mode']} -> {level}" + (f" ({', '.join(why)})" if why and s["mode"] == "auto" else "")
