"""Apple Notes without searching Notes.

Finding a note by name inside Notes takes seconds once there are a few hundred.
JARVIS keeps a list of titles and ids of his own, matches what was said against
that, and talks to Notes only by id. The list is fetched in one trip, refreshed
when it is old or a name is not in it, and never contains a note's text.

Adding to a note appends. Through the scripting interface a note's text can only
be replaced whole, which drops pictures and turns checklists into plain lists, so
that is done only for notes with nothing to lose; the others get the text typed
at the end through Accessibility.
"""
from __future__ import annotations

import html
import json
import sys
import threading
import time
from pathlib import Path

from rapidfuzz import fuzz, process

from core import scripts

STORE = Path(__file__).resolve().parents[2] / "config" / "cache" / "notes_index.json"
FRESH_S = 600                                   # a list this young is used as it is
SURE, CLOSE = 80, 8                             # score a name needs; lead over the runner-up to not ask

_lock = threading.RLock()
_index: dict[str, dict] = {}                    # id -> {"title", "when"}
_read_at = 0.0

_ALL = '''on go()
tell application "Notes"
set out to {}
set {i, n, d} to {id, name, modification date} of notes
repeat with k from 1 to count of i
set end of out to {item k of i, item k of n, (item k of d) as «class isot» as string}
end repeat
return out
end tell
end go'''
_OPEN = '''on go(i)
tell application "Notes"
show note id i
activate
end tell
return "ok"
end go'''
_NEW = '''on go(t, b, f)
tell application "Notes"
if f is "" then
set n to make new note with properties {body:b}
else
set n to make new note at folder f with properties {body:b}
end if
return {id of n, name of n}
end tell
end go'''
_READ = '''on go(i)
tell application "Notes" to return plaintext of note id i
end go'''
_LOOK = '''on go(i)
tell application "Notes"
set n to note id i
if password protected of n then return {"locked", "0"}
return {body of n, (count of attachments of n) as text}
end tell
end go'''
_WRITE = '''on go(i, b)
tell application "Notes" to set body of note id i to b
return "ok"
end go'''


class NotFound(LookupError):
    """No note by that name. `near` holds the closest titles."""

    def __init__(self, said: str, near: list[str]):
        super().__init__(f"I can't find a note called {said}." + (f" The closest is {near[0]}." if near else ""))
        self.near = near


class Unsure(LookupError):
    """Two notes fit equally well."""

    def __init__(self, titles: list[str]):
        super().__init__(f"Do you mean {titles[0]} or {titles[1]}?")
        self.titles = titles


def _load() -> None:
    global _index, _read_at
    if _index or not STORE.exists():
        return
    try:
        d = json.loads(STORE.read_text(encoding="utf-8"))
        _index = d["notes"]
        _read_at = time.monotonic() - max(0.0, time.time() - d["at"])
    except (OSError, ValueError, KeyError):
        pass


def _save() -> None:
    STORE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STORE.with_suffix(".tmp")
    tmp.write_text(json.dumps({"at": time.time(), "notes": _index}, ensure_ascii=False), encoding="utf-8")
    tmp.chmod(0o600)
    tmp.replace(STORE)


def _windows() -> bool:
    """On a PC notes are plain files (core/win/notes.py); a note's id is its path."""
    return sys.platform == "win32"


def refresh() -> int:
    """Read every title, id and date in one trip. Returns how many changed."""
    global _index, _read_at
    if _windows():
        from core.win import notes as files
        new = {str(p): {"title": p.stem, "when": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(p.stat().st_mtime))} for p in files._all()}
    else:
        rows = [r.split("\t") for r in scripts.run(_ALL, timeout=60).split("\n") if r]
        new = {r[0]: {"title": r[1], "when": r[2]} for r in rows if len(r) == 3}
    with _lock:
        changed = sum(1 for k, v in new.items() if _index.get(k) != v) + sum(1 for k in _index if k not in new)
        _index, _read_at = new, time.monotonic()
        if changed or not STORE.exists():
            _save()
    return changed


def titles() -> list[str]:
    """Known titles, for the custom word list. Never opens Notes."""
    with _lock:
        _load()
        return [n["title"] for n in _index.values()]


