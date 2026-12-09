"""Phase 3: agent registry contract (consumed by orchestrator + Phase 4 UI)."""
import pytest

from core import agent_registry as reg


@pytest.fixture()
def store(tmp_path, monkeypatch):
    path = tmp_path / "agents.json"
    monkeypatch.setattr(reg, "STORE", path)
    monkeypatch.setattr(reg, "_cache", None)
    monkeypatch.setattr(reg, "_stamp", None)
    monkeypatch.setattr(reg, "_on_change", None)
    return path


def test_defaults_when_missing_and_not_written_until_mutation(store):
    env = reg.list_agents()
    assert env["schema_version"] == 1
    ids = [a["id"] for a in env["agents"]]
    assert ids == ["researcher", "developer", "computer_operator", "planner",
                   "knowledge_manager", "security", "personal_manager", "creative"]
    assert not store.exists()  # reading must not overwrite/create
    a = env["agents"][0]
    assert a["accent_hex"] == "#5B8FF9"
    assert a["model"]["provider_id"] == "lmstudio"
    assert a["permissions"]["max_risk"] == "MONITORED"
    for k in ("enabled", "tools", "concurrency", "health", "stats",
              "instructions_ref", "current_task_ids"):
        assert k in a


def test_seeded_file_matches_defaults(store):
    # commit the seed once; later reads must agree with it
    doc = reg._default_doc()
    store.write_text(__import__("json").dumps(doc), encoding="utf-8")
    env = reg.list_agents()
    assert [a["id"] for a in env["agents"]] == [a["id"] for a in doc["agents"]]


def test_update_validates_and_bumps_version(store):
    v0 = reg.list_agents()["version"]
    env = reg.update_agent("developer", {"model": {"provider_id": "mlx",
                                                   "model_id": "qwen3-4b",
                                                   "route_task": "code"}})
    assert env["version"] == v0 + 1
    assert reg.get_agent("developer")["model"]["provider_id"] == "mlx"
    with pytest.raises(ValueError):
        reg.update_agent("developer", {"permissions": {"max_risk": "EVERYTHING"}})
    with pytest.raises(ValueError):
        reg.update_agent("developer", {"id": "renamed"})
    with pytest.raises(ValueError):
        reg.update_agent("nobody", {"enabled": False})
    # failed patches left the store untouched
    assert reg.get_agent("developer")["model"]["provider_id"] == "mlx"


def test_on_change_callback(store):
    seen = []
    reg.set_on_change(seen.append)
    reg.update_agent("planner", {"enabled": False})
    assert seen == [reg.list_agents()["version"]]


def test_create_and_delete_custom_agent(store):
    reg.update_agent("researcher", {"enabled": False})
    a = reg.create_agent({"id": "tester", "display_name": "Tester",
                          "role": "Writes and runs tests"})
    assert a["system"] is False and a["enabled"] is True
    with pytest.raises(ValueError):
        reg.create_agent({"id": "tester", "display_name": "Dup"})
    with pytest.raises(ValueError):
        reg.delete_agent("researcher")  # system agent protected
    assert reg.delete_agent("tester") is True
    assert reg.get_agent("tester") is None


def test_corrupt_file_falls_back_to_defaults(store):
    store.write_text("{not json", encoding="utf-8")
    env = reg.list_agents()
    assert len(env["agents"]) == 8
    assert store.read_text() == "{not json"  # never silently overwritten


def test_record_outcome_updates_stats(store):
    reg.record_outcome("researcher", ok=True, latency_ms=120.0)
    s = reg.get_agent("researcher")["stats"]
    assert s["completed"] == 1 and s["avg_ms"] == 120.0
    reg.record_outcome("researcher", ok=False, latency_ms=80.0)
    s = reg.get_agent("researcher")["stats"]
    assert s["failed"] == 1 and s["avg_ms"] == 100.0
    assert reg.record_outcome("missing", ok=True) is None


def test_orchestrator_state(store):
    o = reg.set_orchestrator_state("running", queue_depth=2, active_task_ids=["t1"])
    assert o["status"] == "running" and o["queue_depth"] == 2
    assert reg.list_agents()["orchestrator"]["active_task_ids"] == ["t1"]
