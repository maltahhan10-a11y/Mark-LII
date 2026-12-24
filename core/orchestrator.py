"""Central orchestrator (Phase 3b): plan -> create -> assign -> run -> verify.

One request becomes a bounded TaskEngine DAG: a heuristic planner splits it,
the registry maps roles to specialists, ready tasks run through an injectable
executor, and an independent verifier gates completion. Pure stdlib, no Qt.

RECOMMENDATION (not implemented): later the local router can classify
voice/text input, keep the direct path for simple requests, and call
``Orchestrator().submit(text)`` from a worker thread (run_once is synchronous)
for complex ones; the Phase 4 command center already projects TaskEngine events.
"""
from __future__ import annotations

import hashlib
import logging
import re
import time

from core import task_engine as te

log = logging.getLogger(__name__)

TERMINAL_STATES = frozenset({te.COMPLETED, te.FAILED, te.CANCELLED})

# ── agent-role keyword map (documented contract, first match wins) ─────────
# Order matters: "what is the weather" is personal_manager (weather) before
# researcher (what is); "open safari" is computer_operator; "write code" is
# developer (code) before knowledge_manager (write).
ROLE_KEYWORDS: tuple[tuple[str, tuple[str, ...]], ...] = tuple(
    (role, tuple(words.split("|"))) for role, words in (
        ("security", "security|permission|risk|audit|password|secret|vulnerability|encrypt|approval"),
        ("computer_operator", "open|launch|click|browser|safari|chrome|window|screen|desktop|screenshot|scroll|type|press|app"),
        ("creative", "image|design|logo|draw|video|audio|music|banner|icon|creative"),
        ("developer", "code|bug|debug|refactor|implement|function|script|python|repo|git|compile|fix|test"),
        ("personal_manager", "calendar|email|remind|schedule|meeting|weather|todo|briefing|appointment"),
        ("knowledge_manager", "remember|memory|note|document|knowledge|recall|summarize|summary|organize|file|report|write|draft"),
        ("researcher", "research|search|find|look up|investigate|compare|source|cite|web|what is|who is"),
    ))
DEFAULT_AGENT_ROLE = "planner"
_ROLE_PATTERNS = tuple(
    (role, tuple(re.compile(r"\b" + re.escape(w) + r"\b") for w in words))
    for role, words in ROLE_KEYWORDS)

_MULTI_MARKERS = (" and then ", " then ", ";", " after that ", " and also ",
                  " multi-part", " multipart", "step 1", "step 2", "first,", "second,", "finally,")
_CLAUSE_SPLIT = re.compile(
    r"(?:;|\.\s+|\band then\b|\bthen\b|,\s*and\s+|,\s+)", re.I)
_STOPWORDS = frozenset(
    "a an the and or but then with from this that these those for into over about "
    "please could would should make sure it its is are be to of in on at as by we "
    "you your our".split())
MAX_SUBTASKS = 5


def _normalise(text: str) -> str:
    return " ".join(str(text or "").lower().split()).strip(" .!?")

def request_hash(text: str) -> str:
    return hashlib.sha1(_normalise(text).encode("utf-8")).hexdigest()

def agent_role_for(text: str) -> str:
    """Map request text to a specialist id via ROLE_KEYWORDS (first match)."""
    norm = _normalise(text)
    for role, patterns in _ROLE_PATTERNS:
        if any(p.search(norm) for p in patterns):
            return role
    return DEFAULT_AGENT_ROLE


def _criteria_text(value) -> str:
    return (", ".join(str(v).strip() for v in value if str(v).strip())
            if isinstance(value, (list, tuple)) else str(value or "").strip())


def _criteria_for(text: str) -> str:
    """Up to two salient keywords, used as a minimal acceptance criterion."""
    words: list[str] = []
    for w in re.findall(r"[a-z0-9_]+", _normalise(text)):
        if len(w) >= 4 and w not in _STOPWORDS and w not in words:
            words.append(w)
    return ", ".join(words[:2])


