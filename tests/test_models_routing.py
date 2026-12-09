"""core.models.call: routes that just failed are skipped for a while, an
optional knob refused with a 400 is dropped -- but tools and the system
instruction never are -- and every client has a request deadline."""
import types

import pytest

from core import models


class FakeModels:
    def __init__(self, script):
        self.script, self.seen = script, []

    def generate_content(self, model, contents, config=None):
        self.seen.append((model, dict(config or {})))
        out = self.script(model, config or {})
        if isinstance(out, Exception):
            raise out
        return out


@pytest.fixture
def fake(monkeypatch):
    models.reset_cooldowns()
    monkeypatch.setattr(models, "api_keys", lambda: ["k1", "k2"])
    monkeypatch.setattr(models, "candidates", lambda task: ("m1", "m2"))
    monkeypatch.setattr(models, "_safe_local_only", lambda: False)
    holder = {}
    monkeypatch.setattr(models, "client", lambda key: types.SimpleNamespace(models=holder["fm"]))
    yield holder
    models.reset_cooldowns()


def test_daily_quota_is_remembered_and_skipped(fake):
    def script(model, cfg):
        return RuntimeError("429 RESOURCE_EXHAUSTED GenerateRequestsPerDayPerProjectPerModel-FreeTier") \
            if model == "m1" else types.SimpleNamespace(text="ok")
    fake["fm"] = FakeModels(script)
    assert models.call("text", "hi").text == "ok"
    first = [m for m, _ in fake["fm"].seen]
    assert first == ["m1", "m1", "m2"]                 # both keys tried once
    fake["fm"].seen.clear()
    assert models.call("text", "hi").text == "ok"
    assert [m for m, _ in fake["fm"].seen] == ["m2"]   # no wasted calls the second time


def test_overloaded_model_is_skipped_on_every_key(fake, monkeypatch):
    monkeypatch.setattr(models.time, "sleep", lambda s: None)
    fake["fm"] = FakeModels(lambda model, cfg: RuntimeError("503 UNAVAILABLE high demand")
                            if model == "m1" else types.SimpleNamespace(text="ok"))
    models.call("text", "hi")
    fake["fm"].seen.clear()
    models.call("text", "hi")
    assert [m for m, _ in fake["fm"].seen] == ["m2"]


def test_400_drops_only_optional_knobs(fake):
    def script(model, cfg):
        if "thinking_config" in cfg:
            return RuntimeError("400 INVALID_ARGUMENT")
        return types.SimpleNamespace(text="ok")
    fake["fm"] = FakeModels(script)
    cfg = {"tools": [{"function_declarations": []}], "system_instruction": "be Jarvis",
           "thinking_config": {"thinking_budget": 0}}
    models.call("text", "hi", cfg)
    retried = fake["fm"].seen[-1][1]
    assert "thinking_config" not in retried
    assert retried["tools"] == cfg["tools"] and retried["system_instruction"] == "be Jarvis"


def test_400_with_tools_moves_on_instead_of_answering_without_them(fake):
    fake["fm"] = FakeModels(lambda model, cfg: RuntimeError("400 INVALID_ARGUMENT tools unsupported")
                            if model == "m1" else types.SimpleNamespace(text="ok"))
    cfg = {"tools": [{"function_declarations": []}], "system_instruction": "x"}
    models.call("text", "hi", cfg)
    assert all(c.get("tools") for _, c in fake["fm"].seen)   # never called with tools stripped


def test_every_route_cooling_still_tries():
    models.reset_cooldowns()
    models.penalise("m1", 0, "429 RESOURCE_EXHAUSTED PerDay")
    assert models.cooling("m1", 0) and not models.cooling("m1", 1)
    models.reset_cooldowns()
    assert not models.cooling("m1", 0)


def test_clients_have_a_deadline(monkeypatch):
    monkeypatch.setattr(models, "_clients", {})
    cl = models.client("test-key-not-real")
    opts = cl._api_client._http_options
    assert opts.timeout == models.REQUEST_TIMEOUT_MS
