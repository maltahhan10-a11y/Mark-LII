"""Staying awake on a PC, for orders from the phone (core/remote/power.py).

Asking Windows not to fall asleep needs no permission and ends with this process. Closing
a laptop's lid is a setting of the user's power plan: it is changed only while orders are
on, what it was is written down first, and it is put back when they go off or, after a
crash, at the next start.
"""
from __future__ import annotations

import json
import re
import threading

from core.remote import power
from core.remote.settings import FOLDER

_LID = ("scheme_current", "sub_buttons", "lidaction")
_NOTE = FOLDER / "lid.json"


def battery() -> tuple[int, bool]:
    import psutil
    b = psutil.sensors_battery()
    return (round(b.percent), bool(b.power_plugged)) if b is not None else (100, True)


def laptop() -> bool:
    import psutil
    return psutil.sensors_battery() is not None


def lid_actions(text: str) -> tuple[int, int] | None:
    """(plugged in, on battery) from `powercfg /query`: the last two numbers, whatever the language."""
    found = re.findall(r"0x([0-9a-f]{8})\b", text, re.I)
    return (int(found[-2], 16), int(found[-1], 16)) if len(found) >= 2 else None


class Awake(power.Awake):
    def start(self, wanted: bool) -> None:
        if _NOTE.exists():
            self._put_back()                         # the last run ended without doing it
        super().start(wanted)

    def _switch(self, on: bool) -> bool:
        if not laptop():
            self.on, self.problem = on, ""           # no lid to shut
            return True
        if not on:
            self._put_back()
            self.on = False
            return True
        was = lid_actions(self._run("powercfg", "/query", *_LID)[1])
        if was is None:
            self.problem = "Closing the lid still puts it to sleep: this PC does not let me change that."
            return False
        FOLDER.mkdir(parents=True, exist_ok=True)
        if not _NOTE.exists():
            _NOTE.write_text(json.dumps(was), encoding="utf-8")
        self.on = self._lid(0, 0)
        self.problem = "" if self.on else "Closing the lid still puts it to sleep: Windows refused the change."
        return self.on

    def _lid(self, plugged: int, on_battery: int) -> bool:
        ok = self._run("powercfg", "/setacvalueindex", *_LID, str(plugged))[0] == 0
        ok = self._run("powercfg", "/setdcvalueindex", *_LID, str(on_battery))[0] == 0 and ok
        return self._run("powercfg", "/setactive", "scheme_current")[0] == 0 and ok

    def _put_back(self) -> None:
        try:
            plugged, on_battery = json.loads(_NOTE.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if self._lid(int(plugged), int(on_battery)):
            _NOTE.unlink(missing_ok=True)

    def _keep_from_idling(self) -> None:
        """The request belongs to the thread that makes it, so one thread makes it and waits."""
        if self._hold is not None:
            return
        self._hold = halt = threading.Event()

        def hold() -> None:
            import ctypes
            ask = ctypes.WinDLL("kernel32").SetThreadExecutionState
            ask(0x80000001)                          # ES_CONTINUOUS | ES_SYSTEM_REQUIRED
            halt.wait()
            ask(0x80000000)
        threading.Thread(target=hold, daemon=True, name="stay-awake").start()

    def _let_go(self) -> None:
        if self._hold is not None:
            self._hold.set()
        self._hold = None
