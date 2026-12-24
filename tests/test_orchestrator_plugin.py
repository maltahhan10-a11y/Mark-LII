"""The orchestrator control plugin: guards and real state reporting."""
import importlib.util
import threading
import time
from pathlib import Path

import pytest

from core import task_engine as te

PLUGIN_PATH = Path(__file__).resolve().parent.parent / "plugins" / "orchestrator_control.py"


@pytest.fixture()
def plugin(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("orch_plugin_test", PLUGIN_PATH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    engine = te.TaskEngine(tmp_path / "tasks.db")
    monkeypatch.setattr(mod.te, "get", lambda: engine)
    mod._state.update(orch=None, thread=None, root=None, started=0.0)
    return mod, engine


class FakeOrch:
    def __init__(self, engine):
        self.engine = engine
        self.ran = threading.Event()

    def submit(self, request):
        t = self.engine.create(request)
        self.engine.transition(t.id, te.PLANNING)
        self.engine.transition(t.id, te.QUEUED)
        self.engine.assign(t.id, ["researcher"])
        return t.id

    def run_until_idle(self, max_iterations=10, poll_s=0.0):
        t = self.engine.list_tasks(te.QUEUED)[0]
        self.engine.transition(t.id, te.ASSIGNED)
        self.engine.transition(t.id, te.RUNNING)
        self.engine.transition(t.id, te.VERIFYING)
        self.engine.verify(t.id, True, "fake verified", {"fake": True})
        self.engine.complete(t.id, "fake output")
        self.ran.set()


def test_plugin_metadata_is_valid(plugin):
    mod, _ = plugin
    assert mod.PLUGIN["name"] == "orchestrator"
    assert mod.PLUGIN["parameters"]["type"] == "OBJECT"


def test_start_runs_mission_and_reports_verified(plugin, monkeypatch):
    mod, engine = plugin
    fake = FakeOrch(engine)
    monkeypatch.setattr(mod, "_orchestrator", lambda: fake)
    out = mod.run({"action": "start", "request": "research a topic"})
    assert "assembling" in out and "task" in out
    assert fake.ran.wait(5)
    for _ in range(50):
        if mod._state["thread"] is None:
            break
        time.sleep(0.02)
    root = mod._state["root"]
    assert engine.get(root).status == te.COMPLETED
    status = mod.run({"action": "status"})
    assert "COMPLETED" in status


def test_start_requires_request_and_guards_busy(plugin, monkeypatch):
    mod, engine = plugin
    assert "work on" in mod.run({"action": "start"})
    slow = threading.Event()
    hold = threading.Thread(target=slow.wait, daemon=True)
    mod._state.update(thread=hold, root="x")
    hold.start()
    try:
        assert "still on the last mission" in mod.run(
            {"action": "start", "request": "another"})
    finally:
        slow.set()
        hold.join(2)


def test_stop_cancels_non_terminal_tasks(plugin, monkeypatch):
    mod, engine = plugin
    root = FakeOrch(engine).submit("job")
    mod._state.update(root=root)
    out = mod.run({"action": "stop"})
    assert "cancelled 1" in out
    assert engine.get(root).status == te.CANCELLED


def test_agents_lists_registry(plugin):
    mod, _ = plugin
    out = mod.run({"action": "agents"})
    assert "Researcher" in out and "researcher" in out


def test_unknown_action(plugin):
    mod, _ = plugin
    assert "Unknown action" in mod.run({"action": "explode"})
