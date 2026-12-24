"""Phase 3b: central orchestrator.

Deterministic, offline tests: fake registry, fake executor/verifier. The
default executor (InferenceService) is never exercised here.
"""
import pytest

from core import task_engine as te
from core.orchestrator import Orchestrator, agent_role_for

AGENTS = ["researcher", "developer", "computer_operator", "planner",
          "knowledge_manager", "security", "personal_manager", "creative"]


class FakeRegistry:
    """Module-like registry with the four functions the orchestrator uses."""

    def __init__(self, max_parallel=2):
        self.agents = {
            aid: {"id": aid, "enabled": True,
                  "concurrency": {"max_parallel": max_parallel, "running": 0}}
            for aid in AGENTS}
        self.orchestrator = {}
        self.outcomes = []

    def list_agents(self):
        return {"version": 1, "agents": list(self.agents.values()),
                "orchestrator": dict(self.orchestrator)}

    def get_agent(self, agent_id):
        return self.agents.get(agent_id)

    def record_outcome(self, agent_id, ok, latency_ms=0.0):
        self.outcomes.append((agent_id, ok, latency_ms))

    def set_orchestrator_state(self, status, queue_depth=0, active_task_ids=None):
        self.orchestrator = {"status": status, "queue_depth": queue_depth,
                             "active_task_ids": list(active_task_ids or [])}
        return dict(self.orchestrator)


@pytest.fixture()
def eng(tmp_path):
    return te.TaskEngine(tmp_path / "tasks.db")


@pytest.fixture()
def reg():
    return FakeRegistry()


def ok_executor(task, agent):
    return {"output": f"{task.objective} done", "evidence": {"source": "fake"},
            "ok": True, "tools": ["web_search"]}


def _walk_complete(eng, task_id, output="ok"):
    """Drive a QUEUED task through the happy lifecycle by hand."""
    if eng.get(task_id).status == te.QUEUED:
        eng.transition(task_id, te.ASSIGNED)
    if eng.get(task_id).status == te.ASSIGNED:
        eng.transition(task_id, te.RUNNING)
    if eng.get(task_id).status == te.RUNNING:
        eng.transition(task_id, te.VERIFYING)
    if eng.get(task_id).status == te.VERIFYING:
        eng.verify(task_id, True, "helper")
        eng.complete(task_id, output)


# 1 ───────────────────────────────────────────────────────────────────────
def test_simple_request_creates_one_task_for_keyword_agent(eng, reg):
    o = Orchestrator(engine=eng, registry=reg)
    rid = o.submit("open safari")
    tasks = eng.list_tasks()
    assert len(tasks) == 1 and tasks[0].id == rid
    t = eng.get(rid)
    assert t.status == te.QUEUED
    assert t.assigned_agents == ["computer_operator"]
    assert t.dependencies == []
    assert "assigned" in [e["kind"] for e in eng.events(rid)]


def test_agent_role_keyword_map_is_documented_contract():
    assert agent_role_for("open safari") == "computer_operator"
    assert agent_role_for("launch chrome and click the button") == "computer_operator"
    assert agent_role_for("fix the login bug in the code") == "developer"
    assert agent_role_for("research the m5 chip") == "researcher"
    assert agent_role_for("what is the weather") == "personal_manager"
    assert agent_role_for("remember this note") == "knowledge_manager"
    assert agent_role_for("design a logo") == "creative"
    assert agent_role_for("audit the password permissions") == "security"
    assert agent_role_for("hello there") == "planner"


# 2 ───────────────────────────────────────────────────────────────────────
def test_complex_request_builds_parent_and_children(eng, reg):
    o = Orchestrator(engine=eng, registry=reg)
    rid = o.submit("research X, write a report and then review it")
    root = eng.get(rid)
    children = [eng.get(cid) for cid in root.dependencies]
    assert len(children) >= 2
    assert set(root.dependencies) == {c.id for c in children}
    assert any(c.dependencies for c in children)  # clauses are chained
    assert rid not in {t.id for t in eng.ready_tasks()}
    for c in children:
        _walk_complete(eng, c.id)
    assert rid in {t.id for t in eng.ready_tasks()}


