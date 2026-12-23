"""Finding and starting programs, without typing into the Start menu.

The Start menu's own list (the AppsFolder) holds every installed program,
classic and Store alike, each with an id Windows can launch directly. It is
read once in the background and kept, so "open Spotify" is one call instead of
three seconds of simulated typing.
"""
from __future__ import annotations

import difflib
import os
import re
import threading
import time

from core.win import IS_WIN

_index: list[tuple[str, str]] = []                   # (name, AppUserModelID)
_read_at = 0.0
_lock = threading.Lock()
_MAX_AGE = 1800.0
_SKIP = re.compile(r"\b(uninstall|readme|help|documentation|release notes|website)\b", re.I)


def _read() -> list[tuple[str, str]]:
    from core.win import com
    folder = com.create("Shell.Application").NameSpace("shell:AppsFolder")
    items = folder.Items()
    out = []
    for i in range(items.Count):
        it = items.Item(i)
        name, ident = str(it.Name or ""), str(it.Path or "")
        if name and ident and not _SKIP.search(name):
            out.append((name, ident))
    return out


def installed(fresh: bool = False) -> list[tuple[str, str]]:
    global _index, _read_at
    with _lock:
        if fresh or not _index or time.monotonic() - _read_at > _MAX_AGE:
            try:
                _index = _read()
                _read_at = time.monotonic()
            except Exception as exc:
                print(f"[Apps] could not list programs: {exc}")
        return _index


def warm() -> None:
    if IS_WIN:
        threading.Thread(target=installed, daemon=True, name="app-index").start()


def _words(s: str) -> list[str]:
    return re.findall(r"[a-z0-9+#]+", s.lower())


def match(query: str, apps: list[tuple[str, str]]) -> tuple[str, str] | None:
    """The program `query` means: exact name, then a name starting with it,
    then every word present, then a near miss for a misheard name."""
    q = " ".join(_words(query))
    if not q:
        return None
    named = [(" ".join(_words(n)), n, i) for n, i in apps]
    want = set(q.split())
    for test in (lambda k: k == q, lambda k: k.replace(" ", "") == q.replace(" ", ""),
                 lambda k: k.startswith(q + " "), lambda k: want <= set(k.split()),
                 lambda k: len(q) > 3 and q in k):
        hits = [(len(k), n, i) for k, n, i in named if test(k)]
        if hits:
            _n, name, ident = min(hits)              # "Word" is Word, not "WordPad Extras Pack"
            return name, ident
    near = difflib.get_close_matches(q, [k for k, _n, _i in named], 1, 0.82)
    return next(((n, i) for k, n, i in named if near and k == near[0]), None)


def _start(target: str, args: str | None = None) -> bool:
    try:
        if args is None:
            os.startfile(target)
        else:
            os.startfile(target, "open", args)
        return True
    except OSError:
        return False


def launch(name: str, command: str = "", wait: float = 6.0) -> tuple[bool, str]:
    """Open or bring forward `name`. (did it work, the name it was found under).

    `command` is a known Windows target for it ("ms-settings:", "msedge").
    """
    from core.win import windows
    if command.endswith(":") or "://" in command:
        return _start(command), name
    hit = match(name, installed())
    label = hit[0] if hit else name
    running = windows.find(label)
    if running is not None and label.lower() in (running.title + " " + windows.app_name(running)).lower():
        if windows.focus(running.hwnd):
            return True, label
    before = {w.hwnd for w in windows.top_level()}
    ok = bool(hit) and _start(f"shell:AppsFolder\\{hit[1]}")
    # ShellExecute also knows App Paths, so "chrome" or "winword" work here.
    ok = ok or (bool(command) and _start(command)) or _start(name)
    if not ok:
        fresh = match(name, installed(fresh=True))   # installed since the list was read
        if fresh is None or not _start(f"shell:AppsFolder\\{fresh[1]}"):
            return False, name
        label = fresh[0]
    end = time.monotonic() + wait
    while time.monotonic() < end:                    # back the moment its window is there
        new = [w for w in windows.top_level() if w.hwnd not in before and w.pid != os.getpid()]
        if new or windows.find(label):
            break
        time.sleep(0.05)
    return True, label


def close(name: str) -> bool:
    from core.win import windows
    w = windows.find(name)
    if w is None:
        return False
    windows.close(w.hwnd)
    return True
