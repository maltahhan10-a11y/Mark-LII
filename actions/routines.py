"""The `routine` tool: named step lists the user defines by voice.

    "Make a routine called study mode: open Notes, set volume to 20,
     start a 25-minute focus session"            -> create
    "Study mode" / "run study mode"             -> run
    "Run good morning every weekday at 7:30"     -> create/schedule with time

A routine is plain-language steps, not code. Running one hands the steps
back to the live model, which carries them out with its ordinary tools --
so every existing safeguard (Touch ID confirms, the guardian, self_dev's
rails) applies to a routine exactly as it does to a spoken command, and a
routine can never do anything the user could not have asked for directly.

Stored in config/routines.json. Scheduled runs live in core.scheduler.
"""
from __future__ import annotations

import json
import re
import threading
import time
from pathlib import Path

from core import scheduler as sch
from core.timefmt import strf

BASE_DIR = Path(__file__).resolve().parent.parent
STORE = BASE_DIR / "config" / "routines.json"
MAX_STEPS = 12
MAX_STEP_CHARS = 240
_lock = threading.Lock()


def _load(path: Path | None = None) -> dict:
    path = path or STORE                               # read at call time, so tests can point it elsewhere
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save(data: dict, path: Path | None = None) -> None:
    path = path or STORE
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def _key(name: str) -> str:
    return " ".join(re.sub(r"[^\w\s'-]", " ", str(name or "")).lower().split())[:48]


def split_steps(steps) -> list[str]:
    """A list, or one string split on newlines / ';' / ' then ' / numbered items."""
    if isinstance(steps, (list, tuple)):
        parts = [str(s) for s in steps]
    else:
        text = str(steps or "")
        text = re.sub(r"(?:^|\s)\d+[.)]\s+", "\n", text)
        parts = re.split(r"\n|;|\s+then\s+|,\s*and then\s+", text)
    out = []
    for s in parts:
        s = " ".join(s.split()).strip(" ,.-")
        if s:
            out.append(s[:MAX_STEP_CHARS])
    return out[:MAX_STEPS]


def find(name: str, data: dict | None = None) -> tuple[str, dict] | None:
    data = _load() if data is None else data
    k = _key(name)
    if not k:
        return None
    if k in data:
        return k, data[k]
    hits = [(n, r) for n, r in data.items() if k in n or n in k]
    return hits[0] if len(hits) == 1 else None


def run_text(name: str, routine: dict, scheduled: bool = False) -> str:
    """What the live model is told to do. Plain, ordered, bounded."""
    steps = "\n".join(f"{i}. {s}" for i, s in enumerate(routine.get("steps", []), 1))
    why = "It is scheduled for now." if scheduled else "The user asked for it."
    return (f"[ROUTINE: {routine.get('title') or name}] {why} Carry out these steps in order with your tools. "
            "Skip any step that cannot be done and keep going; ask only if a tool itself requires confirmation. "
            f"When finished, say one short line that it's done (mention anything skipped).\n{steps}")


def routine(parameters: dict | None = None, player=None) -> str:
    p = parameters or {}
    action = str(p.get("action") or "run").strip().lower()
    name = str(p.get("name") or "").strip()

    with _lock:
        data = _load()

        if action == "list":
            if not data:
                return "No routines yet. Say, for example, 'make a routine called study mode: ...'."
            sched = {i.label.lower(): i for i in sch.get().items("routine")}
            lines = []
            for k, r in sorted(data.items()):
                it = sched.get(k)
                when = f" (runs {it.repeat} at {it.at})" if it else ""
                lines.append(f"{r.get('title') or k}: {len(r.get('steps', []))} steps{when}")
            return "Routines: " + "; ".join(lines) + "."

        if action == "create":
            k = _key(name)
            steps = split_steps(p.get("steps"))
            if not k:
                return "What should the routine be called?"
            if not steps:
                return f"What should '{name}' do? Give me the steps."
            data[k] = {"title": name.strip()[:48], "steps": steps, "created": time.strftime("%Y-%m-%d"),
                       "runs": data.get(k, {}).get("runs", 0)}
            _save(data)
            msg = f"Saved routine '{name}' with {len(steps)} step{'s' * (len(steps) != 1)}."
            if p.get("time"):
                msg += " " + _schedule(k, p)
            return msg + f" Say '{name}' to run it."

        hit = find(name, data)

        if action == "run":
            if not hit:
                return f"I don't have a routine called '{name}'." + (
                    f" I have: {', '.join(r.get('title') or n for n, r in data.items())}." if data else "")
            k, r = hit
            r["runs"] = r.get("runs", 0) + 1
            r["last_run"] = time.strftime("%Y-%m-%d %H:%M")
            _save(data)
            return run_text(k, r)

        if not hit:
            return f"I don't have a routine called '{name}'."
        k, r = hit

        if action == "show":
            return f"{r.get('title') or k}: " + "; ".join(f"{i}) {s}" for i, s in enumerate(r["steps"], 1)) + "."
        if action == "delete":
            data.pop(k, None)
            _save(data)
            sch.get().cancel(k, "routine")
            return f"Deleted the '{r.get('title') or k}' routine."
        if action == "schedule":
            return _schedule(k, p)
        if action == "unschedule":
            hits = sch.get().cancel(k, "routine")
            return f"'{r.get('title') or k}' will no longer run on its own." if hits else "It wasn't scheduled."
    return f"Unknown routine action '{action}'."


def _schedule(k: str, p: dict) -> str:
    hm = sch.parse_clock(p.get("time", ""))
    if not hm:
        return "Give me a time like 07:30 to schedule it."
    it = sch.get().add_routine(k, *hm, p.get("repeat") or "daily")
    return f"It will run {it.repeat} at {strf(sch.datetime.fromtimestamp(it.due), '%-I:%M %p')}."