# 3 ───────────────────────────────────────────────────────────────────────
def test_duplicate_submit_returns_existing_id(eng, reg):
    o = Orchestrator(engine=eng, registry=reg)
    first = o.submit("open safari")
    again = o.submit("  Open   Safari! ")
    assert again == first
    assert len(eng.list_tasks()) == 1
    assert o.submit("open chrome") != first


# 4 ───────────────────────────────────────────────────────────────────────
def cyclic_planner(objective):
    return {"title": "cycle", "complexity": "complex", "subtasks": [
        {"objective": "first", "agent_role": "researcher", "depends_on": ["s2"]},
        {"objective": "second", "agent_role": "developer", "depends_on": ["s1"]},
    ]}


def test_cycle_rejected_and_nothing_persisted(eng, reg):
    o = Orchestrator(engine=eng, registry=reg, planner=cyclic_planner)
    with pytest.raises(ValueError, match="cycle"):
        o.submit("loop please")
    assert eng.list_tasks() == []


# 5 ───────────────────────────────────────────────────────────────────────
def ten_subtasks(objective):
    return {"title": "big", "complexity": "complex",
            "subtasks": [{"objective": f"part {i}", "agent_role": "researcher"}
                         for i in range(10)]}


def test_spawn_cap_limits_children(eng, reg):
    o = Orchestrator(engine=eng, registry=reg, planner=ten_subtasks,
                     max_tasks_per_request=4)
    rid = o.submit("do ten things")
    children = eng.get(rid).dependencies
    assert len(children) == 4
    assert len(eng.list_tasks()) == 5  # 4 children + parent


# 6 ───────────────────────────────────────────────────────────────────────
def test_run_once_completes_task_end_to_end(eng, reg):
    o = Orchestrator(engine=eng, registry=reg, executor=ok_executor)
    rid = o.submit("open safari")
    assert o.run_once() == [rid]
    t = eng.get(rid)
    assert t.status == te.COMPLETED
    assert t.verification["passed"] is True
    assert t.final_output == "open safari done"
    kinds = [e["kind"] for e in eng.events(rid)]
    assert "status:RUNNING" in kinds
    assert "tool:web_search" in kinds
    assert "verification_passed" in kinds
    assert "status:COMPLETED" in kinds
    assert reg.orchestrator["status"] == "idle"


# 7 ───────────────────────────────────────────────────────────────────────
def failing_verifier(task, result):
    return False, "evidence missing", {"executor_ok": True}


def test_verifier_failure_never_completes(eng, reg):
    o = Orchestrator(engine=eng, registry=reg, executor=ok_executor,
                     verifier=failing_verifier)
    rid = o.submit("open safari")
    o.run_once()
    t = eng.get(rid)
    assert t.status in (te.RETRYING, te.FAILED)
    assert t.status != te.COMPLETED
    assert t.verification["passed"] is False
    assert "evidence missing" in t.error


# 8 ───────────────────────────────────────────────────────────────────────
def exploding_executor(task, agent):
    raise RuntimeError("model exploded")


def test_executor_exception_recorded_and_state_idle(eng, reg):
    o = Orchestrator(engine=eng, registry=reg, executor=exploding_executor)
    rid = o.submit("open safari")
    o.run_once()
    t = eng.get(rid)
    assert t.status in (te.RETRYING, te.FAILED)
    assert "model exploded" in t.error
    assert reg.orchestrator["status"] == "idle"
    assert reg.outcomes and reg.outcomes[-1][1] is False
    kinds = [e["kind"] for e in eng.events(rid)]
    assert "retry_scheduled" in kinds or "failed" in kinds


