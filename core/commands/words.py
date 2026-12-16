"""Names speech recognition has never seen, and the fixes for what it makes of them.

The list (apps, contacts, note titles, saved places) goes to the recogniser as
custom words. What still comes out wrong is matched back afterwards: learned
fixes first, then a close match on contact names, only in the places where a
name belongs ("text a mad" -> "text Ahmad").
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from rapidfuzz import fuzz, process

CONFIG = Path(__file__).resolve().parents[2] / "config"
FIXES = CONFIG / "heard_fixes.json"
MOST = 120                                           # words handed to the recogniser
_NAME_AT = re.compile(r"^(text|message|call|facetime|ring|tell|ask|imessage)\s+(.+)$", re.I)


def contacts() -> list[str]:
    out = []
    for f in ("contacts.json", "people.json"):
        try:
            d = json.loads((CONFIG / f).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        out += [str(k) for k in d] if isinstance(d, dict) else [str(x.get("name", "")) for x in d if isinstance(x, dict)]
    return [n for n in dict.fromkeys(out) if n.strip()]


def vocabulary() -> list[str]:
    from actions import maps_core
    from core.fast import apps, notes
    out = contacts()                                 # not "Jarvis": boosted, it came out as "Jarv vis"
    try:
        out += [p.title() for p in maps_core.places()]
    except Exception:
        pass
    plain = {"notes", "mail", "music", "messages", "photos", "maps", "books", "home", "news", "stocks", "clock", "weather"}
    out += [Path(p).stem for k, p in apps.installed().items() if k not in plain and "/System/" not in p]
    out += [t for t in notes.titles() if len(t.split()) <= 3]
    return [w for w in dict.fromkeys(w.strip() for w in out) if 3 <= len(w) <= 40 and not w.isdigit()][:MOST]


def fixes() -> dict[str, str]:
    try:
        return json.loads(FIXES.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def learn(pairs: list[tuple[str, str]]) -> int:
    """Turn corrections into fixes: the part that differs between what was heard and what was meant."""
    d, new = fixes(), 0
    for heard, meant in pairs:
        a, b = heard.lower().split(), meant.split()
        bl = [w.lower() for w in b]
        i = 0
        while i < min(len(a), len(b)) and a[i] == bl[i]:
            i += 1
        j = 0
        while j < min(len(a), len(b)) - i and a[-1 - j] == bl[-1 - j]:
            j += 1
        x, y = " ".join(a[i:len(a) - j]), " ".join(b[i:len(b) - j])
        # Only a mishearing: the two must sound alike, or the user simply changed their mind.
        if x and y and len(x) > 2 and fuzz.ratio(x.replace(" ", ""), y.lower().replace(" ", "")) >= 55 and d.get(x) != y:
            d[x] = y
            new += 1
    if new:
        FIXES.parent.mkdir(parents=True, exist_ok=True)
        FIXES.write_text(json.dumps(d, indent=1, ensure_ascii=False), encoding="utf-8")
    return new


# Mishearings anybody's voice produces for words used here all the time.
_USUAL = ((re.compile(r"^\W*jar (?:of|in) (?:vis|this|the vase)\b", re.I), "Jarvis"),
          (re.compile(r"\bjarv+\W?v?[aeiou]s\b", re.I), "Jarvis"),
          (re.compile(r"\b(my|the) (\w{3,}?)(notes?)\b(?=\W*$|,)", re.I), r"\1 \2 \3"),
          (re.compile(r"\b(my|the|a|new|this|that|\w+) nodes?(?=\W*$|,| called| saying)", re.I), r"\1 note"),
          (re.compile(r"^\W*(?:stock|stob|stopp)\W*$", re.I), "stop"))


def fix(text: str, names: list[str] | None = None) -> str:
    for pat, good in _USUAL:
        text = pat.sub(good, text)
    for heard, meant in fixes().items():
        text = re.sub(rf"\b{re.escape(heard)}\b", lambda _m: meant, text, flags=re.I)
    m = _NAME_AT.match(text)
    if not m:
        return text
    names = contacts() if names is None else names
    if not names:
        return text
    rest = m[2].split()
    if any(" ".join(rest[:n]).lower() in (x.lower() for x in names) for n in (1, 2, 3)):
        return text
    best = (0.0, 1, "")
    for n in (1, 2):                                 # "a mad" is two words for one name
        said = "".join(rest[:n]).lower()
        hit = process.extractOne(said, {x: x.lower().replace(" ", "") for x in names}, scorer=fuzz.ratio)
        first = process.extractOne(said, {x: x.lower().split()[0] for x in names}, scorer=fuzz.ratio)
        for h in (hit, first):
            if h and h[1] > best[0]:
                best = (h[1], n, h[2])
    return f"{m[1]} {' '.join([best[2], *rest[best[1]:]])}" if best[0] >= 78 and len(rest) >= best[1] else text
