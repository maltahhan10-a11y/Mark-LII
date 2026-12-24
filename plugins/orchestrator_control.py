"""Run the specialist agent team on a request, from a voice command.

"Start the agent team on ..." hands the request to core/orchestrator, which
plans a bounded task DAG, assigns it to the specialist agents in the registry
and executes it through the shared local inference service. The mission runs
on a background thread so the voice loop stays responsive; `status` reports
real task-engine state and `stop` cancels the remaining tasks.

This is a thin control surface, deliberately: planning, retries, verification
and persistence all live in core/orchestrator.py + core/task_engine.py, and
the Phase 4 command center reads the same SQLite events this prints.
"""
from __future__ import annotations

import threading
import time

from core import task_engine as te

PLUGIN = {
    "name": "orchestrator",
    "description": (
        "Runs the specialist agent team on a multi-step request. action='start' "
        "with request; 'status' for progress; 'stop' to cancel; 'agents' to list "
        "the team; 'tasks' for recent task states. Use for requests that need "
        "several steps or several specialists, not for one-shot commands."),
    "parameters": {"type": "OBJECT", "properties": {
        "action": {"type": "STRING",
                   "description": "start | status | stop | agents | tasks"},
        "request": {"type": "STRING", "description": "the job, in the user's words"},
    }, "required": ["action"]},
}

TERMINAL = frozenset({te.COMPLETED, te.FAILED, te.CANCELLED})
_state: dict = {"orch": None, "thread": None, "root": None, "started": 0.0}
_lock = threading.Lock()


def _orchestrator():
    """Built lazily so importing the plugin never loads models or SQLite."""
    from core.orchestrator import Orchestrator
    return Orchestrator()


def _say(player, msg: str) -> None:
    if player is not None:
        try:
            player.write_log(f"Jarvis: {msg}")
        except Exception:
            pass


def _busy() -> bool:
    th = _state.get("thread")
    return bool(th and th.is_alive())


def _root_scope(root: str) -> list[str]:
    """Root task plus every child id recorded in its plan metadata."""
    eng = te.get()
    t = eng.get(root)
    ids = [root]
    for p in (t.plan if t else []) or []:
        if isinstance(p, dict):
            ids.extend(p.get("orchestrator", {}).get("children") or [])
    return ids


def _mission(root: str, orch, player) -> None:
    try:
        orch.run_until_idle(max_iterations=300, poll_s=0.5)
    finally:
        eng = te.get()
        done = sum(1 for tid in _root_scope(root)
                   if (t := eng.get(tid)) and t.status == te.COMPLETED)
        total = len(_root_scope(root))
        _say(player, f"Agent team finished: {done}/{total} tasks verified complete.")
        with _lock:
            _state["thread"] = None


def run(parameters, player=None):
    p = parameters or {}
    action = str(p.get("action") or "status").strip().lower()
    eng = te.get()

    if action == "agents":
        try:
            from core import agent_registry as reg
            agents = reg.list_agents().get("agents") or []
        except Exception as e:
            return f"The agent registry is unavailable: {e}"
        if not agents:
            return "No agents are registered."
        return "The team: " + "; ".join(
            f"{a['display_name']} ({a['id']}, {a['model']['provider_id']}/{a['model']['model_id']}"
            f"{', disabled' if not a.get('enabled', True) else ''})" for a in agents)

    if action == "tasks":
        rows = [t for t in eng.list_tasks() if t.status not in TERMINAL][-12:]
        if not rows:
            return "No tasks are active."
        return "Active tasks: " + "; ".join(
            f"{t.id} {t.status} ({t.progress:.0%}) {t.objective[:60]}" for t in rows)

    if action == "status":
        if _busy():
            root = _state.get("root")
            t = eng.get(root) if root else None
            counts: dict[str, int] = {}
            for tid in _root_scope(root) if root else []:
                if (x := eng.get(tid)):
                    counts[x.status] = counts.get(x.status, 0) + 1
            state = f"mission {root} ({t.status if t else 'gone'})" if root else "running"
            return (f"The team is working: {state}; "
                    + ", ".join(f"{k} {v}" for k, v in sorted(counts.items())))
        if not _state.get("root"):
            return "No mission has run yet. Say 'start the agent team on' and the job."
        root = _state["root"]
        t = eng.get(root)
        return (f"Last mission {root} is {t.status if t else 'gone'}"
                + (f": {t.final_output[:200]}" if t and t.final_output else "."))

    if action == "stop":
        if not _busy() and not _state.get("root"):
            return "Nothing is running."
        root = _state.get("root")
        cancelled = 0
        for tid in _root_scope(root) if root else []:
            t = eng.get(tid)
            if t is not None and t.status not in TERMINAL:
                try:
                    eng.cancel(tid, "stopped by user")
                    cancelled += 1
                except Exception:
                    pass
        return f"Stopping the team: cancelled {cancelled} task(s)."

    request = str(p.get("request") or "").strip()
    if action == "start":
        if not request:
            return "What should the team work on?"
        if _busy():
            return "The team is still on the last mission -- ask for status, or stop it first."
        try:
            orch = _orchestrator()
            root = orch.submit(request)
        except Exception as e:
            return f"The team could not start: {e}"
        th = threading.Thread(target=_mission, args=(root, orch, player),
                              daemon=True, name="orchestrator-mission")
        with _lock:
            _state.update(orch=orch, thread=th, root=root, started=time.time())
        th.start()
        t = eng.get(root)
        return (f"The team is assembling on task {root} ({t.status if t else 'queued'}). "
                "I will report when the tasks are verified.")

    return f"Unknown action '{action}'. Use start, status, stop, agents or tasks."
