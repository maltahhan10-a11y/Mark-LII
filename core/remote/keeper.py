"""Keeps JARVIS running in the background, and starts him again when he stops or freezes.

    python -m core.remote.keeper plist     show the login item
    python -m core.remote.keeper write     save it, and say how to switch it on
    python -m core.remote.keeper remove    delete the file, and say how to switch it off
    python -m core.remote.keeper run       what the login item runs

The keeper opens Jarvis.app rather than Python itself: macOS gives the microphone, Accessibility and
automation permissions to the app, and a script started at login is refused them without a word.
Quitting JARVIS on purpose is respected until the next login; anything else brings him back.
On Windows the login item is the one the installer offers, pointed at the keeper instead.
"""
from __future__ import annotations

import os
import plistlib
import signal
import subprocess
import sys
import time
from pathlib import Path

from core.remote import health

ROOT = Path(__file__).resolve().parents[2]
LABEL = "com.markii.jarvis"
PLIST = Path.home() / "Library" / "LaunchAgents" / f"{LABEL}.plist"
APP = Path.home() / "Applications" / "Jarvis.app"
LOGS = Path.home() / "Library" / "Logs" / "MarkII"
WINDOWS = sys.platform == "win32"
EVERY_S, MISSES, GRACE_S, SETTLED_S = 30, 3, 120, 600


def plist() -> dict:
    return {"Label": LABEL, "ProgramArguments": [str(ROOT / "venv" / "bin" / "python"), "-u", "-m", "core.remote.keeper", "run"],
            "WorkingDirectory": str(ROOT), "RunAtLoad": True, "KeepAlive": {"SuccessfulExit": False}, "ThrottleInterval": 15,
            "ProcessType": "Interactive", "StandardOutPath": str(LOGS / "out.log"), "StandardErrorPath": str(LOGS / "err.log")}


def pids() -> list[int]:
    """Every JARVIS that is open, whoever started it."""
    if WINDOWS:
        import psutil
        me, out = os.getpid(), []
        for p in psutil.process_iter(["pid", "name", "cmdline"]):
            line = p.info["cmdline"] or []
            if p.info["pid"] != me and (p.info["name"] or "").lower() in ("jarvis.exe", "pythonw.exe", "python.exe") and (
                    any(a.replace("/", "\\").lower().endswith("main.py") for a in line[1:4]) or (len(line) == 1 and "jarvis" in p.info["name"].lower())):
                out.append(p.info["pid"])
        return out
    r = subprocess.run(["/usr/bin/pgrep", "-f", f"{ROOT}/main.py"], capture_output=True, text=True)
    return [int(p) for p in r.stdout.split()]


def open_app() -> subprocess.Popen:
    """-W: this stays until JARVIS has gone. -g: nothing comes to the front."""
    if WINDOWS:
        from core.win import program
        return subprocess.Popen([program(), "-X", "utf8", str(ROOT / "main.py"), "--background"], cwd=ROOT, env={**os.environ, health.KEPT: "1"})
    return subprocess.Popen(["/usr/bin/open", "-W", "-g", "--env", f"{health.KEPT}=1", "-a", str(APP), "--args", "--background"])


def left_on_purpose() -> bool:
    from core import crash_guard
    return not crash_guard.STATE.exists()             # he tidies this away when he is told to quit


def end_him(wait=time.sleep) -> None:
    if WINDOWS:
        import psutil
        him = [psutil.Process(p) for p in pids() if psutil.pid_exists(p)]
        for p in him:
            p.terminate()
        psutil.wait_procs(him, timeout=10)
        return
    for sig in (signal.SIGTERM, signal.SIGKILL):
        for p in pids():
            try:
                os.kill(p, sig)
            except OSError:
                pass
        for _ in range(20):
            if not pids():
                return
            wait(.5)


class Keeper:
    def __init__(self, start=open_app, ask=health.ask, end=end_him, on_purpose=left_on_purpose, wait=time.sleep, clock=time.monotonic, log=print):
        self._start, self._ask, self._end, self._on_purpose, self._wait, self._clock, self._log = start, ask, end, on_purpose, wait, clock, log
        self.leaving = False

    def run(self) -> None:
        """Until JARVIS is told to quit, or the keeper is."""
        pause = 2
        while not self.leaving:
            born = self._clock()
            frozen = self._mind(self._start(), born)
            if self.leaving or (not frozen and self._on_purpose()):
                return
            pause = 2 if self._clock() - born > SETTLED_S else min(60, pause * 2)
            self._log(f"[Keeper] JARVIS {'froze' if frozen else 'stopped'}. Starting him again in {pause} s.")
            self._wait(pause)

    def _mind(self, app, born: float) -> bool:
        """True when he had to be ended because he no longer answered."""
        missed, asked = 0, born
        while app.poll() is None:
            self._wait(1)
            now = self._clock()
            if now - born < GRACE_S or now - asked < EVERY_S:
                continue
            asked = now
            missed = 0 if self._ask() else missed + 1
            if missed >= MISSES:
                self._end()
                return True
        return False


def _run() -> int:
    folder = ROOT / "config" / "remote"; folder.mkdir(parents=True, exist_ok=True)
    lock = (folder / "keeper.lock").open("w")
    try:
        if WINDOWS:
            import msvcrt
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        print("[Keeper] already running")
        return 0
    if not WINDOWS and not APP.exists():
        print(f"[Keeper] {APP} is not there. Build it with tools/build_app.sh")
        return 0
    while pids():                                     # opened by hand: two would fight over the microphone
        time.sleep(30)
    k = Keeper()

    def leave(*_):
        k.leaving = True
        end_him()
    for s in (signal.SIGTERM, signal.SIGINT):
        signal.signal(s, leave)
    k.run()
    return 0


def _login_item(on: bool) -> str:
    """Windows' Run key for this user. Returns what it now starts."""
    import winreg

    from core.win import program
    line = f'"{program()}" -X utf8 "{ROOT / "tools" / "keep.py"}"' if on else f'"{program()}"'
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run") as k:
        winreg.SetValueEx(k, "JARVIS_AI", 0, winreg.REG_SZ, line)
    return line


def main() -> int:
    what = sys.argv[1] if len(sys.argv) > 1 else "plist"
    if WINDOWS and what in ("write", "remove"):
        print(f"At your next sign-in Windows starts:\n  {_login_item(what == 'write')}")
        return 0
    if WINDOWS and what == "plist":
        what = "help"
    if what == "run":
        return _run()
    domain = f"gui/{getattr(os, 'getuid', int)()}"
    if what == "plist":
        print(plistlib.dumps(plist()).decode())
    elif what == "write":
        if not APP.exists():
            print(f"Build the app first: tools/build_app.sh\n({APP} is not there.)")
            return 1
        LOGS.mkdir(parents=True, exist_ok=True); PLIST.parent.mkdir(parents=True, exist_ok=True)
        PLIST.write_bytes(plistlib.dumps(plist()))
        print(f"Saved {PLIST}. Nothing has been started. To switch it on:\n\n  launchctl bootstrap {domain} {PLIST}\n\nTo switch it off for good:\n\n  launchctl bootout {domain}/{LABEL}")
    elif what == "remove":
        PLIST.unlink(missing_ok=True)
        print(f"Deleted the file. If it is running, stop it with:\n\n  launchctl bootout {domain}/{LABEL}")
    else:
        print(__doc__)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
