"""Phase 2: persistent task engine — lifecycle, verification gate,
bounded retries, restart recovery, dependency readiness."""
import time

import pytest

from core import task_engine as te


@pytest.fixture()
def eng(tmp_path):
    return te.TaskEngine(tmp_path / "tasks.db")


def _running(eng, objective="do a thing", **kw):
    t = eng.create(objective, **kw)
    eng.transition(t.id, te.PLANNING)
    eng.transition(t.id, te.QUEUED)
    eng.assign(t.id, ["researcher"])
    eng.transition(t.id, te.ASSIGNED)
    eng.transition(t.id, te.RUNNING)
    return eng.get(t.id)


def test_happy_lifecycle_requires_verification(eng):
    t = _running(eng)
    eng.transition(t.id, te.VERIFYING)
    with pytest.raises(te.InvalidTransition):
        eng.complete(t.id, "done")  # no verification yet
    eng.verify(t.id, True, "file exists, exit 0", {"file": True})
    done = eng.complete(t.id, "finished ok")
    assert done.status == te.COMPLETED and done.progress == 1.0
    assert done.verification["passed"] is True
    kinds = [e["kind"] for e in eng.events(t.id)]
    assert "created" in kinds and "verification_passed" in kinds


def test_invalid_transitions_rejected(eng):
    t = eng.create("x")
    with pytest.raises(te.InvalidTransition):
        eng.transition(t.id, te.RUNNING)  # CREATED -> RUNNING skips planning
    eng.cancel(t.id, "changed mind")
    with pytest.raises(te.InvalidTransition):
        eng.transition(t.id, te.QUEUED)  # CANCELLED is terminal


def test_failed_verification_blocks_completion(eng):
    t = _running(eng)
    eng.transition(t.id, te.VERIFYING)
    eng.verify(t.id, False, "output missing")
    with pytest.raises(te.InvalidTransition):
        eng.complete(t.id, "nope")
    assert eng.get(t.id).status == te.VERIFYING


def test_bounded_retries_with_backoff_then_failed(eng):
    t = _running(eng, max_retries=2)
    t2 = eng.fail(t.id, "boom")
    assert t2.status == te.RETRYING and t2.retry_count == 1
    assert t2.next_attempt_at > time.time()  # backoff scheduled
    eng.transition(t.id, te.QUEUED)
    eng.transition(t.id, te.ASSIGNED)
    eng.transition(t.id, te.RUNNING)
    eng.fail(t.id, "boom again")
    eng.transition(t.id, te.QUEUED)
    eng.transition(t.id, te.ASSIGNED)
    eng.transition(t.id, te.RUNNING)
    t3 = eng.fail(t.id, "boom thrice")
    assert t3.status == te.FAILED and t3.retry_count == 2
    # manual retry resets the budget — human decision, not automatic
    eng.retry_now(t.id)
    assert eng.get(t.id).status == te.QUEUED
    assert eng.get(t.id).retry_count == 0


def test_persistence_and_restart_recovery(tmp_path):
    path = tmp_path / "tasks.db"
    e1 = te.TaskEngine(path)
    t = _running(e1)
    e1.set_progress(t.id, 0.4, "halfway")
    e1.log_tool_call(t.id, "web_search", "query=m5")
    # simulate restart: new engine over same store
    e2 = te.TaskEngine(path)
    got = e2.get(t.id)
    assert got is not None and got.objective == "do a thing"
    assert got.progress == 0.4 and got.status == te.RUNNING
    recovered = e2.recover()
    assert [r.id for r in recovered] == [t.id]
    assert e2.get(t.id).status == te.QUEUED
    kinds = [e["kind"] for e in e2.events(t.id)]
    assert "recovered" in kinds and "tool:web_search" in kinds


def test_ready_tasks_respects_dependencies(eng):
    a = eng.create("first")
    eng.transition(a.id, te.PLANNING)
    eng.transition(a.id, te.QUEUED)
    b = eng.create("second", dependencies=[a.id])
    eng.transition(b.id, te.PLANNING)
    eng.transition(b.id, te.QUEUED)
    ready = {t.id for t in eng.ready_tasks()}
    assert a.id in ready and b.id not in ready
    # walk a to completion
    eng.transition(a.id, te.ASSIGNED)
    eng.transition(a.id, te.RUNNING)
    eng.transition(a.id, te.VERIFYING)
    eng.verify(a.id, True, "ok")
    eng.complete(a.id, "done")
    ready = {t.id for t in eng.ready_tasks()}
    assert b.id in ready


def test_pause_resume_and_clear_completed(eng):
    t = _running(eng)
    eng.pause(t.id)
    assert eng.get(t.id).status == te.BLOCKED
    eng.resume(t.id)
    assert eng.get(t.id).status == te.QUEUED
    eng.transition(t.id, te.ASSIGNED)
    eng.transition(t.id, te.RUNNING)
    eng.transition(t.id, te.VERIFYING)
    eng.verify(t.id, True, "ok")
    eng.complete(t.id, "done")
    assert eng.clear_completed() == 1
    assert eng.get(t.id) is None


def test_recent_events_global_feed_with_cursor(eng):
    a = eng.create("alpha")
    b = eng.create("beta")
    eng.transition(a.id, te.PLANNING)
    eng.log_tool_call(b.id, "web_search", "q=1")
    feed = eng.recent_events(limit=50)
    kinds = [e["kind"] for e in feed]
    assert kinds[0] == "created" and "tool:web_search" in kinds
    assert all(e["seq"] for e in feed)
    # cursor: only newer rows
    tail = eng.recent_events(after_seq=feed[-1]["seq"])
    assert tail == []
    eng.transition(b.id, te.PLANNING)
    newer = eng.recent_events(after_seq=feed[-1]["seq"])
    assert [e["kind"] for e in newer] == ["status:PLANNING"]


def test_in_memory_engine_without_path():
    e = te.TaskEngine(None)
    t = e.create("ephemeral")
    assert e.get(t.id).objective == "ephemeral"
    e.transition(t.id, te.PLANNING)
    assert e.get(t.id).status == te.PLANNING