def heuristic_planner(objective: str) -> dict:
    """Deterministic planner. Never calls a model (offline, testable).

    Simple = one sentence, <= 160 normalised chars, no multi-part markers.
    Complex requests split into chained clauses (2..5) or a plan/do/check
    template when no clause boundary exists.
    """
    text = str(objective or "").strip()
    if not text:
        raise ValueError("objective is required")
    norm = _normalise(text)
    simple = (len([s for s in re.split(r"[.!?]+\s+", text) if s.strip()]) <= 1
              and len(norm) <= 160 and not any(m in f" {norm} " for m in _MULTI_MARKERS))
    if simple:
        return {"title": text[:80], "complexity": "simple",
                "subtasks": [{"objective": text, "acceptance_criteria": "", "agent_role": agent_role_for(text)}]}
    clauses = [c.strip(" ,.;") for c in _CLAUSE_SPLIT.split(text)]
    clauses = [c for c in dict.fromkeys(clauses) if len(c) >= 3][:MAX_SUBTASKS]
    if len(clauses) < 2:
        base = clauses[0] if clauses else text
        clauses = [f"Plan the approach: {base}", f"Carry out: {base}",
                   f"Check the result against the request: {base}"]
        roles = ["planner", agent_role_for(base), "planner"]
    else:
        roles = [agent_role_for(c) for c in clauses]
    subtasks, prev_key = [], None
    for i, (clause, role) in enumerate(zip(clauses, roles)):
        key = f"s{i + 1}"
        subtasks.append({"key": key, "objective": clause, "agent_role": role,
                         "acceptance_criteria": _criteria_for(clause),
                         "depends_on": [prev_key] if prev_key else []})
        prev_key = key
    return {"title": text[:80], "complexity": "complex", "subtasks": subtasks}


def _topo_order(items: list) -> list:
    """Kahn topological sort; raises ValueError on a dependency cycle."""
    by_key = {it["key"]: it for it in items}
    indeg = {k: sum(d in by_key for d in by_key[k]["deps"]) for k in by_key}
    queue = [k for k in by_key if indeg[k] == 0]
    out = []
    while queue:
        key = queue.pop(0)
        out.append(by_key[key])
        for it in items:
            if key in it["deps"]:
                indeg[it["key"]] -= 1
                if indeg[it["key"]] == 0:
                    queue.append(it["key"])
    if len(out) != len(items):
        raise ValueError("planner dependencies contain a cycle")
    return out


def default_verifier(task, result) -> tuple:
    """Minimal deterministic gate — NOT an LLM opinion.

    Passes only when the executor said ok, the output is non-empty, and every
    comma-separated acceptance criterion keyword appears in the output. A model
    verifier can be injected, but completion always needs a passed record here.
    """
    result = result or {}
    output, ok = str(result.get("output") or ""), bool(result.get("ok"))
    criteria = [c.strip() for c in
                str(getattr(task, "acceptance_criteria", "") or "").split(",")
                if c.strip()]
    checks = {"executor_ok": ok, "non_empty_output": bool(output.strip()), "executor_evidence": result.get("evidence") or {}}
    missing = [kw for kw in criteria if kw.lower() not in output.lower()]
    for kw in criteria:
        checks[f"criterion:{kw}"] = kw not in missing
    passed = ok and checks["non_empty_output"] and not missing
    if passed:
        evidence = "all criteria matched" if criteria else "executor ok, output present"
    elif missing:
        evidence = "missing from output: " + ", ".join(missing)
    else:
        evidence = "executor failed or returned empty output"
    return passed, evidence, checks


