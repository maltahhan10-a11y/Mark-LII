"""Ears, voice and brain as background services that start at login and restart themselves.

    python -m core.services build       compile the helper (needed once, and after changing it)
    python -m core.services install     keep the three parts running from login
    python -m core.services uninstall   stop that; JARVIS then starts them himself when he opens
    python -m core.services status

They are per-user LaunchAgents. A part that crashes comes back after ten
seconds, so a broken one cannot spin. A part that this Mac cannot run leaves
cleanly and stays away. "hands" is never a service: see native/.../Hands.swift.
"""
from __future__ import annotations

import os
import plistlib
import subprocess
import sys
from pathlib import Path

from core import native

AGENTS = Path.home() / "Library" / "LaunchAgents"
PARTS = ("ears", "voice", "brain")
PAUSE_S = 10


def label(job: str) -> str:
    return f"com.jarvis.{job}"


def plist(job: str) -> dict:
    return {"Label": label(job),
            "ProgramArguments": [str(native.BINARY), job, "--socket", str(native.socket_path(job)), *native.part(job).options],
            "RunAtLoad": True, "KeepAlive": {"SuccessfulExit": False}, "ThrottleInterval": PAUSE_S, "ProcessType": "Interactive",
            "StandardOutPath": str(native.LOGS / f"{job}.log"), "StandardErrorPath": str(native.LOGS / f"{job}.log")}


def _ctl(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["launchctl", *args], capture_output=True, text=True)


def _domain() -> str:
    return f"gui/{os.getuid()}"


def installed(job: str) -> bool:
    return (AGENTS / f"{label(job)}.plist").exists()


def install() -> list[str]:
    if not native.built():
        raise native.Unavailable("build the helper first: python -m core.services build")
    for d in (AGENTS, native.LOGS, native.RUN):
        d.mkdir(parents=True, exist_ok=True)
    native.RUN.chmod(0o700)
    out = []
    for job in PARTS:
        f = AGENTS / f"{label(job)}.plist"
        _ctl("bootout", f"{_domain()}/{label(job)}")
        f.write_bytes(plistlib.dumps(plist(job)))
        r = _ctl("bootstrap", _domain(), str(f))
        out.append(f"{job}: {'running from login' if r.returncode == 0 else r.stderr.strip()}")
    return out


def uninstall() -> list[str]:
    out = []
    for job in PARTS:
        _ctl("bootout", f"{_domain()}/{label(job)}")
        f = AGENTS / f"{label(job)}.plist"
        out.append(f"{job}: {'removed' if f.exists() else 'was not installed'}")
        f.unlink(missing_ok=True)
    return out


def restart(job: str) -> None:
    if installed(job):
        _ctl("kickstart", "-k", f"{_domain()}/{label(job)}")
    else:
        native.part(job).stop()


def status() -> dict[str, dict]:
    """For the health panel. Never starts anything."""
    return {job: {**native.part(job).health(), "at_login": installed(job)} for job in (*PARTS, "hands")}


if __name__ == "__main__":
    what = sys.argv[1] if len(sys.argv) > 1 else "status"
    if what == "build":
        print("Built." if native.build() else "Not built.")
    elif what in ("install", "uninstall"):
        print("\n".join(install() if what == "install" else uninstall()))
    else:
        for name, h in status().items():
            print(f"{name:6} {'ok, ' + str(round(h.get('mb', 0))) + ' MB, ' + str(h.get('model')) if h.get('ok') else h.get('error')}"
                  f"{'  (from login)' if h['at_login'] else ''}")
