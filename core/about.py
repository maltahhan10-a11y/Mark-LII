"""The "about me" file and the common-sense rules: two short notes the user can edit.

memory/about_me.md     facts JARVIS should always know, one "key: value" a line
memory/common_sense.md plain rules, like "Notes means Apple Notes"

Both are read into every prompt. They stay on this Mac and out of git.
"""
from __future__ import annotations

import sys
from pathlib import Path

FOLDER = Path(__file__).resolve().parent.parent / "memory"
ABOUT, RULES = FOLDER / "about_me.md", FOLDER / "common_sense.md"
WINDOWS = sys.platform == "win32"
LIMIT = 1500                                        # characters of each that reach a prompt

DEFAULT_RULES = """# Common sense
One rule a line. JARVIS reads these before every answer.

- Notes means Apple Notes. Reminders means Apple Reminders. Calendar means the Mac's Calendar.
- Flights without a date: this weekend. Flights without a starting place: my home airport.
- The weekend is Friday and Saturday.
- "Text" means iMessage unless I name another app.
- "Play" something means music, unless I say video or YouTube.
- "This", "that" and "it" mean what is selected, or else what is in the front window.
- If I only say an app's name, open it.
"""
if WINDOWS:
    DEFAULT_RULES = DEFAULT_RULES.replace("Notes means Apple Notes. Reminders means Apple Reminders. Calendar means the Mac's Calendar.",
                                          "Notes, reminders and the calendar mean my own on this PC.").replace(
                                              '"Text" means iMessage unless', '"Text" means a message through my phone or WhatsApp unless')
_seen: dict[Path, tuple[float, str]] = {}


def _read(path: Path) -> str:
    try:
        stamp = path.stat().st_mtime
    except OSError:
        return ""
    if path not in _seen or _seen[path][0] != stamp:
        _seen[path] = (stamp, path.read_text(encoding="utf-8", errors="replace"))
    return _seen[path][1]


def _lines(path: Path) -> list[str]:
    return [l.strip(" -*\t") for l in _read(path).splitlines() if l.strip() and not l.lstrip().startswith("#")]


def get(key: str) -> str:
    """The value of "key: value" in the about file, or ""."""
    for line in _lines(ABOUT):
        k, sep, v = line.partition(":")
        if sep and k.strip().lower() == key.lower():
            return v.strip()
    return ""


def set_fact(key: str, value: str) -> None:
    ensure()
    lines = _read(ABOUT).splitlines()
    new = f"- {key}: {value}"
    for i, line in enumerate(lines):
        if line.strip(" -*\t").lower().startswith(key.lower() + ":"):
            lines[i] = new
            break
    else:
        lines.append(new)
    ABOUT.write_text("\n".join(lines) + "\n", encoding="utf-8")


def ensure() -> None:
    """Create both files the first time, from what is already known."""
    FOLDER.mkdir(exist_ok=True)
    if not RULES.exists():
        RULES.write_text(DEFAULT_RULES, encoding="utf-8")
    if not ABOUT.exists():
        from core import models
        cfg = models.config()
        name = cfg.get("owner_name") or cfg.get("user_name") or ""
        ABOUT.write_text("# About me\nOne fact a line, as \"key: value\". JARVIS reads this before every answer.\n\n"
                         f"- name: {name}\n- home city: \n- home airport: \n- how I like answers: short\n", encoding="utf-8")


def prompt() -> str:
    """Both files as one block for a prompt, empty values left out."""
    facts = [l for l in _lines(ABOUT) if not l.endswith(":") and not l.startswith("One fact")]
    rules = [l for l in _lines(RULES) if not l.startswith("One rule")]
    out = ""
    if facts:
        out += "About the user:\n" + "\n".join(facts)[:LIMIT]
    if rules:
        out += "\nCommon sense:\n" + "\n".join(rules)[:LIMIT]
    return out.strip()
