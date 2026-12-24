"""Awake with the lid shut, and knowing when that is a bad idea.

macOS sleeps when the lid closes unless `pmset disablesleep` is on, and that needs an administrator.
JARVIS only ever runs `sudo -n pmset -a disablesleep 0|1`: -n means it fails instead of asking, so it
works once the one sudoers rule in docs/operations/PHONE_ORDERS.md exists and does nothing before.
"""
from __future__ import annotations

import re
import subprocess
import sys
import threading
import time

LOW, EMPTY, BACK = 20, 15, 25
CHECK_S = 60
WINDOWS = sys.platform == "win32"


def _run(*cmd: str, timeout: float = 8) -> tuple[int, str]:
    try:
        r = subprocess.run(list(cmd), capture_output=True, text=True, timeout=timeout)
        return r.returncode, (r.stdout + r.stderr).strip()
    except (OSError, subprocess.SubprocessError) as exc:
        return 1, str(exc)


def battery(text: str | None = None) -> tuple[int, bool]:
    """(percent, plugged in). 100, True on a computer without a battery."""
    if WINDOWS and text is None:
        from core.win import awake
        return awake.battery()
    text = _run("/usr/bin/pmset", "-g", "batt")[1] if text is None else text
    m = re.search(r"(\d+)%", text)
    return (int(m.group(1)) if m else 100), ("AC Power" in text or not m)


def sleep_disabled(text: str | None = None) -> bool:
    text = _run("/usr/bin/pmset", "-g", "live")[1] if text is None else text
    m = re.search(r"SleepDisabled\s+(\d)", text)
    return bool(m and m.group(1) == "1")


def heat(text: str | None = None) -> str:
    """"cool", or what macOS says about holding the processor back. Windows says nothing without administrator rights."""
    if WINDOWS and text is None:
        return "cool"
    text = _run("/usr/bin/pmset", "-g", "therm")[1] if text is None else text
    if m := re.search(r"CPU_Speed_Limit\s*=\s*(\d+)", text):
        return "cool" if int(m.group(1)) >= 100 else f"hot: running at {m.group(1)}% speed"
    level = re.search(r"(?:thermal|performance) warning level.*?(?:set to|=)\s*(\d+)", text, re.I)
    return f"hot: warning level {level.group(1)}" if level and level.group(1) != "0" else "cool"


def lid_closed(text: str | None = None) -> bool:
    if WINDOWS and text is None:
        return False                                 # a picture of the screen that fails says so itself
    text = _run("/usr/sbin/ioreg", "-r", "-k", "AppleClamshellState", "-d", "1")[1] if text is None else text
    return bool(re.search(r'"AppleClamshellState"\s*=\s*Yes', text))


def screen_locked() -> bool:
    if WINDOWS:
        from core.win import system
        return bool(system.is_locked())
    from core import guardian
    return bool(guardian.screen_is_locked())


class Awake:
    """The switch, and the guard that turns it off before the battery dies."""

    def __init__(self, tell=lambda text: None, log=print, run=_run):
        self._tell, self._log, self._run = tell, log, run
        self.wanted = self.on = False
        self.problem = ""                            # why lid-shut does not work, in words
        self._warned = self._gave_up = self._hot = False
        self._hold: subprocess.Popen | None = None
        self._undo: subprocess.Popen | None = None
        self._stop = threading.Event()

    def start(self, wanted: bool) -> None:
        self._stop.clear()
        self.set(wanted)
        threading.Thread(target=self._watch, daemon=True, name="battery-guard").start()

    def stop(self) -> None:
        """JARVIS is leaving: the Mac may sleep again."""
        self._stop.set()
        if self.on:
            self._switch(False)
        self._let_go()
        if self._undo is not None and self._undo.poll() is None and not self.on:
            self._undo.terminate()                   # done properly, so there is nothing left to undo

    def set(self, wanted: bool) -> str:
        self.wanted, self._gave_up = wanted, False
        if not wanted:
            if self.on:
                self._switch(False)
            self._let_go()
            return "Sleep is back to normal: the Mac sleeps when the lid closes."
        self._keep_from_idling()
        if self._switch(True):
            return "The Mac stays awake with the lid shut. Keep it plugged in and on a hard surface."
        return f"Awake while the lid is open. {self.problem}"

    def _switch(self, on: bool) -> bool:
        code, out = self._run("/usr/bin/sudo", "-n", "/usr/bin/pmset", "-a", "disablesleep", "1" if on else "0")
        if code == 0:
            self.on, self.problem = on, ""
            if on:
                self._undo_if_i_die()
        else:
            self.problem = "Closing the lid still puts it to sleep: the permission for pmset is not set up yet."
            self._log(f"[Awake] pmset refused: {out[:120]}")
        return code == 0

    def _undo_if_i_die(self) -> None:
        """The setting outlives the process that made it. If JARVIS is killed, a Mac in a bag would stay awake
        and cook, so a tiny shell waits for him to go and puts sleep back."""
        import os
        if self._undo is None or self._undo.poll() is not None:
            try:
                self._undo = subprocess.Popen(["/bin/sh", "-c", f"while kill -0 {os.getpid()} 2>/dev/null; do sleep 3; done; exec /usr/bin/sudo -n /usr/bin/pmset -a disablesleep 0"],
                                              start_new_session=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            except OSError:
                self._undo = None

    def _keep_from_idling(self) -> None:
        """caffeinate needs no permission; it stops idle sleep, not lid sleep, and leaves with JARVIS."""
        import os
        if self._hold is None or self._hold.poll() is not None:
            try:
                self._hold = subprocess.Popen(["/usr/bin/caffeinate", "-i", "-w", str(os.getpid())])
            except OSError:
                self._hold = None

    def _let_go(self) -> None:
        if self._hold is not None and self._hold.poll() is None:
            self._hold.terminate()
        self._hold = None

    def _watch(self) -> None:
        while not self._stop.wait(CHECK_S):
            try:
                self.check(*battery(), heat())
            except Exception as exc:
                self._log(f"[Awake] {exc}")

    def check(self, percent: int, plugged: bool, warmth: str = "cool") -> None:
        if warmth != "cool" and not self._hot and self.wanted:
            self._tell(f"The Mac is {warmth}. Give it air: a hard surface, not a bag or a bed.")
        self._hot = warmth != "cool"
        if plugged:
            if self.wanted and not self.on and self._gave_up:
                self._gave_up = not self._switch(True)
            if percent >= BACK:
                self._warned = False
            return
        if percent < EMPTY and self.on:
            self._gave_up = True
            self._tell(f"Battery at {percent}% and not charging. I'm letting the Mac sleep so nothing is lost. Orders wait until it is plugged in.")
            self._switch(False)
        elif percent < LOW and not self._warned and self.wanted:
            self._warned = True
            self._tell(f"Battery at {percent}% and not charging. Below {EMPTY}% I let the Mac sleep.")

    def line(self) -> str:
        percent, plugged = battery()
        state = "awake, lid or no lid" if self.on else "awake while the lid is open" if self.wanted else "normal sleep"
        return f"Battery {percent}%{', charging' if plugged else ''}. {heat().capitalize()}. {state.capitalize()}."


def awake(tell, log) -> Awake:
    """The one for this computer."""
    if WINDOWS:
        from core.win.awake import Awake as ForWindows
        return ForWindows(tell, log)
    return Awake(tell, log)


def wait_for(test, seconds: float, step: float = .2) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if test():
            return True
        time.sleep(step)
    return False
