"""Multi-step tasks that worked, kept as a list of steps with blanks.

The first "find the cheapest usb c hub on amazon and put it in my shopping note"
is planned by Gemini. The steps that worked are saved with the parts that came
from the request cut out. The next request that differs only in those parts runs
the same steps with no planning. A step that fails drops back to planning, and a
recipe that fails twice in a row is forgotten.

Only steps made of the user's own words are kept. If a step used something found
on the way (a price, an address), it has to be found again, so that task is not
turned into a recipe.
"""
from __future__ import annotations

import json
import re
import threading
from dataclasses import dataclass
from pathlib import Path

from rapidfuzz import fuzz

FILE = Path(__file__).resolve().parents[2] / "config" / "recipes.json"
FITS = 88
_lock = threading.Lock()
# Steps that change nothing and can run side by side.
from_reading = frozenset({"web_search", "weather_report", "apple_native", "apple_reminders", "system_status", "maps", "world",
                          "public_data", "recall_memory", "journal"})


@dataclass
class Plan:
    name: str
    steps: list[dict]                                # {"tool", "args"}


def _load() -> dict:
    try:
        return json.loads(FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save(d: dict) -> None:
    FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, indent=1, ensure_ascii=False), encoding="utf-8")
    tmp.replace(FILE)


def _norm(s: str) -> str:
    return " ".join(re.sub(r"[^\w\s{}]", " ", s.lower()).split())


def _blank(request: str, steps: list[dict]) -> tuple[str, list[dict], list[str]] | None:
    """Cut the request's own words out of the steps. None when a step holds words from elsewhere."""
    said = _norm(request)
    shape, values, out = said, [], []
    for st in steps:
        args = {}
        for k, v in st["args"].items():
            if not isinstance(v, str) or k == "action" or not v.strip():
                args[k] = v
                continue
            n = _norm(v)
            if n and re.search(rf"\b{re.escape(n)}\b", said):
                if n not in values:
                    values.append(n)
                args[k] = "{%d}" % values.index(n)
            elif len(n.split()) <= 2 and len(n) < 24:
                args[k] = v                          # a setting, like "search" or "docx"
            else:
                return None
        out.append({"tool": st["tool"], "args": args})
    for i, v in sorted(enumerate(values), key=lambda x: -len(x[1])):
        shape = re.sub(rf"\b{re.escape(v)}\b", "{%d}" % i, shape, count=1)
    return shape, out, values


def keep(request: str, steps: list[dict]) -> str | None:
    """Remember a task that just succeeded. Returns its name, or None if it cannot be reused."""
    steps = [{"tool": s["tool"], "args": dict(s.get("args") or {})} for s in steps]
    if len(steps) < 2 or len(steps) > 10:
        return None
    if any(s["tool"] in ("screen_agent", "computer_control", "browser_control") for s in steps):
        return None                                  # tied to how a screen looked at the time
    got = _blank(request, steps)
    if got is None:
        return None
    shape, steps, _ = got
    with _lock:
        d = _load()
        d[shape] = {"steps": steps, "used": d.get(shape, {}).get("used", 0), "failed": 0}
        _save(d)
    return shape


def find(request: str) -> Plan | None:
    """The saved steps for this request with its own words put in, or None."""
    said = _norm(request)
    best: tuple[float, str, list[str]] | None = None
    for shape in _load():
        parts = re.split(r"(\{\d+\})", shape)
        order = [int(p[1:-1]) for p in parts if re.fullmatch(r"\{\d+\}", p)]
        pat = "".join("(.+?)" if re.fullmatch(r"\{\d+\}", p) else r"\s*" + r"\s+".join(map(re.escape, p.split())) + r"\s*" for p in parts)
        m = re.fullmatch(pat, said)
        if m:
            vals = [""] * (max(order) + 1 if order else 0)
            for i, v in zip(order, m.groups()):
                vals[i] = v.strip()
            if all(vals):
                score = 100 - len(order)
                if best is None or score > best[0]:
                    best = (score, shape, vals)
        elif not order and fuzz.ratio(said, shape) >= FITS and (best is None or best[0] < FITS):
            best = (fuzz.ratio(said, shape), shape, [])
    if best is None:
        return None
    _, shape, vals = best
    steps = [{"tool": s["tool"], "args": {k: re.sub(r"\{(\d+)\}", lambda m: vals[int(m[1])], v) if isinstance(v, str) else v
                                          for k, v in s["args"].items()}} for s in _load()[shape]["steps"]]
    return Plan(shape, steps)


def result(name: str, ok: bool) -> None:
    with _lock:
        d = _load()
        r = d.get(name)
        if r is None:
            return
        r["used"], r["failed"] = r["used"] + 1, 0 if ok else r["failed"] + 1
        if r["failed"] >= 2:
            del d[name]
        _save(d)


def groups(steps: list[dict]) -> list[list[dict]]:
    """Steps in order, with neighbours that only read put together to run at the same time."""
    out: list[list[dict]] = []
    for s in steps:
        if out and s["tool"] in from_reading and all(x["tool"] in from_reading for x in out[-1]):
            out[-1].append(s)
        else:
            out.append([s])
    return out