class Orchestrator:
    def __init__(self, engine=None, registry=None, inference=None, planner=None,
                 executor=None, verifier=None, max_tasks_per_request: int = 6,
                 max_depth: int = 2, dedupe_window_s: float = 3600):
        if engine is None:
            engine = te.get()
        if registry is None:
            from core import agent_registry
            registry = agent_registry
        self.engine, self.registry, self.inference = engine, registry, inference
        self.planner = planner or heuristic_planner
        self.executor = executor or self._default_executor
        self.verifier = verifier or default_verifier
        self.max_tasks_per_request = max(1, int(max_tasks_per_request))
        self.max_depth = max(1, int(max_depth))
        self.dedupe_window_s = max(0.0, float(dedupe_window_s))
        self._running: dict[str, int] = {}

    # ── registry helpers ──────────────────────────────────────────────────
    def _agent(self, agent_id: str):
        try:
            return self.registry.get_agent(agent_id) if agent_id else None
        except Exception:
            return None
    def _agents(self) -> list:
        try:
            return list(self.registry.list_agents().get("agents") or [])
        except Exception:
            return []
    def _resolve_agent(self, role: str) -> str:
        """Role id -> enabled registry id; unknown/disabled falls back to planner."""
        role = str(role or "").strip()
        for candidate in (role, DEFAULT_AGENT_ROLE):
            a = self._agent(candidate) if candidate else None
            if a is not None and a.get("enabled", True):
                return candidate
        for a in self._agents():
            if a.get("id") and a.get("enabled", True):
                return str(a["id"])
        return role or DEFAULT_AGENT_ROLE
    def _max_parallel(self, agent_id: str) -> int:
        a = self._agent(agent_id) or {}
        return max(1, int((a.get("concurrency") or {}).get("max_parallel", 1) or 1))
    def _running_count(self, agent_id: str) -> int:
        a = self._agent(agent_id) or {}
        base = int((a.get("concurrency") or {}).get("running", 0) or 0)
        return max(base, self._running.get(agent_id, 0))
    def _bump_running(self, agent_id: str, delta: int) -> None:
        self._running[agent_id] = max(0, self._running.get(agent_id, 0) + delta)
        update, agent = getattr(self.registry, "update_agent", None), self._agent(agent_id)
        if update and agent is not None:
            try:
                conc = dict(agent.get("concurrency") or {})
                conc["running"] = max(0, int(conc.get("running", 0) or 0) + delta)
                update(agent_id, {"concurrency": conc})
            except Exception:
                pass
    def _set_state(self, status: str, queue_depth: int, active_ids: list) -> None:
        try:
            self.registry.set_orchestrator_state(
                status, queue_depth=queue_depth, active_task_ids=active_ids)
        except Exception:
            pass
    def _queue_depth(self) -> int:
        return len(self.engine.list_tasks(te.QUEUED))
    def _active_ids(self) -> list:
        return [t.id for t in self.engine.list_tasks()
                if t.status in (te.ASSIGNED, te.RUNNING)]

    # ── submit: request -> bounded DAG ────────────────────────────────────
    def _find_duplicate(self, h: str):
        for t in self.engine.list_tasks():
            if (t.status in TERMINAL_STATES
                    or time.time() - t.created_at > self.dedupe_window_s):
                continue
            for p in t.plan or []:
                m = p.get("orchestrator") if isinstance(p, dict) else None
                if isinstance(m, dict) and m.get("hash") == h:
                    return t.id
        return None

    def submit(self, user_request: str) -> str:
        """Plan one request and persist it. Returns the root task id."""
        text = str(user_request or "").strip()
        if not text:
            raise ValueError("user_request is required")
        h = request_hash(text)
        dup = self._find_duplicate(h)
        if dup:
            log.info("duplicate request -> %s", dup)
            return dup
        plan = self.planner(text)
        if not isinstance(plan, dict):
            raise ValueError("planner must return a dict")
        specs = [s for s in plan.get("subtasks") or [] if isinstance(s, dict)]
        # children live one level below the root: depth 2 needs max_depth >= 2
        if (str(plan.get("complexity") or "simple").lower() != "complex"
                or not specs or self.max_depth < 2):
            return self._submit_simple(text, plan, h)
        return self._submit_complex(text, plan, specs, h)

    def _spawn(self, objective: str, criteria: str, deps: list,
               plan: list, role: str) -> str:
        t = self.engine.create(objective, acceptance_criteria=criteria,
                               dependencies=deps, plan=plan)
        self.engine.transition(t.id, te.PLANNING, "orchestrator")
        self.engine.transition(t.id, te.QUEUED, "orchestrator")
        self.engine.assign(t.id, [self._resolve_agent(role)])
        return t.id

    def _submit_simple(self, text: str, plan: dict, h: str) -> str:
        specs = [s for s in (plan.get("subtasks") or []) if isinstance(s, dict)]
        spec = specs[0] if specs else {}
        role = str(spec.get("agent_role") or agent_role_for(text))
        return self._spawn(
            text, _criteria_text(spec.get("acceptance_criteria")), [],
            [{"orchestrator": {"hash": h, "agent_role": role}}], role)

    def _submit_complex(self, text: str, plan: dict, specs: list, h: str) -> str:
        items = []
        for i, s in enumerate(specs):
            obj = str(s.get("objective") or "").strip()
            if not obj:
                continue
            deps = s.get("depends_on") or []
            if isinstance(deps, str):
                deps = [deps]
            items.append({
                "key": str(s.get("key") or f"s{i + 1}"), "objective": obj,
                "criteria": _criteria_text(s.get("acceptance_criteria")),
                "role": str(s.get("agent_role") or agent_role_for(obj)),
                "deps": list(dict.fromkeys(str(d) for d in deps))})
        if not items:
            return self._submit_simple(text, plan, h)
        keys = [it["key"] for it in items]
        if len(set(keys)) != len(keys):
            raise ValueError("planner returned duplicate subtask keys")
        for it in items:
            for dep in it["deps"]:
                if dep == it["key"]:
                    raise ValueError(f"subtask {it['key']!r} depends on itself")
                if dep not in keys:
                    raise ValueError(
                        f"subtask {it['key']!r} depends on unknown key {dep!r}")
        _topo_order(items)  # cycle check BEFORE anything is persisted
        id_by_key: dict[str, str] = {}
        child_ids = []
        for it in _topo_order(items[: self.max_tasks_per_request]):
            deps = [id_by_key[d] for d in it["deps"] if d in id_by_key]
            child_ids.append(self._spawn(
                it["objective"], it["criteria"], deps,
                [{"orchestrator": {"key": it["key"], "agent_role": it["role"]}}],
                it["role"]))
            id_by_key[it["key"]] = child_ids[-1]
        # QUEUED + dependencies = child ids: ready_tasks() keeps the parent
        # unrunnable until every child is COMPLETED, then it synthesises.
        return self._spawn(
            text, _criteria_text(plan.get("acceptance_criteria")), child_ids,
            [{"orchestrator": {"hash": h, "agent_role": "planner",
                               "children": child_ids}}], "planner")

    # ── run: ready tasks -> executor -> verifier ─────────────────────────
    def _promote_retries(self) -> None:
        """RETRYING -> QUEUED once the engine's backoff is due."""
        now = time.time()
        for t in self.engine.list_tasks(te.RETRYING):
            if not t.next_attempt_at or t.next_attempt_at <= now:
                try:
                    self.engine.transition(t.id, te.QUEUED, "retry due")
                except te.InvalidTransition:
                    pass

    def run_once(self, limit=None) -> list:
        """Execute one batch of ready tasks; returns the task ids processed.

        The batch is reserved before execution so per-agent concurrency holds
        even though execution itself is synchronous.
        """
        self._promote_retries()
        reserved: dict[str, int] = {}
        batch: list[tuple[str, str]] = []
        for t in self.engine.ready_tasks():
            if limit is not None and len(batch) >= int(limit):
                break
            agent_id = (t.assigned_agents or [self._resolve_agent("planner")])[0]
            slots = reserved.setdefault(agent_id, max(
                0, self._max_parallel(agent_id) - self._running_count(agent_id)))
            if slots <= 0:
                continue
            reserved[agent_id] = slots - 1
            batch.append((t.id, agent_id))
        if batch:
            self._set_state("running", self._queue_depth(),
                            [task_id for task_id, _ in batch])
        for task_id, agent_id in batch:
            self._execute(task_id, agent_id)
        self._set_state("idle", self._queue_depth(), self._active_ids())
        return [task_id for task_id, _ in batch]

    def _execute(self, task_id: str, agent_id: str) -> None:
        """QUEUED -> ... -> VERIFYING -> COMPLETED | fail(), synchronously.

        The timeout is checked after the call against task.timeout_s; a thread
        is never killed mid-request.
        """
        t = self.engine.get(task_id)
        if t is None or t.status != te.QUEUED:  # duplicate-assignment guard
            return
        if not t.assigned_agents:
            self.engine.assign(task_id, [agent_id])
        self.engine.transition(task_id, te.ASSIGNED, agent_id)
        self._bump_running(agent_id, 1)
        ok_final, latency_ms = False, 0.0
        try:
            self.engine.set_progress(task_id, 0.1, f"assigned to {agent_id}")
            self.engine.transition(task_id, te.RUNNING, agent_id)
            agent, started = self._agent(agent_id) or {"id": agent_id}, time.monotonic()
            result, error = {}, ""
            try:
                result = self.executor(self.engine.get(task_id), agent)
                if not isinstance(result, dict):
                    result = {"output": str(result or ""), "ok": bool(result)}
            except Exception as e:
                error = f"{type(e).__name__}: {e}"
                result = {"output": "", "ok": False, "evidence": {"error": error}}
            latency_ms = (time.monotonic() - started) * 1000
            timeout = self.engine.get(task_id).timeout_s
            if timeout and latency_ms / 1000.0 > timeout:
                error = error or f"timeout: {latency_ms / 1000.0:.1f}s > {timeout:.0f}s"
            for tool in result.get("tools") or []:
                self.engine.log_tool_call(task_id, str(tool), "executor")
            ok = bool(result.get("ok")) and not error
            self.engine.transition(task_id, te.VERIFYING, "executor finished")
            passed, evidence, checks = False, "", {}
            if ok:
                try:
                    passed, evidence, checks = self.verifier(
                        self.engine.get(task_id), result)
                    passed = bool(passed)
                except Exception as e:
                    evidence, checks = f"verifier error: {e}", {"verifier_error": True}
            else:
                evidence = error or str((result.get("evidence") or {}).get(
                    "error") or "executor did not succeed")
                checks = {"executor_ok": False}
            self.engine.verify(task_id, passed, str(evidence or ""), checks or {})
            if passed:
                self.engine.complete(task_id, str(result.get("output") or ""))
            else:
                self.engine.fail(task_id, str(evidence or "verification failed"))
            ok_final = passed
        except Exception as e:
            log.exception("orchestrator error on task %s", task_id)
            cur = self.engine.get(task_id)
            if cur is not None and cur.status in (te.RUNNING, te.VERIFYING):
                try:
                    self.engine.fail(task_id, f"orchestrator error: {e}")
                except Exception:
                    pass
        finally:
            self._bump_running(agent_id, -1)
            try:
                self.registry.record_outcome(agent_id, ok=ok_final,
                                             latency_ms=latency_ms)
            except Exception:
                pass

    def run_until_idle(self, max_iterations: int = 50, poll_s: float = 0.0) -> int:
        """Repeat run_once until nothing is ready. Returns tasks processed."""
        total = 0
        for _ in range(max(1, int(max_iterations))):
            total += len(done := self.run_once())
            if not done:
                break
            if poll_s:
                time.sleep(poll_s)
        return total

    def status(self) -> dict:
        tasks = self.engine.list_tasks()
        counts: dict[str, int] = {}
        for t in tasks:
            counts[t.status] = counts.get(t.status, 0) + 1
        referenced = {d for t in tasks for d in (t.dependencies or [])}
        agents = {}
        for a in self._agents():
            conc, aid = a.get("concurrency") or {}, a.get("id")
            if aid:
                agents[aid] = {"running": max(int(conc.get("running", 0) or 0),
                                              self._running.get(aid, 0)),
                               "max_parallel": max(1, int(conc.get("max_parallel", 1) or 1))}
        try:
            orch = dict(self.registry.list_agents().get("orchestrator") or {})
        except Exception:
            orch = {}
        return {"root_ids": [t.id for t in tasks if t.id not in referenced],
                "counts_by_status": counts, "agents": agents, "orchestrator": orch}

    # ── default executor: one specialist prompt through shared inference ──
    def _default_executor(self, task, agent) -> dict:
        from core import inference
        svc = self.inference or inference.SERVICE
        svc = getattr(svc, "SERVICE", svc)  # tolerate the module being injected
        agent = agent or {}
        aid = str(agent.get("id") or "planner")
        lines = [f"Task: {task.objective}"]
        if task.acceptance_criteria:
            lines.append("Acceptance criteria (must all appear): "
                         + task.acceptance_criteria)
        context = [f"- {dep.objective[:120]}: {dep.final_output[:800]}"
                   for dep in (self.engine.get(d) for d in task.dependencies or [])
                   if dep is not None and dep.status == te.COMPLETED
                   and dep.final_output]
        if context:
            lines.append("Completed steps:\n" + "\n".join(context))
        messages = [
            {"role": "system",
             "content": f"You are {agent.get('display_name') or aid}, the {aid} "
                        f"specialist. {agent.get('role') or 'specialist'}. "
                        "Be concise and answer the task directly."},
            {"role": "user", "content": "\n".join(lines)}]
        route = (agent.get("model") or {}).get("route_task") or "text"
        try:
            r = svc.complete(route, messages,
                             timeout=min(120.0, float(task.timeout_s or 120.0)),
                             max_tokens=600)
        except Exception as e:
            return {"output": "", "evidence": {"error": str(e)}, "ok": False}
        content = str(getattr(r, "content", "") or "")
        return {"output": content,
                "evidence": {"provider": getattr(r, "provider", ""),
                             "model": getattr(r, "model", ""),
                             "latency_ms": getattr(r, "latency_ms", 0.0)},
                "ok": bool(content.strip()),
                "tools": [c.get("name") for c in
                          (getattr(r, "tool_calls", None) or []) if c.get("name")]}
