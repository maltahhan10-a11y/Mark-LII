"""How many Gemini requests today, and when to stop before Google does.

The free tier allows roughly 500 Flash-Lite and 20 Flash requests a day for each
project (measured by others in September 2026; Google publishes no figures), so
JARVIS counts his own and stops at 400 and 15. Days roll over at midnight
Pacific, when the quota does.
"""
from __future__ import annotations

import json
import threading
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

FILE = Path(__file__).resolve().parent.parent / "config" / "cache" / "gemini_budget.json"
LIMITS = {"lite": 400, "flash": 15}
_lock = threading.Lock()


def kind(model: str) -> str:
    return "lite" if "lite" in str(model) else "flash"


def _today() -> str:
    return datetime.now(ZoneInfo("America/Los_Angeles")).date().isoformat()


def _load() -> dict:
    try:
        d = json.loads(FILE.read_text(encoding="utf-8"))
        return d if d.get("day") == _today() else {"day": _today()}
    except (OSError, ValueError):
        return {"day": _today()}


def limit(which: str) -> int:
    from core import models
    own = models.config().get("gemini_daily") or {}
    return int(own.get(which, LIMITS[which])) * max(1, len(models.api_keys()))


def spend(model: str) -> None:
    with _lock:
        d = _load()
        d[kind(model)] = d.get(kind(model), 0) + 1
        FILE.parent.mkdir(parents=True, exist_ok=True)
        FILE.write_text(json.dumps(d), encoding="utf-8")


def spent(which: str) -> None:
    """Google said 429 for the day: believe it over the count."""
    with _lock:
        d = _load()
        d[which] = max(d.get(which, 0), limit(which))
        FILE.parent.mkdir(parents=True, exist_ok=True)
        FILE.write_text(json.dumps(d), encoding="utf-8")


def left(which: str) -> int:
    return max(0, limit(which) - _load().get(which, 0))


def summary() -> dict:
    d = _load()
    return {k: {"used": d.get(k, 0), "limit": limit(k)} for k in LIMITS}
