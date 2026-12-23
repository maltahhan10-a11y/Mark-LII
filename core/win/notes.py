"""Notes on a PC: plain Markdown files in Documents\\Jarvis Notes.

Folders are folders. Everything opens in any editor, and OneDrive carries it
to the phone when Documents is synced. Same functions and answers as the Apple
Notes version in actions/apple_notes.py, which hands over to these on Windows.
"""
from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path


def root() -> Path:
    from core import models
    custom = str(models.config().get("notes_folder") or "").strip()
    d = Path(custom).expanduser() if custom else _documents() / "Jarvis Notes"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _documents() -> Path:
    from core.win import IS_WIN
    if IS_WIN:
        # The real place: OneDrive moves Documents without telling Path.home().
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                                r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders") as k:
                return Path(winreg.ExpandEnvironmentStrings(winreg.QueryValueEx(k, "Personal")[0]))
        except OSError:
            pass
    return Path.home() / "Documents"


def _filename(title: str) -> str:
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', " ", title)
    name = " ".join(name.split())[:100].rstrip(". ")
    if re.fullmatch(r"(?i)(con|prn|aux|nul|com\d|lpt\d)", name):
        name += " note"
    return name or "Note"


def _folder(name: str | None) -> Path | None:
    if not name:
        return root()
    want = name.strip().lower()
    return next((d for d in root().iterdir() if d.is_dir() and d.name.lower() == want), None)


def _all() -> list[Path]:
    files = [p for p in root().rglob("*") if p.suffix.lower() in (".md", ".txt") and p.is_file()]
    return sorted(files, key=lambda p: p.stat().st_mtime, reverse=True)


def _text(p: Path) -> str:
    return p.read_text(encoding="utf-8-sig", errors="replace")


def _line(p: Path) -> str:
    return f"{p.stem} | {datetime.fromtimestamp(p.stat().st_mtime):%Y-%m-%d %H:%M}"


def _find(title: str) -> Path | None:
    want, files = title.strip().lower(), _all()
    safe = _filename(title).lower()
    return (next((p for p in files if p.stem.lower() in (want, safe)), None)
            or next((p for p in files if want in p.stem.lower()), None))


def list_notes(folder: str | None = None, limit: int = 10) -> str:
    files = _all()
    if folder:
        d = _folder(folder)
        if d is None:
            return f'Error: Folder "{folder}" not found.'
        files = [p for p in files if d in p.parents]
    return "\n".join(_line(p) for p in files[:max(1, min(100, int(limit)))]) or "No notes found."


def read_note(title: str) -> str:
    if not title:
        return "Please provide a note title."
    p = _find(title)
    return f"{p.stem}\n---\n{_text(p)}" if p else f"Note not found: {title}"


def search_notes(query: str) -> str:
    if not query:
        return "Please provide a search query."
    q = query.lower()
    hits = [p for p in _all() if q in p.stem.lower() or q in _text(p).lower()][:20]
    return "\n".join(_line(p) for p in hits) or f'No notes matching "{query}" found.'


def create_note(title: str, body: str, folder: str | None = None) -> str:
    if not title:
        return "Please provide a note title."
    d = _folder(folder)
    if d is None:
        d = root() / _filename(folder)
        d.mkdir(exist_ok=True)
    name, p, n = _filename(title), d / f"{_filename(title)}.md", 2
    while p.exists():                                # never over an older note of the same name
        p, n = d / f"{name} {n}.md", n + 1
    p.write_text((body or "").rstrip() + "\n", encoding="utf-8")
    return f'Note "{p.stem}" created' + (f' in folder "{d.name}".' if folder else ".")


def append_note(title: str, body: str, folder: str | None = None) -> str:
    if not title:
        return "Which note should I write in?"
    if not body:
        return "What should I write in the note?"
    p = _find(title)
    if p is None:
        return create_note(title, body, folder)
    text = _text(p)
    p.write_text(text + ("" if text.endswith("\n") or not text else "\n") + body.rstrip() + "\n", encoding="utf-8")
    return f'Added to "{p.stem}".'


def list_folders() -> str:
    names = sorted(d.name for d in root().iterdir() if d.is_dir())
    return "\n".join(names) if names else "No folders yet; every note is in Jarvis Notes."
