"""Settings in config/remote/settings.json (not in git); secrets only in the macOS Keychain, or in
the Credential Manager on Windows."""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading
from pathlib import Path

FOLDER = Path(__file__).resolve().parents[2] / "config" / "remote"
INBOX = Path.home() / "Jarvis Inbox"
BOT_SERVICE, SIRI_SERVICE = "markii-telegram", "markii-siri"
DEFAULTS = {"on": False,                  # nothing at all runs until this is switched on
            "user_id": 0,                 # the one Telegram account that may give orders
            "locked": False,              # /lock from the phone; only the hub unlocks
            "awake": True,                # keep the Mac awake while orders are on
            "voice": False,               # finish reports as a spoken voice note too
            "siri": True, "siri_port": 8765,
            "update_id": 0}
_lock = threading.RLock()


def load() -> dict:
    with _lock:
        try:
            got = json.loads((FOLDER / "settings.json").read_text(encoding="utf-8"))
            return {**DEFAULTS, **{k: v for k, v in got.items() if k in DEFAULTS}}
        except (OSError, ValueError, AttributeError):
            return dict(DEFAULTS)


def save(**changes) -> dict:
    with _lock:
        now = {**load(), **{k: v for k, v in changes.items() if k in DEFAULTS}}
        FOLDER.mkdir(parents=True, exist_ok=True)
        tmp = FOLDER / "settings.tmp"
        tmp.write_text(json.dumps(now, indent=2), encoding="utf-8")
        os.replace(tmp, FOLDER / "settings.json")
        return now


def secret(service: str) -> str:
    """One password from the Keychain, or "". It is never written into a file by JARVIS."""
    if sys.platform == "win32":
        from core.win import vault
        return vault.get(service).strip()
    try:
        r = subprocess.run(["/usr/bin/security", "find-generic-password", "-s", service, "-w"], capture_output=True, text=True, timeout=10)
        return r.stdout.strip() if r.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def keep_secret(service: str, value: str) -> None:
    """Windows only: what the user typed on the Phone page, straight into the Credential Manager."""
    from core.win import vault
    vault.put(service, value.strip())


_SECRETS = re.compile(r"(?<!\d)\d{6,12}:[A-Za-z0-9_-]{30,}|\bAIza[A-Za-z0-9_-]{30,}\b|\b(?:sk|ghp|gho|xox[abp])[-_][A-Za-z0-9_-]{16,}\b|(?i:(?:password|token|secret|api[_-]?key)\W{1,4})\S+")


def scrub(text: str) -> str:
    """Take anything that looks like a key out of text that leaves the Mac or reaches a log."""
    return _SECRETS.sub("[hidden]", str(text))