# 9 ───────────────────────────────────────────────────────────────────────
def test_per_agent_concurrency_limits_batch(eng, reg):
    reg.agents["computer_operator"]["concurrency"]["max_parallel"] = 1
    seen = []

    def executor(task, agent):
        seen.append(task.id)
        return {"output": task.objective + " done", "ok": True}

    o = Orchestrator(engine=eng, registry=reg, executor=executor)
    a = o.submit("open safari")
    b = o.submit("open chrome")
    assert o.run_once() == [a]
    assert seen == [a]
    assert eng.get(a).status == te.COMPLETED
    assert eng.get(b).status == te.QUEUED
    assert o.run_once() == [b]


# 10 ──────────────────────────────────────────────────────────────────────
def test_restart_does_not_rerun_completed(tmp_path):
    path = tmp_path / "tasks.db"
    e1 = te.TaskEngine(path)
    o1 = Orchestrator(engine=e1, registry=FakeRegistry(), executor=ok_executor)
    rid = o1.submit("open safari")
    assert o1.run_once() == [rid]
    assert e1.get(rid).status == te.COMPLETED

    e2 = te.TaskEngine(path)  # simulated restart over the same store
    o2 = Orchestrator(engine=e2, registry=FakeRegistry(), executor=ok_executor)
    assert o2.run_once() == []
    assert e2.get(rid).status == te.COMPLETED
    assert e2.get(rid).final_output == "open safari done"
    # COMPLETED is terminal, so the same text is a new request
    assert o2.submit("open safari") != rid


# integration: the whole DAG walks to the parent synthesis and stops
def test_run_until_idle_completes_the_chain(eng, reg):
    o = Orchestrator(engine=eng, registry=reg, executor=ok_executor)
    rid = o.submit("research X, write a report and then review it")
    processed = o.run_until_idle()
    assert processed >= 3  # >= 2 children + parent
    assert eng.get(rid).status == te.COMPLETED
    assert o.run_until_idle() == 0


# extras: status projection, retry promotion, default executor with fake inference
def test_status_reports_roots_counts_agents_and_orchestrator(eng, reg):
    o = Orchestrator(engine=eng, registry=reg)
    rid = o.submit("open safari")
    st = o.status()
    assert st["root_ids"] == [rid]
    assert st["counts_by_status"] == {te.QUEUED: 1}
    assert st["agents"]["computer_operator"] == {"running": 0, "max_parallel": 2}
    assert st["orchestrator"] == {}


def test_due_retry_is_promoted_and_reruns(eng, reg):
    calls = {"n": 0}

    def flaky(task, agent):
        calls["n"] += 1
        return {"output": "ok now" if calls["n"] > 1 else "",
                "ok": calls["n"] > 1}

    o = Orchestrator(engine=eng, registry=reg, executor=flaky)
    rid = o.submit("open safari")
    o.run_once()
    t = eng.get(rid)
    assert t.status == te.RETRYING
    t.next_attempt_at = 0  # simulate the engine's backoff having elapsed
    eng._save(t)
    o.run_once()
    assert eng.get(rid).status == te.COMPLETED


def test_default_executor_uses_injected_inference(eng, reg):
    class FakeResult:
        content = "safari opened"
        provider = "fake"
        model = "fake-1"
        latency_ms = 5.0
        tool_calls = [{"name": "open_app"}]

    class FakeInference:
        def __init__(self):
            self.calls = []

        def complete(self, task, messages, tools=None, timeout=120,
                     max_tokens=600, cancel_event=None):
            self.calls.append((task, messages))
            return FakeResult()

    fake = FakeInference()
    o = Orchestrator(engine=eng, registry=reg, inference=fake)
    rid = o.submit("open safari")
    o.run_once()
    assert eng.get(rid).status == te.COMPLETED
    assert fake.calls and fake.calls[0][0] == "text"
    assert "open safari" in fake.calls[0][1][-1]["content"]
    assert "tool:open_app" in [e["kind"] for e in eng.events(rid)]