def _best(said: str) -> list[tuple[str, float, str]]:
    names = {k: v["title"].lower() for k, v in _index.items()}
    s = said.lower().strip()
    got = process.extract(s, names, scorer=fuzz.WRatio, limit=12)
    # Same score: the exact title first, then the one edited last.
    return sorted(((k, sc + (20 if t == s else 0), _index[k]["when"]) for t, sc, k in got),
                  key=lambda r: (r[1], r[2]), reverse=True)


def find(said: str) -> tuple[str, str]:
    """(id, title) of the note meant. Raises NotFound or Unsure."""
    with _lock:
        _load()
        old = time.monotonic() - _read_at > FRESH_S
        hits = _best(said) if _index else []
        if not _index or (old and (not hits or hits[0][1] < 95)):
            refresh()
            hits = _best(said)
        if not hits or hits[0][1] < SURE:
            raise NotFound(said, [_index[h[0]]["title"] for h in hits[:2]])
        first = _index[hits[0][0]]["title"]
        rivals = [h for h in hits[1:] if _index[h[0]]["title"] != first]
        if hits[0][1] < 95 and rivals and hits[0][1] - rivals[0][1] < CLOSE:
            raise Unsure([first, _index[rivals[0][0]]["title"]])
        return hits[0][0], first


def open_note(said: str) -> str:
    i, title = find(said)
    if _windows():
        from core import opener
        return f"Opened {title}." if opener.open_path(i) else f"{title} would not open."
    scripts.run(_OPEN, i)
    return f"Opened {title}."


def read(said: str) -> str:
    i, title = find(said)
    if _windows():
        from core.win import notes as files
        return f"{title}\n{files._text(Path(i))}"
    return f"{title}\n{scripts.run(_READ, i)}"


def _html(text: str) -> str:
    return "".join(f"<div>{html.escape(line) or '<br>'}</div>" for line in str(text).split("\n"))


def create(title: str, body: str = "", folder: str = "") -> str:
    title = " ".join(str(title or body or "New note").split())[:120]
    if _windows():
        from core.win import notes as files
        files.create_note(title, body, folder or None)
        refresh()
        return f"Created {title}."
    out = scripts.run(_NEW, title, f"<div><h1>{html.escape(title)}</h1></div>" + (_html(body) if body else ""), folder)
    i, _, name = out.partition("\n")
    with _lock:
        _load()
        _index[i] = {"title": name or title, "when": time.strftime("%Y-%m-%dT%H:%M:%S")}
        _save()
    return f"Created {name or title}."


def _plain(body: str, attachments: str) -> bool:
    """Would putting this body back, longer, lose anything?"""
    low = body.lower()
    return attachments == "0" and not any(t in low for t in ("<ul", "<ol", "<table", "<img", "<object"))


def append(said: str, text: str) -> str:
    text = str(text or "").strip()
    if not text:
        return "What should I add?"
    i, title = find(said)
    if _windows():
        from core.win import notes as files
        files.append_note(title, text)
        return f"Added to {title}."
    out = scripts.run(_LOOK, i)
    body, _, attachments = out.rpartition("\n")
    if body == "locked":
        return f"{title} is locked, so I can't add to it."
    if _plain(body, attachments.strip()):
        scripts.run(_WRITE, i, body + _html(text))
    else:
        _type_at_end(i, text)
    with _lock:
        if i in _index:
            _index[i]["when"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    return f"Added to {title}."


def _type_at_end(i: str, text: str) -> None:
    """Put the text after the last character of the open note, touching nothing before it."""
    from core import ax
    if not ax.trusted():
        raise scripts.ScriptError("that note has a list or pictures, and adding to it safely needs the Accessibility "
                                  "permission (System Settings, Privacy & Security, Accessibility)")
    scripts.run(_OPEN, i)
    import AppKit
    end = time.monotonic() + 3
    while time.monotonic() < end:
        apps = AppKit.NSRunningApplication.runningApplicationsWithBundleIdentifier_("com.apple.Notes")
        if apps and ax.insert_at_end(int(apps[0].processIdentifier()), "\n" + text):
            return
        time.sleep(0.1)
    raise scripts.ScriptError("Notes did not let me type into that note")


def search(query: str, limit: int = 8) -> str:
    """By title, from the local list: instant."""
    with _lock:
        _load()
        if not _index or time.monotonic() - _read_at > FRESH_S:
            refresh()
        got = process.extract(query.lower(), {k: v["title"].lower() for k, v in _index.items()},
                              scorer=fuzz.WRatio, limit=limit, score_cutoff=70)
        return "\n".join(_index[k]["title"] for _t, _s, k in got)
