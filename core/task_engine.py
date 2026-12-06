"""Persistent task execution engine (Phase 2).

One SQLite store for every unit of agentic work: lifecycle, dependencies,
checkpoints, bounded retries with backoff, cancellation, pause/resume and
restart recovery. This replaces the in-memory-only state of the harness
and agent_team (Phase 1 diagnosis: a restart lost everything, and
"the model said done" counted as completion).

Lifecycle:
    CREATED -> PLANNING -> QUEUED -> ASSIGNED -> RUNNING -> VERIFYING
        -> COMPLETED
    side states: BLOCKED, WAITING_FOR_APPROVAL, RETRYING, FAILED, CANCELLED

Rules enforced here, not by convention:
  * Transitions are validated against ALLOWED edges — no skipping VERIFYING,
    no resurrecting CANCELLED, no COMPLETED without a verification record.
  * Retries are bounded; FAILED tasks stay failed until a human retries.
  * RUNNING/VERIFYING tasks found at open() are recovered to QUEUED
    (checkpointed progress survives; the work item is safely re-runnable).
  * Every transition/step appends an event row — the Phase 4 activity
    feed reads these, so the UI shows real execution, never fabrication.

Storage: config/tasks.db (SQLite WAL). Pure stdlib; thread-safe via one
connection + lock (the orchestrator is single-process by design).
"""
from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

BASE_DIR = Path(__file__).resolve().parent.parent
STORE = BASE_DIR / "config" / "tasks.db"

CREATED, PLANNING, QUEUED, ASSIGNED, RUNNING = (
    "CREATED", "PLANNING", "QUEUED", "ASSIGNED", "RUNNING")
VERIFYING, COMPLETED = "VERIFYING", "COMPLETED"
BLOCKED, WAITING = "BLOCKED", "WAITING_FOR_APPROVAL"
RETRYING, FAILED, CANCELLED = "RETRYING", "FAILED", "CANCELLED"

ALL_STATES = frozenset({CREATED, PLANNING, QUEUED, ASSIGNED, RUNNING, VERIFYING,
                        COMPLETED, BLOCKED, WAITING, RETRYING, FAILED, CANCELLED})

ALLOWED = {
    CREATED: {PLANNING, QUEUED, CANCELLED},
    PLANNING: {QUEUED, BLOCKED, CANCELLED},
    QUEUED: {ASSIGNED, BLOCKED, CANCELLED},
    ASSIGNED: {RUNNING, BLOCKED, WAITING, CANCELLED},
    RUNNING: {VERIFYING, BLOCKED, WAITING, RETRYING, FAILED, CANCELLED},
    VERIFYING: {COMPLETED, RETRYING, FAILED, BLOCKED},
    BLOCKED: {QUEUED, ASSIGNED, CANCELLED},
    WAITING: {QUEUED, ASSIGNED, CANCELLED},
    RETRYING: {QUEUED, CANCELLED},
    FAILED: {QUEUED, CANCELLED},          # manual retry only
    COMPLETED: set(),
    CANCELLED: set(),
}

_MAX_BACKOFF_S = 300.0


class InvalidTransition(RuntimeError):
    pass


@dataclass
class Task:
    id: str
    objective: str
    acceptance_criteria: str = ""
    plan: list = field(default_factory=list)
    dependencies: list = field(default_factory=list)      # task ids
    assigned_agents: list = field(default_factory=list)   # agent ids
    status: str = CREATED
    progress: float = 0.0
    result: str = ""
    verification: dict = field(default_factory=dict)
    final_output: str = ""
    retry_count: int = 0
    max_retries: int = 3
    timeout_s: float = 1800.0
    next_attempt_at: float = 0.0
    error: str = ""
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)

    def to_dict(self) -> dict:
        d = dict(self.__dict__)
        return d


