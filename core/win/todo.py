"""Reminders and to-dos on a PC, in config/reminders.json.

A reminder with a date is also handed to the Windows Task Scheduler, so it
pops up on time whether or not Jarvis is running. Same functions and answers
as actions/apple_reminders.py, which hands over to these on Windows.
"""
from __future__ import annotations

import json
import subprocess
import threading
import uuid
from datetime import datetime, timedelta
from pathlib import Path

STORE = Path(__file__).resolve().parent.parent.parent / "config" / "reminders.json"
DEFAULT_LIST = "Reminders"
_MAX_LISTED = 40
_lock = threading.RLock()


def _load() -> list[dict]:
    try:
        data = json.loads(STORE.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except FileNotFoundError:
        return []
    except Exception as exc:
        STORE.replace(STORE.with_suffix(".damaged.json"))   # kept, not written over
        print(f"[Reminders] the list could not be read ({exc}); it was set aside")
        return []


def _save(items: list[dict]) -> None:
    STORE.parent.mkdir(parents=True, exist_ok=True)
    part = STORE.with_suffix(".part")
    part.write_text(json.dumps(items, indent=2, ensure_ascii=False), encoding="utf-8")
    part.replace(STORE)


def _open(items) -> list[dict]:
    return [r for r in items if not r.get("done")]


def _line(r: dict) -> str:
    due = f" — due {r['due']}" if r.get("due") else ""
    return f"- {r['title']}{due} [{r['list']}]"


def _notify_at(title: str, dt: datetime) -> str:
    """Name of the scheduled task, or ''."""
    from actions import reminder as rem
    task = f"JARVISReminder_{uuid.uuid4().hex[:12]}"
    try:
        script = rem._write_notify_script(task, rem._sanitise(title), "windows")
        return rem._schedule_windows(dt, task, script, title)
    except Exception as exc:
        print(f"[Reminders] no pop-up for this one: {exc}")
        return ""


def _unschedule(r: dict) -> None:
    if not r.get("task"):
        return
    try:
        subprocess.run(["schtasks", "/Delete", "/TN", r["task"], "/F"], capture_output=True, timeout=15,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        (Path.home() / ".jarvis" / "reminders" / f"{r['task']}.py").unlink(missing_ok=True)
    except Exception:
        pass


def _find(items: list[dict], query: str) -> dict | None:
    q = query.strip().lower()
    pending = _open(items)
    return (next((r for r in pending if r["title"].lower() == q), None)
            or next((r for r in pending if q in r["title"].lower()), None))


def reminders_lists() -> str:
    counts: dict[str, int] = {}
    for r in _open(_load()):
        counts[r["list"]] = counts.get(r["list"], 0) + 1
    return "\n".join(f"{n} ({c} open)" for n, c in sorted(counts.items())) or "No reminder lists found."


def reminders_open(list_name: str | None = None, days_ahead: int | None = None) -> str:
    items = _open(_load())
    if list_name:
        items = [r for r in items if r["list"].lower() == list_name.lower()]
    if days_ahead:
        until = f"{datetime.now() + timedelta(days=int(days_ahead)):%Y-%m-%d %H:%M}"
        items = [r for r in items if not r.get("due") or r["due"] <= until]
    items.sort(key=lambda r: (not r.get("due"), r.get("due") or ""))
    out = [_line(r) for r in items[:_MAX_LISTED]]
    if len(items) > _MAX_LISTED:
        out.append(f"…and {len(items) - _MAX_LISTED} more.")
    return "\n".join(out) or "Nothing open."


def reminders_add(title: str, due: str | None = None, notes: str | None = None,
                  list_name: str | None = None) -> str:
    from actions.apple_reminders import _parse
    if not title:
        return "Please provide the reminder text."
    dt = _parse(due) if due else None
    if due and dt is None:
        return "Please give the due date as YYYY-MM-DD HH:MM (or YYYY-MM-DD)."
    r = {"id": uuid.uuid4().hex[:10], "title": title.strip(), "notes": notes or "",
         "list": (list_name or DEFAULT_LIST).strip(), "due": f"{dt:%Y-%m-%d %H:%M}" if dt else "",
         "done": False, "task": ""}
    if dt and dt > datetime.now():
        r["task"] = _notify_at(r["title"], dt)
    with _lock:
        _save(_load() + [r])
    when = f" for {dt:%a %d %b %H:%M}" if dt else ""
    missed = "" if not dt or r["task"] else " Windows wouldn't schedule a pop-up for it, so it's only on the list."
    return f"Reminder added{when}: {r['title']}.{missed}"


def _finish(query: str, keep: bool, ask: str, did: str) -> str:
    if not query:
        return ask
    with _lock:
        items = _load()
        r = _find(items, query)
        if r is None:
            return f'No open reminder matching "{query}".'
        _unschedule(r)
        if keep:
            r["done"], r["task"] = True, ""
        else:
            items.remove(r)
        _save(items)
    return f"{did}: {r['title']}"


def reminders_complete(query: str) -> str:
    return _finish(query, True, "Which reminder should be marked done?", "Done")


def reminders_delete(query: str) -> str:
    return _finish(query, False, "Which reminder should be deleted?", "Deleted")


def reminders_search(query: str) -> str:
    if not query:
        return "Please provide a search query."
    q = query.lower()
    hits = [r for r in _load() if q in r["title"].lower() or q in r.get("notes", "").lower()]
    return "\n".join(_line(r) + (" (done)" if r.get("done") else "") for r in hits[:_MAX_LISTED]) \
        or f'No reminders matching "{query}".'
