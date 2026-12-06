"""The agent registry (Phase 3): who the specialists are and what they may do.

One source of truth for agent identity, model assignment, tools, permissions,
concurrency and stats. The orchestrator reads it to assign work; the command
center (Phase 4) reads it to draw cards and inspectors. Persisted as
config/agents.json so the user can create, edit, duplicate, disable and
remove agents without touching code.

Contract (frozen for Phase 4, see docs/ui/PHASE4_HANDOFF.md):
    list_agents() -> envelope dict
    get_agent(agent_id) -> agent dict | None
    update_agent(agent_id, patch) -> agent dict      # validated, bumps version
    create_agent(spec) / delete_agent(agent_id)       # system agents protected
    set_on_change(callback)                          # callback(version)

Rules enforced here:
  * `id` is snake_case and is exactly what Task.assigned_agents stores.
  * `model.provider_id` is one of the four core.inference providers.
  * tool/agent risk is SAFE | MONITORED | APPROVAL | BLOCKED (deny wins).
  * No secrets, prompts or keys ever live in this file -- instructions are a
    reference name only.
  * Writes are atomic (tmp + replace) and validated; a bad patch raises
    ValueError and leaves the store untouched.
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
from pathlib import Path
from typing import Callable, Optional

BASE_DIR = Path(__file__).resolve().parent.parent
STORE = BASE_DIR / "config" / "agents.json"

SCHEMA_VERSION = 1
RISK_LEVELS = ("SAFE", "MONITORED", "APPROVAL", "BLOCKED")
PROVIDERS = ("lmstudio", "ollama", "mlx", "gemini")
_ID_RE = re.compile(r"^[a-z][a-z0-9_]{1,31}$")
_HEX_RE = re.compile(r"^#[0-9a-fA-F]{6}$")

# The eight specialists from the brief, with their restrained accents.
# `accent_hex` matches docs/ui/AGENTIC_COMMAND_CENTER.md exactly.
DEFAULTS: list[dict] = [
    {"id": "researcher", "short_code": "RES", "display_name": "Researcher",
     "role": "Web research, source verification, synthesis, citations",
     "accent_hex": "#5B8FF9"},
    {"id": "developer", "short_code": "DEV", "display_name": "Developer",
     "role": "Code generation, debugging, refactoring, testing, repo work",
     "accent_hex": "#8B7CF6"},
    {"id": "computer_operator", "short_code": "OPS", "display_name": "Computer Operator",
     "role": "Browser and desktop control, screen understanding, workflows",
     "accent_hex": "#2BB3C6"},
    {"id": "planner", "short_code": "PLN", "display_name": "Planner",
     "role": "Task decomposition, dependencies, scheduling, assignment",
     "accent_hex": "#C0C8D4"},
    {"id": "knowledge_manager", "short_code": "KNO", "display_name": "Knowledge Manager",
     "role": "Memory, knowledge organisation, retrieval, project history",
     "accent_hex": "#2AB7A5"},
    {"id": "security", "short_code": "SEC", "display_name": "Security",
     "role": "Permission evaluation, risk classification, sensitive approvals",
     "accent_hex": "#D9A441"},
    {"id": "personal_manager", "short_code": "PER", "display_name": "Personal Manager",
     "role": "Calendar, email, reminders, organisation, daily briefings",
     "accent_hex": "#6B8CAE"},
    {"id": "creative", "short_code": "CRE", "display_name": "Creative",
     "role": "Image, audio, video and design workflows",
     "accent_hex": "#C46BA8"},
]


def _default_agent(spec: dict) -> dict:
    return {
        **spec,
        "enabled": True,
        "model": {"provider_id": "lmstudio", "model_id": "qwen3-8b",
                  "route_task": "text"},
        "tools": [],
        "permissions": {"max_risk": "MONITORED", "can_write": False,
                        "can_execute": False, "can_network": True,
                        "requires_approval_for": []},
        "concurrency": {"max_parallel": 1, "running": 0},
        "health": {"status": "unknown", "checked_at": 0.0, "detail": ""},
        "current_task_ids": [],
        "stats": {"queued": 0, "running": 0, "completed": 0, "failed": 0,
                  "retries": 0, "last_active_at": 0.0},
        "instructions_ref": f"agents/{spec['id']}",
        "system": True,
        "updated_at": 0.0,
    }


def _default_doc() -> dict:
    return {
        "schema_version": SCHEMA_VERSION,
        "version": 1,
        "generated_at": time.time(),
        "orchestrator": {
            "id": "orchestrator", "display_name": "Orchestrator",
            "status": "idle", "queue_depth": 0, "active_task_ids": [],
            "updated_at": time.time(),
        },
        "agents": [_default_agent(dict(s)) for s in DEFAULTS],
    }


_lock = threading.RLock()
_cache: Optional[dict] = None
_stamp: Optional[tuple] = None
_on_change: Optional[Callable[[int], None]] = None


def set_on_change(cb: Optional[Callable[[int], None]]) -> None:
    global _on_change
    _on_change = cb


def _notify(version: int) -> None:
    if _on_change:
        try:
            _on_change(version)
        except Exception:
            pass


def _read() -> dict:
    """File on disk, validated; a missing or corrupt file yields the defaults.

    The defaults are NOT written until a mutation happens, so a fresh clone
    starts clean and an unreadable file is never silently overwritten.
    """
    global _cache, _stamp
    try:
        st = STORE.stat()
        stamp = (st.st_mtime, st.st_size)
    except OSError:
        stamp = None
    if _cache is not None and stamp == _stamp:
        return _cache
    with _lock:
        if stamp is not None:
            try:
                doc = json.loads(STORE.read_text(encoding="utf-8"))
                if not isinstance(doc, dict) or not isinstance(doc.get("agents"), list):
                    raise ValueError("bad agents.json shape")
                doc.setdefault("schema_version", SCHEMA_VERSION)
                doc.setdefault("version", 1)
                doc.setdefault("orchestrator", _default_doc()["orchestrator"])
            except Exception as e:
                print(f"[Agents] ⚠️ Could not read {STORE.name} ({e}) — using defaults")
                doc = _default_doc()
        else:
            doc = _default_doc()
        _cache, _stamp = doc, stamp
        return doc


def _write(doc: dict) -> None:
    global _cache, _stamp
    STORE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STORE.with_suffix(".tmp")
    tmp.write_text(json.dumps(doc, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(STORE)
    st = STORE.stat()
    _cache, _stamp = doc, (st.st_mtime, st.st_size)


def _validate_agent(a: dict) -> dict:
    """Normalise + check one agent. Raises ValueError on anything unsafe."""
    if not isinstance(a, dict):
        raise ValueError("agent must be an object")
    aid = str(a.get("id") or "")
    if not _ID_RE.match(aid):
        raise ValueError(f"invalid agent id {aid!r} (snake_case, starts with a letter)")
    name = str(a.get("display_name") or "").strip()
    if not name:
        raise ValueError(f"agent {aid}: display_name is required")
    accent = str(a.get("accent_hex") or "")
    if accent and not _HEX_RE.match(accent):
        raise ValueError(f"agent {aid}: accent_hex must be #RRGGBB")
    model = a.get("model") or {}
    if model.get("provider_id") not in PROVIDERS:
        raise ValueError(f"agent {aid}: provider_id must be one of {PROVIDERS}")
    perms = a.get("permissions") or {}
    if perms.get("max_risk") not in RISK_LEVELS:
        raise ValueError(f"agent {aid}: permissions.max_risk must be one of {RISK_LEVELS}")
    for t in a.get("tools") or []:
        if t.get("risk") not in RISK_LEVELS:
            raise ValueError(f"agent {aid}: tool {t.get('name')!r} risk must be one of {RISK_LEVELS}")
    conc = a.get("concurrency") or {}
    if int(conc.get("max_parallel", 1)) < 1:
        raise ValueError(f"agent {aid}: max_parallel must be >= 1")
    for k in ("enabled", "tools", "permissions", "concurrency", "health",
              "current_task_ids", "stats", "instructions_ref"):
        if k not in a:
            raise ValueError(f"agent {aid}: missing field {k!r}")
    return a


def _envelope(doc: dict) -> dict:
    return {
        "schema_version": doc.get("schema_version", SCHEMA_VERSION),
        "version": doc.get("version", 1),
        "generated_at": doc.get("generated_at", time.time()),
        "orchestrator": doc.get("orchestrator", {}),
        "agents": doc.get("agents", []),
    }


def list_agents() -> dict:
    return _envelope(_read())


def get_agent(agent_id: str) -> Optional[dict]:
    for a in _read().get("agents", []):
        if a.get("id") == agent_id:
            return a
    return None


def _mutate(fn: Callable[[dict], None]) -> dict:
    with _lock:
        doc = json.loads(json.dumps(_read()))  # private copy
        fn(doc)
        doc["version"] = int(doc.get("version", 1)) + 1
        doc["generated_at"] = time.time()
        _write(doc)
        _notify(doc["version"])
        return _envelope(doc)


def update_agent(agent_id: str, patch: dict) -> dict:
    """Apply a validated patch. Protected fields cannot be changed."""
    if not isinstance(patch, dict):
        raise ValueError("patch must be an object")

    def apply(doc: dict) -> None:
        for a in doc["agents"]:
            if a.get("id") != agent_id:
                continue
            if "id" in patch and patch["id"] != agent_id:
                raise ValueError("agent id is immutable")
            if "system" in patch:
                raise ValueError("'system' is managed by the registry")
            merged = {**a, **patch}
            merged["updated_at"] = time.time()
            _validate_agent(merged)
            a.clear()
            a.update(merged)
            return
        raise ValueError(f"unknown agent {agent_id!r}")

    return _mutate(apply)


def create_agent(spec: dict) -> dict:
    """Add a custom agent from a partial spec (defaults fill the rest)."""
    base = _default_agent({"short_code": "CUS", "display_name": "Custom",
                           "role": "", "accent_hex": "#7DD3FC", **spec})
    base["system"] = False

    def apply(doc: dict) -> None:
        if any(a.get("id") == base["id"] for a in doc["agents"]):
            raise ValueError(f"agent {base['id']!r} already exists")
        _validate_agent(base)
        doc["agents"].append(base)

    _mutate(apply)
    return get_agent(base["id"])


def delete_agent(agent_id: str) -> bool:
    """Remove a custom agent. System agents can only be disabled."""
    removed = {"ok": False}

    def apply(doc: dict) -> None:
        for i, a in enumerate(doc["agents"]):
            if a.get("id") != agent_id:
                continue
            if a.get("system"):
                raise ValueError(f"{agent_id!r} is a system agent — disable it instead")
            del doc["agents"][i]
            removed["ok"] = True
            return
        raise ValueError(f"unknown agent {agent_id!r}")

    _mutate(apply)
    return bool(removed["ok"])


def set_orchestrator_state(status: str, queue_depth: int = 0,
                           active_task_ids: Optional[list] = None) -> dict:
    def apply(doc: dict) -> None:
        o = doc.setdefault("orchestrator", _default_doc()["orchestrator"])
        o.update(status=status, queue_depth=int(queue_depth),
                 active_task_ids=list(active_task_ids or []),
                 updated_at=time.time())

    return _mutate(apply)["orchestrator"]


def record_outcome(agent_id: str, ok: bool, latency_ms: float = 0.0) -> Optional[dict]:
    """Update stats after a task. Best effort; never raises."""
    try:
        a = get_agent(agent_id)
        if a is None:
            return None
        s = dict(a.get("stats") or {})
        s["running"] = max(0, int(s.get("running", 0)) - 1)
        if ok:
            s["completed"] = int(s.get("completed", 0)) + 1
        else:
            s["failed"] = int(s.get("failed", 0)) + 1
        s["last_active_at"] = time.time()
        if latency_ms:
            n = int(s.get("completed", 0)) + int(s.get("failed", 0))
            prev = float(s.get("avg_ms", 0.0)) * max(0, n - 1)
            s["avg_ms"] = round((prev + latency_ms) / max(1, n), 1)
        return update_agent(agent_id, {"stats": s})
    except Exception:
        return None