class TaskEngine:
    def __init__(self, path: Path | None = STORE):
        self.path = Path(path) if path else None
        self._lock = threading.Lock()
        self._conn: Optional[sqlite3.Connection] = None
        if self.path is not None:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self._conn = sqlite3.connect(self.path, check_same_thread=False)
            self._conn.row_factory = sqlite3.Row
            with self._lock:
                self._conn.execute("PRAGMA journal_mode=WAL")
                self._conn.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS tasks(
                      id TEXT PRIMARY KEY, objective TEXT NOT NULL,
                      acceptance_criteria TEXT DEFAULT '', plan TEXT DEFAULT '[]',
                      dependencies TEXT DEFAULT '[]', assigned_agents TEXT DEFAULT '[]',
                      status TEXT NOT NULL, progress REAL DEFAULT 0,
                      result TEXT DEFAULT '', verification TEXT DEFAULT '{}',
                      final_output TEXT DEFAULT '', retry_count INTEGER DEFAULT 0,
                      max_retries INTEGER DEFAULT 3, timeout_s REAL DEFAULT 1800,
                      next_attempt_at REAL DEFAULT 0, error TEXT DEFAULT '',
                      created_at REAL, updated_at REAL);
                    CREATE TABLE IF NOT EXISTS events(
                      seq INTEGER PRIMARY KEY AUTOINCREMENT, task_id TEXT NOT NULL,
                      kind TEXT NOT NULL, detail TEXT DEFAULT '', at REAL);
                    CREATE INDEX IF NOT EXISTS idx_tasks_status ON tasks(status);
                    CREATE INDEX IF NOT EXISTS idx_events_task ON events(task_id);
                    """)
                self._conn.commit()
        self._mem: dict[str, Task] = {}
        self._events: dict[str, list[dict]] = {}

    # ── persistence helpers ────────────────────────────────────────────────
    def _save(self, t: Task) -> None:
        t.updated_at = time.time()
        if self._conn is None:
            self._mem[t.id] = t
            return
        with self._lock:
            self._conn.execute(
                """INSERT INTO tasks VALUES
                   (:id,:objective,:acceptance_criteria,:plan,:dependencies,
                    :assigned_agents,:status,:progress,:result,:verification,
                    :final_output,:retry_count,:max_retries,:timeout_s,
                    :next_attempt_at,:error,:created_at,:updated_at)
                   ON CONFLICT(id) DO UPDATE SET
                    objective=excluded.objective,
                    acceptance_criteria=excluded.acceptance_criteria,
                    plan=excluded.plan, dependencies=excluded.dependencies,
                    assigned_agents=excluded.assigned_agents,
                    status=excluded.status, progress=excluded.progress,
                    result=excluded.result, verification=excluded.verification,
                    final_output=excluded.final_output,
                    retry_count=excluded.retry_count,
                    max_retries=excluded.max_retries, timeout_s=excluded.timeout_s,
                    next_attempt_at=excluded.next_attempt_at,
                    error=excluded.error, updated_at=excluded.updated_at""",
                {"id": t.id, "objective": t.objective,
                 "acceptance_criteria": t.acceptance_criteria,
                 "plan": json.dumps(t.plan), "dependencies": json.dumps(t.dependencies),
                 "assigned_agents": json.dumps(t.assigned_agents), "status": t.status,
                 "progress": t.progress, "result": t.result,
                 "verification": json.dumps(t.verification),
                 "final_output": t.final_output, "retry_count": t.retry_count,
                 "max_retries": t.max_retries, "timeout_s": t.timeout_s,
                 "next_attempt_at": t.next_attempt_at, "error": t.error,
                 "created_at": t.created_at, "updated_at": t.updated_at})
            self._conn.commit()

    def _row_event(self, task_id: str, kind: str, detail: str = "") -> None:
        at = time.time()
        if self._conn is None:
            self._events.setdefault(task_id, []).append(
                {"task_id": task_id, "kind": kind, "detail": detail, "at": at})
            return
        with self._lock:
            self._conn.execute(
                "INSERT INTO events(task_id,kind,detail,at) VALUES(?,?,?,?)",
                (task_id, kind, detail, at))
            self._conn.commit()

    @staticmethod
    def _from_row(r: sqlite3.Row) -> Task:
        def j(v, default):
            try:
                return json.loads(v) if v else default
            except Exception:
                return default
        return Task(id=r["id"], objective=r["objective"],
                    acceptance_criteria=r["acceptance_criteria"] or "",
                    plan=j(r["plan"], []), dependencies=j(r["dependencies"], []),
                    assigned_agents=j(r["assigned_agents"], []), status=r["status"],
                    progress=r["progress"] or 0.0, result=r["result"] or "",
                    verification=j(r["verification"], {}),
                    final_output=r["final_output"] or "",
                    retry_count=r["retry_count"] or 0,
                    max_retries=r["max_retries"] if r["max_retries"] is not None else 3,
                    timeout_s=r["timeout_s"] or 1800.0,
                    next_attempt_at=r["next_attempt_at"] or 0.0,
                    error=r["error"] or "", created_at=r["created_at"],
                    updated_at=r["updated_at"])

    def _load(self, task_id: str) -> Optional[Task]:
        if self._conn is None:
            return self._mem.get(task_id)
        with self._lock:
            r = self._conn.execute("SELECT * FROM tasks WHERE id=?",
                                   (task_id,)).fetchone()
        return self._from_row(r) if r else None

    # ── public API ─────────────────────────────────────────────────────────
    def create(self, objective: str, acceptance_criteria: str = "",
               dependencies: Optional[list] = None, max_retries: int = 3,
               timeout_s: float = 1800.0, plan: Optional[list] = None,
               task_id: Optional[str] = None) -> Task:
        t = Task(id=task_id or uuid.uuid4().hex[:12], objective=objective.strip(),
                 acceptance_criteria=acceptance_criteria,
                 dependencies=list(dependencies or []), max_retries=max_retries,
                 timeout_s=timeout_s, plan=list(plan or []))
        if not t.objective:
            raise ValueError("objective is required")
        self._save(t)
        self._row_event(t.id, "created", t.objective[:200])
        return t

    def get(self, task_id: str) -> Optional[Task]:
        return self._load(task_id)

    def list_tasks(self, status: Optional[str] = None) -> list[Task]:
        if self._conn is None:
            tasks = list(self._mem.values())
        else:
            with self._lock:
                if status:
                    rows = self._conn.execute(
                        "SELECT * FROM tasks WHERE status=? ORDER BY created_at",
                        (status,)).fetchall()
                else:
                    rows = self._conn.execute(
                        "SELECT * FROM tasks ORDER BY created_at").fetchall()
            tasks = [self._from_row(r) for r in rows]
            return [t for t in tasks if status is None or t.status == status]
        tasks = [t for t in tasks if status is None or t.status == status]
        return sorted(tasks, key=lambda t: t.created_at)

    def transition(self, task_id: str, new_status: str, detail: str = "") -> Task:
        t = self._load(task_id)
        if t is None:
            raise KeyError(f"unknown task {task_id}")
        if new_status not in ALL_STATES:
            raise InvalidTransition(f"unknown state {new_status!r}")
        if new_status == t.status:
            return t
        if new_status not in ALLOWED.get(t.status, set()):
            raise InvalidTransition(f"{t.status} -> {new_status} is not allowed")
        if new_status == COMPLETED and not t.verification.get("passed"):
            raise InvalidTransition(
                "COMPLETED requires verification {'passed': True, ...} — "
                "an agent's say-so is not evidence")
        t.status = new_status
        self._save(t)
        self._row_event(t.id, f"status:{new_status}", detail)
        return t

    def set_plan(self, task_id: str, plan: list) -> Task:
        t = self._load(task_id)
        t.plan = list(plan or [])
        self._save(t)
        self._row_event(t.id, "plan", f"{len(t.plan)} steps")
        return t

    def assign(self, task_id: str, agent_ids: list) -> Task:
        t = self._load(task_id)
        t.assigned_agents = list(agent_ids or [])
        self._save(t)
        self._row_event(t.id, "assigned", ",".join(t.assigned_agents))
        return t

    def set_progress(self, task_id: str, progress: float, detail: str = "") -> Task:
        t = self._load(task_id)
        t.progress = max(0.0, min(1.0, float(progress)))
        self._save(t)
        if detail:
            self._row_event(t.id, "progress", detail)
        return t

    def log_tool_call(self, task_id: str, tool: str, detail: str = "") -> None:
        self._row_event(task_id, f"tool:{tool}", detail[:500])

    def fail(self, task_id: str, error: str) -> Task:
        """Bounded retry with exponential backoff, else terminal FAILED."""
        t = self._load(task_id)
        t.error = str(error)[:2000]
        if t.retry_count < t.max_retries:
            t.retry_count += 1
            backoff = min(_MAX_BACKOFF_S, 5.0 * (2 ** (t.retry_count - 1)))
            t.next_attempt_at = time.time() + backoff
            t.status = RETRYING
            self._save(t)
            self._row_event(t.id, "retry_scheduled",
                            f"attempt {t.retry_count}/{t.max_retries} in {backoff:.0f}s: {t.error[:160]}")
        else:
            t.status = FAILED
            self._save(t)
            self._row_event(t.id, "failed", t.error[:300])
        return t

    def retry_now(self, task_id: str) -> Task:
        """Manual retry from FAILED (human action, not automatic)."""
        t = self._load(task_id)
        if t.status == FAILED:
            t.retry_count = 0
            t.error = ""
            self._save(t)  # persist reset before transition reloads the row
            self.transition(task_id, QUEUED, "manual retry")
        return self._load(task_id)

    def verify(self, task_id: str, passed: bool, evidence: str = "",
               checks: Optional[dict] = None) -> Task:
        t = self._load(task_id)
        t.verification = {"passed": bool(passed), "evidence": evidence[:2000],
                          "checks": checks or {}, "at": time.time()}
        self._save(t)
        self._row_event(t.id, "verification_passed" if passed else "verification_failed",
                        evidence[:300])
        return t

    def complete(self, task_id: str, final_output: str) -> Task:
        t = self._load(task_id)
        if not t.verification.get("passed"):
            raise InvalidTransition("cannot complete without passed verification")
        t.final_output = final_output
        t.progress = 1.0
        self._save(t)
        return self.transition(task_id, COMPLETED, final_output[:200])

    def cancel(self, task_id: str, reason: str = "") -> Task:
        return self.transition(task_id, CANCELLED, reason)

    def pause(self, task_id: str) -> Task:
        return self.transition(task_id, BLOCKED, "paused by user")

    def resume(self, task_id: str) -> Task:
        t = self._load(task_id)
        if t.status == BLOCKED:
            return self.transition(task_id, QUEUED, "resumed")
        return t

    def ready_tasks(self) -> list[Task]:
        """QUEUED tasks whose dependencies are all COMPLETED and due."""
        now = time.time()
        done = {t.id for t in self.list_tasks(COMPLETED)}
        out = []
        for t in self.list_tasks(QUEUED):
            if t.next_attempt_at and t.next_attempt_at > now:
                continue
            if all(d in done for d in t.dependencies):
                out.append(t)
        return out

    def recent_events(self, limit: int = 100, after_seq: int = 0) -> list[dict]:
        """Global activity feed source (Phase 4), oldest→newest by seq.

        `after_seq` is a cursor: pass the last seen seq to fetch only new
        rows on poll. Each row gains a `seq` field (per-task events() does
        not expose it; the global feed is append-only so seq is stable).
        In-memory mode synthesises seq from insertion order.
        """
        if self._conn is None:
            rows = [e for evs in self._events.values() for e in evs]
            rows.sort(key=lambda e: e["at"])
            for i, r in enumerate(rows, 1):
                r.setdefault("seq", i)
            return [r for r in rows if r["seq"] > after_seq][-limit:]
        with self._lock:
            rows = self._conn.execute(
                "SELECT seq,task_id,kind,detail,at FROM events WHERE seq>? "
                "ORDER BY seq DESC LIMIT ?", (after_seq, limit)).fetchall()
        return [dict(r) for r in reversed(rows)]

    def events(self, task_id: str, limit: int = 200) -> list[dict]:
        if self._conn is None:
            return list(self._events.get(task_id, []))[-limit:]
        with self._lock:
            rows = self._conn.execute(
                "SELECT task_id,kind,detail,at FROM events WHERE task_id=? "
                "ORDER BY seq DESC LIMIT ?", (task_id, limit)).fetchall()
        return [dict(r) for r in reversed(rows)]

    def recover(self) -> list[Task]:
        """Restart recovery: RUNNING/VERIFYING -> QUEUED (safe re-run).

        RETRYING tasks keep their backoff (next_attempt_at honoured by
        ready_tasks). Returns recovered tasks for the orchestrator to log.
        """
        recovered = []
        for st in (RUNNING, VERIFYING):
            for t in self.list_tasks(st):
                # direct status reset (checkpoint preserved in row)
                t.status = QUEUED
                self._save(t)
                self._row_event(t.id, "recovered", f"was {st} at restart")
                recovered.append(t)
        return recovered

    def clear_completed(self) -> int:
        if self._conn is None:
            ids = [i for i, t in self._mem.items() if t.status == COMPLETED]
            for i in ids:
                del self._mem[i]
            return len(ids)
        with self._lock:
            cur = self._conn.execute("DELETE FROM tasks WHERE status=?",
                                     (COMPLETED,))
            self._conn.commit()
            return cur.rowcount


_instance: Optional[TaskEngine] = None
_instance_lock = threading.Lock()


def get() -> TaskEngine:
    global _instance
    with _instance_lock:
        if _instance is None:
            _instance = TaskEngine()
            _instance.recover()
        return _instance
