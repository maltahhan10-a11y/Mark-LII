"""The log that teaches: what was heard, which skill ran, how long each stage took,
and whether the user corrected it.

One line of JSON per command in config/logs/commands.jsonl, on this Mac only and
never in git. From it come the timing numbers, which skills usually follow which,
and once a week the corrections become new word fixes.
"""
from __future__ import annotations

import json
import re
import statistics
import threading
import time
from collections import Counter, defaultdict
from pathlib import Path

FILE = Path(__file__).resolve().parents[2] / "config" / "logs" / "commands.jsonl"
KEEP = 5000                                          # lines; the older half is dropped beyond this
CHAIN_S = 120                                        # commands this close together count as following each other
STAGES = ("heard", "understood", "acted", "spoke")   # ms after the user stopped talking
_lock = threading.Lock()
_WRONG = re.compile(r"^\W*(?:no\b|not that|wrong|that's not|i said|i meant|undo that)", re.I)


def write(row: dict) -> None:
    row = {"at": round(time.time(), 1), **row}
    with _lock:
        FILE.parent.mkdir(parents=True, exist_ok=True)
        with open(FILE, "a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
        FILE.chmod(0o600)
        if FILE.stat().st_size > KEEP * 400:
            lines = FILE.read_text(encoding="utf-8").splitlines()
            if len(lines) > KEEP:
                FILE.write_text("\n".join(lines[-KEEP // 2:]) + "\n", encoding="utf-8")


def rows(last: int = KEEP) -> list[dict]:
    try:
        lines = FILE.read_text(encoding="utf-8").splitlines()[-last:]
    except OSError:
        return []
    out = []
    for line in lines:
        try:
            out.append(json.loads(line))
        except ValueError:
            pass
    return out


def is_correction(said: str) -> bool:
    return bool(_WRONG.match(said or ""))


def usual_next(after: str, data: list[dict] | None = None) -> dict[str, float]:
    """After this skill, how often each other one came next (0 to 1). Corrected commands do not count."""
    data = rows(2000) if data is None else data
    seen: dict[str, Counter] = defaultdict(Counter)
    for a, b in zip(data, data[1:]):
        if a.get("skill") and b.get("skill") and b["at"] - a["at"] <= CHAIN_S and b.get("ok", True) and not b.get("corrected"):
            seen[a["skill"]][b["skill"]] += 1
    c = seen.get(after)
    total = sum(c.values()) if c else 0
    return {k: v / total for k, v in c.items()} if total >= 3 else {}


def timing(data: list[dict] | None = None) -> dict[str, dict]:
    """Typical and slow (95th percentile) time of each stage, split by how it was routed."""
    data = rows(500) if data is None else data
    out: dict[str, dict] = {}
    for by in sorted({r.get("by") or "?" for r in data}):
        got = {}
        for st in STAGES:
            v = sorted(r["ms"][st] for r in data if (r.get("by") or "?") == by and (r.get("ms") or {}).get(st) is not None)
            if v:
                got[st] = {"typical": round(statistics.median(v)), "slow": round(v[min(len(v) - 1, int(len(v) * .95))]), "n": len(v)}
        if got:
            out[by] = got
    return out


def lessons(data: list[dict] | None = None) -> list[tuple[str, str]]:
    """(what was heard, what was meant) pairs: a command the user corrected, then said again and it worked."""
    data = rows(3000) if data is None else data
    out = []
    for a, b in zip(data, data[1:]):
        if a.get("corrected") and b.get("ok") and not b.get("corrected") and b["at"] - a["at"] < 60:
            heard, meant = str(a.get("heard") or ""), str(b.get("heard") or "")
            if heard and meant and heard.lower() != meant.lower() and len(heard.split()) <= 10:
                out.append((heard, meant))
    return out
