"""Open, quit, hide and switch Mac apps by name, in this process, in milliseconds.

`open -a` and "quit app" scripts each start a process; NSWorkspace does the same
job directly. Names are matched against what is really installed, so "vs code",
"whats app" and "no its" all find the app that was meant.
"""
from __future__ import annotations

import os
import re
import sys
import threading
import time
from pathlib import Path

from rapidfuzz import fuzz, process

_FOLDERS = ("/Applications", "/Applications/Utilities", "/System/Applications", "/System/Applications/Utilities",
            "~/Applications", "~/Applications/Chrome Apps.localized", "/System/Library/CoreServices/Finder.app")
_REFRESH_S = 300
# What people say that the app is not called.
ALIASES = {"chrome": "Google Chrome", "google": "Google Chrome", "vs code": "Visual Studio Code", "vscode": "Visual Studio Code",
           "code": "Visual Studio Code", "word": "Microsoft Word", "excel": "Microsoft Excel", "powerpoint": "Microsoft PowerPoint",
           "teams": "Microsoft Teams", "edge": "Microsoft Edge", "outlook": "Microsoft Outlook", "settings": "System Settings",
           "system preferences": "System Settings", "preferences": "System Settings", "activity monitor": "Activity Monitor",
           "task manager": "Activity Monitor", "zoom": "zoom.us", "file explorer": "Finder", "files": "Finder",
           "imessage": "Messages", "texts": "Messages", "email": "Mail", "browser": "Safari", "itunes": "Music",
           "apple music": "Music", "terminal": "Terminal", "brave": "Brave Browser", "calculator": "Calculator",
           "ملاحظات": "Notes", "سفاري": "Safari", "الموسيقى": "Music", "الرسائل": "Messages", "الاعدادات": "System Settings"}

_lock = threading.Lock()
_apps: dict[str, str] = {}                       # lower-case name -> path
_read_at = 0.0


def installed(refresh: bool = False) -> dict[str, str]:
    global _apps, _read_at
    with _lock:
        if _apps and not refresh and time.monotonic() - _read_at < _REFRESH_S:
            return _apps
        found: dict[str, str] = {}
        for folder in _FOLDERS:
            p = Path(folder).expanduser()
            if p.suffix == ".app":
                found.setdefault(p.stem.lower(), str(p))
                continue
            try:
                entries = list(os.scandir(p))
            except OSError:
                continue
            for e in entries:
                if e.name.endswith(".app"):
                    found.setdefault(e.name[:-4].lower(), e.path)
                elif e.is_dir() and not e.name.startswith("."):       # one level of folders: Adobe, Python...
                    try:
                        for q in os.scandir(e.path):
                            if q.name.endswith(".app"):
                                found.setdefault(q.name[:-4].lower(), q.path)
                    except OSError:
                        pass
        _apps, _read_at = found, time.monotonic()
        return _apps


def _clean(name: str) -> str:
    name = re.sub(r"[^\w\s.+&'-]", " ", str(name or "").lower())
    return re.sub(r"\b(the|my|app|application|program|please)\b", " ", name).strip(" .'-")


def find(name: str, at_least: float = 80.0) -> tuple[str, str, float] | None:
    """(app name, path, how sure 0-100) for what was said, or None."""
    have = installed()
    whole = re.sub(r"\W", "", str(name or "").lower())
    for key in have:                                      # "whats app", before "app" is dropped as a filler word
        if whole and re.sub(r"\W", "", key) == whole:
            return Path(have[key]).stem, have[key], 100.0
    said = " ".join(_clean(name).split())
    if not said:
        return None
    alias = ALIASES.get(said)
    if alias and alias.lower() in have:
        return alias, have[alias.lower()], 100.0
    squashed = said.replace(" ", "")
    for key in have:
        if key == said or key.replace(" ", "") == squashed:
            return Path(have[key]).stem, have[key], 100.0
    # "no its" -> notes: compare without spaces too, because that is how names get misheard.
    best = process.extractOne(said, have.keys(), scorer=fuzz.ratio)
    tight = process.extractOne(squashed, {k: k.replace(" ", "") for k in have}, scorer=fuzz.ratio)
    key, score = (tight[2], tight[1]) if tight and (not best or tight[1] > best[1]) else (best[0], best[1])
    if score < at_least and len(said) >= 4:               # "photoshop" in "adobe photoshop 2026"
        inside = [k for k in have if re.search(rf"\b{re.escape(said)}\b", k)]
        if inside:
            key, score = min(inside, key=len), 90.0
    return (Path(have[key]).stem, have[key], score) if score >= at_least else None


def _running(path: str):
    import AppKit
    for a in AppKit.NSWorkspace.sharedWorkspace().runningApplications():
        u = a.bundleURL()
        if u is not None and os.path.realpath(str(u.path())) == os.path.realpath(path):
            return a
    return None


def open_app(name: str) -> str:
    if sys.platform != "darwin":
        from actions.open_app import open_app as slow
        return slow({"app_name": name})
    hit = find(name)
    if hit is None:
        return f"There is no app called {name} on this Mac."
    import AppKit
    from Foundation import NSURL
    conf = AppKit.NSWorkspaceOpenConfiguration.configuration()
    conf.setActivates_(True)
    AppKit.NSWorkspace.sharedWorkspace().openApplicationAtURL_configuration_completionHandler_(
        NSURL.fileURLWithPath_(hit[1]), conf, None)
    return f"Opened {hit[0]}."


def quit_app(name: str) -> str:
    """Ask it to quit, as Cmd-Q would: unsaved work still gets its own question."""
    hit = find(name)
    if hit is None:
        return f"There is no app called {name} on this Mac."
    app = _running(hit[1])
    if app is None:
        return f"{hit[0]} is not open."
    if app.processIdentifier() == os.getpid():
        return "That is me. Say shut down if you want me to stop."
    return f"Closed {hit[0]}." if app.terminate() else f"{hit[0]} would not close."


def hide_app(name: str) -> str:
    hit = find(name)
    app = _running(hit[1]) if hit else None
    if app is None:
        return f"{hit[0] if hit else name} is not open."
    app.hide()
    return f"Hid {hit[0]}."


def open_apps() -> list[str]:
    import AppKit
    return sorted(str(a.localizedName()) for a in AppKit.NSWorkspace.sharedWorkspace().runningApplications()
                  if a.activationPolicy() == AppKit.NSApplicationActivationPolicyRegular)


def open_url(url: str) -> None:
    """In the user's own browser, with their own logins."""
    if not re.match(r"^(https?|maps|facetime|tel|mailto|shortcuts|spotify|music):", url, re.I):
        raise ValueError("not a web address")
    if sys.platform == "darwin":
        import AppKit
        from Foundation import NSURL
        if AppKit.NSWorkspace.sharedWorkspace().openURL_(NSURL.URLWithString_(url)):
            return
    import webbrowser
    webbrowser.open(url)
