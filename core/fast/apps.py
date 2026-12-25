"""Open, quit, hide and switch apps by name, in this process, in milliseconds.

`open -a` and "quit app" scripts each start a process; NSWorkspace does the same
job directly. Names are matched against what is really installed, so "vs code",
"whats app" and "no its" all find the app that was meant. On Windows the list is
the Start menu's own (core/win/apps.py) and a "path" is the program's id there.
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
_WINDOWS = {"chrome": "Google Chrome", "google": "Google Chrome", "vs code": "Visual Studio Code", "vscode": "Visual Studio Code",
            "code": "Visual Studio Code", "word": "Word", "microsoft word": "Word", "microsoft excel": "Excel",
            "microsoft powerpoint": "PowerPoint", "teams": "Microsoft Teams", "edge": "Microsoft Edge", "browser": "Microsoft Edge",
            "outlook": "Outlook", "email": "Outlook", "mail": "Outlook", "system settings": "Settings", "preferences": "Settings",
            "activity monitor": "Task Manager", "finder": "File Explorer", "files": "File Explorer", "explorer": "File Explorer",
            "zoom": "Zoom Workplace", "command prompt": "Command Prompt", "cmd": "Command Prompt", "powershell": "Windows PowerShell",
            "store": "Microsoft Store", "music": "Spotify", "whatsapp": "WhatsApp", "sticky notes": "Sticky Notes",
            "snipping tool": "Snipping Tool", "الاعدادات": "Settings", "الموسيقى": "Spotify"}
WINDOWS = sys.platform == "win32"
if WINDOWS:
    ALIASES = _WINDOWS
HERE = "PC" if WINDOWS else "Mac"

_lock = threading.Lock()
_apps: dict[str, str] = {}                       # lower-case name -> path
_names: dict[str, str] = {}                      # on Windows: the same name as it is written
_read_at = 0.0
_again: threading.Thread | None = None


def _name(key: str, have: dict[str, str]) -> str:
    return _names.get(key) or Path(have[key]).stem


def installed(refresh: bool = False) -> dict[str, str]:
    """Every program by name. A list that has grown old is used as it is and read again behind the scenes:
    this is asked while someone is speaking, and Windows can take a second over it."""
    global _again
    if _apps and not refresh:
        if time.monotonic() - _read_at >= _REFRESH_S and not (_again and _again.is_alive()):
            _again = threading.Thread(target=_read, args=(True,), daemon=True, name="app-list")
            _again.start()
        return _apps
    return _read(refresh)


def _read(refresh: bool = False) -> dict[str, str]:
    global _apps, _read_at
    with _lock:
        if _apps and not refresh and time.monotonic() - _read_at < _REFRESH_S:
            return _apps
        found: dict[str, str] = {}
        if WINDOWS:
            from core.win import apps as win
            for name, ident in win.installed(fresh=refresh):
                found.setdefault(name.lower(), ident)
                _names.setdefault(name.lower(), name)
            _apps, _read_at = found, time.monotonic()
            return _apps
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
            return _name(key, have), have[key], 100.0
    said = " ".join(_clean(name).split())
    if not said:
        return None
    alias = ALIASES.get(said)
    if alias and alias.lower() in have:
        return alias, have[alias.lower()], 100.0
    squashed = said.replace(" ", "")
    for key in have:
        if key == said or key.replace(" ", "") == squashed:
            return _name(key, have), have[key], 100.0
    # "no its" -> notes: compare without spaces too, because that is how names get misheard.
    if not have:
        return None
    best = process.extractOne(said, have.keys(), scorer=fuzz.ratio)
    tight = process.extractOne(squashed, {k: k.replace(" ", "") for k in have}, scorer=fuzz.ratio)
    key, score = (tight[2], tight[1]) if tight and (not best or tight[1] > best[1]) else (best[0], best[1])
    if score < at_least and len(said) >= 4:               # "photoshop" in "adobe photoshop 2026"
        inside = [k for k in have if re.search(rf"\b{re.escape(said)}\b", k)]
        if inside:
            key, score = min(inside, key=len), 90.0
    return (_name(key, have), have[key], score) if score >= at_least else None


def _running(path: str):
    import AppKit
    for a in AppKit.NSWorkspace.sharedWorkspace().runningApplications():
        u = a.bundleURL()
        if u is not None and os.path.realpath(str(u.path())) == os.path.realpath(path):
            return a
    return None


def _window(name: str):
    from core.win import windows
    w = windows.find(name)
    return w if w is not None and w.pid != os.getpid() else None


def open_app(name: str) -> str:
    if WINDOWS and (hit := find(name)):
        from core.win import apps as win
        return f"Opened {hit[0]}." if win.launch(hit[0], wait=2.5)[0] else f"{hit[0]} would not open."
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
        if WINDOWS and _window(name) is not None:        # running, but not in the Start menu
            hit = (name, "", 100.0)
        else:
            return f"There is no app called {name} on this {HERE}."
    if WINDOWS:
        return _quit_windows(hit[0])
    app = _running(hit[1])
    if app is None:
        return f"{hit[0]} is not open."
    if app.processIdentifier() == os.getpid():
        return "That is me. Say shut down if you want me to stop."
    return f"Closed {hit[0]}." if app.terminate() else f"{hit[0]} would not close."


def _quit_windows(name: str) -> str:
    """Ask every window of it to close, as its X would: unsaved work still gets its own question."""
    from core.win import windows
    w = _window(name)
    if w is None:
        return f"{name} is not open."
    program = windows.exe_of(w.pid).lower()
    for other in windows.top_level():
        # A shared host process ("explorer", Store apps) only loses the window that was meant.
        if other.hwnd == w.hwnd or (program and not program.endswith(("explorer.exe", "applicationframehost.exe"))
                                    and windows.exe_of(other.pid).lower() == program):
            windows.close(other.hwnd)
    return f"Closed {name}."


def place_app(name: str, side: str) -> str:
    """A named app on the left or right half of the screen; opened first when it is not open."""
    hit = find(name)
    label = hit[0] if hit else name
    if not WINDOWS:
        said = open_app(label)
        if not said.startswith("Opened"):
            return said
        time.sleep(0.6)
        from actions.computer_settings import snap_left, snap_right
        (snap_left if side == "left" else snap_right)()
        return f"Put {label} on the {side}."
    from core.win import windows
    if _window(label) is None and not open_app(label).startswith("Opened"):
        return f"{label} would not open."
    end = time.monotonic() + 4
    while (w := _window(label)) is None and time.monotonic() < end:
        time.sleep(0.1)
    if w is None:
        return f"{label} is opening, but its window is not up yet. Say it again in a moment."
    return f"Put {label} on the {side}." if windows.place(w.hwnd, side) else f"{label} would not move."


def hide_app(name: str) -> str:
    hit = find(name)
    if WINDOWS:
        from core.win import windows
        w = _window(hit[0] if hit else name)
        if w is None:
            return f"{hit[0] if hit else name} is not open."
        windows.show(w.hwnd, "minimize")
        return f"Hid {hit[0] if hit else name}."
    app = _running(hit[1]) if hit else None
    if app is None:
        return f"{hit[0] if hit else name} is not open."
    app.hide()
    return f"Hid {hit[0]}."


def open_apps() -> list[str]:
    if WINDOWS:
        from core.win import windows
        seen = {windows.app_name(w) for w in windows.top_level() if w.pid != os.getpid()}
        return sorted((n for n in seen if n), key=str.lower)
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
    if WINDOWS:
        os.startfile(url)                            # an address checked above, never a command
        return
    import webbrowser
    webbrowser.open(url)
