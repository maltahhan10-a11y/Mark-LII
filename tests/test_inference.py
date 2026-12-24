"""Phase 6: provider abstraction, routing, Local Only Mode, single-flight queue.

No network: requests are mocked and providers are faked. The live LM Studio
benchmark lives in research/model-evaluations/, not here.
"""
import json
import threading
import time

import pytest

from core import inference, models


def _cfg(monkeypatch, cfg):
    monkeypatch.setattr(inference, "_config", lambda: dict(cfg))


class FakeProvider(inference.Provider):
    name = "lmstudio"
    supports_tools = True

    def __init__(self, text="local answer", delay=0.0):
        self.text = text
        self.delay = delay
        self.seen = []
        self.intervals = []

    def healthy(self, timeout=3.0):
        return True

    def models(self, timeout=3.0):
        return ["fake-model"]

    def complete(self, messages, tools=None, timeout=120.0, max_tokens=600,
                 cancel_event=None):
        t0 = time.perf_counter()
        self.seen.append(messages)
        if self.delay:
            time.sleep(self.delay)
        self.intervals.append((t0, time.perf_counter()))
        return inference.InferenceResult(content=self.text, provider=self.name,
                                         model="fake-model", latency_ms=1.0)


# ── routing ────────────────────────────────────────────────────────────────

def test_route_defaults_to_cloud(monkeypatch):
    _cfg(monkeypatch, {})
    assert inference.route_for("text") == "gemini"
    assert inference.route_for("vision") == "gemini"


def test_route_prefer_local_diverts_text_only(monkeypatch):
    _cfg(monkeypatch, {"local_first": True})
    assert inference.route_for("text") == "lmstudio"
    assert inference.route_for("code") == "lmstudio"
    assert inference.route_for("vision") == "gemini"


def test_route_local_only_blocks_vision(monkeypatch):
    _cfg(monkeypatch, {"local_only": True})
    assert inference.route_for("text") == "lmstudio"
    with pytest.raises(inference.LocalOnlyError):
        inference.route_for("vision")


def test_gemini_provider_refuses_under_local_only(monkeypatch):
    _cfg(monkeypatch, {"local_only": True})
    with pytest.raises(inference.LocalOnlyError):
        inference.provider("gemini").complete("hi")


# ── LM Studio provider parsing (mocked HTTP) ───────────────────────────────

class _Resp:
    status_code = 200

    def __init__(self, data, lines=None):
        self._data = data
        self._lines = lines or []

    def raise_for_status(self):
        pass

    def json(self):
        return self._data

    def iter_lines(self):
        return iter(self._lines)

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_lmstudio_complete_parses_content_and_tools(monkeypatch):
    payload = {"choices": [{"message": {"content": "hello", "tool_calls": [
        {"id": "1", "function": {"name": "web_search",
                                 "arguments": '{"query": "m5"}'}}]}}],
        "usage": {"total_tokens": 9}}
    monkeypatch.setattr("requests.post", lambda *a, **k: _Resp(payload))
    monkeypatch.setattr("requests.get",
                        lambda *a, **k: _Resp({"data": [{"id": "m1"}]}))
    p = inference.LMStudioProvider(url="http://x:9", model="m1")
    assert p.healthy() is True
    assert p.models() == ["m1"]
    r = p.complete("hi")
    assert r.content == "hello"
    assert r.tool_calls == [{"id": "1", "name": "web_search",
                             "arguments": {"query": "m5"}}]
    assert r.provider == "lmstudio" and r.usage["total_tokens"] == 9


def test_lmstudio_stream_and_cancellation(monkeypatch):
    lines = [b'data: {"choices":[{"delta":{"content":"Hel"}}]}',
             b'data: {"choices":[{"delta":{"content":"lo"}}]}',
             b"data: [DONE]"]
    monkeypatch.setattr("requests.post", lambda *a, **k: _Resp({}, lines))
    p = inference.LMStudioProvider(url="http://x:9", model="m1")
    ev = [(e.get("text") or "") for e in p.stream("hi")]
    done = list(p.stream("hi"))[-1]
    assert "".join(ev) == "Hello"
    assert done["type"] == "done" and done["content"] == "Hello"

    cancel = threading.Event()
    cancel.set()
    with pytest.raises(inference.Cancelled):
        p.complete("hi", cancel_event=cancel)


def test_lmstudio_unreachable_is_typed_error(monkeypatch):
    def boom(*a, **k):
        raise ConnectionError("refused")
    monkeypatch.setattr("requests.post", boom)
    p = inference.LMStudioProvider(url="http://x:9", model="m1")
    with pytest.raises(inference.InferenceUnavailable):
        p.complete("hi")


# ── models.call diversion ──────────────────────────────────────────────────

def test_models_call_diverts_to_local(monkeypatch):
    monkeypatch.delenv("MARKLII_NO_LOCAL", raising=False)  # conftest sets it
    _cfg(monkeypatch, {"local_first": True})
    fake = FakeProvider(text='{"a": 1}')
    monkeypatch.setitem(inference._PROVIDERS, "lmstudio", fake)
    monkeypatch.setattr(models, "client",
                        lambda k="": (_ for _ in ()).throw(AssertionError("cloud touched")))
    r = models.call("text", "give me json",
                    config_overrides={"response_mime_type": "application/json"})
    assert r.text == '{"a": 1}'
    msgs = fake.seen[0]
    assert "JSON" in msgs[0]["content"]  # json-mode instruction prepended
    assert msgs[-1]["content"] == "give me json"


def test_models_call_local_only_never_falls_back_to_cloud(monkeypatch):
    _cfg(monkeypatch, {"local_only": True})
    monkeypatch.setattr(models, "api_keys", lambda: ["k"])
    monkeypatch.setattr(models, "client",
                        lambda k="": (_ for _ in ()).throw(AssertionError("cloud touched")))
    with pytest.raises(RuntimeError, match="Local Only"):
        models.call("vision", "what do you see")


def test_models_call_tool_history_stays_cloud(monkeypatch):
    _cfg(monkeypatch, {"local_first": True})
    part = type("P", (), {"text": None, "function_call": object(),
                          "function_response": None, "inline_data": None})()
    content = type("C", (), {"parts": [part], "role": "model"})()
    assert inference.should_use_local("text", [content]) is False


# ── shared-model queue: one model, serialised ──────────────────────────────

def test_inference_service_serialises_local_calls(monkeypatch):
    _cfg(monkeypatch, {"local_only": True})
    fake = FakeProvider(delay=0.15)
    monkeypatch.setitem(inference._PROVIDERS, "lmstudio", fake)
    svc = inference.InferenceService(parallel=1)
    threads = [threading.Thread(target=svc.complete, args=("text", "hi"))
               for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10)
    assert len(fake.intervals) == 2
    (s1, e1), (s2, e2) = sorted(fake.intervals)
    assert s2 >= e1 - 0.01  # second request waited for the first: one shared model
    st = svc.status()
    assert st["requests"] == 2 and st["active"] == 0 and st["local_only"] is True


def test_inference_service_surfaces_clear_local_failure(monkeypatch):
    _cfg(monkeypatch, {"local_only": True})
    class Down(FakeProvider):
        def complete(self, *a, **k):
            raise inference.InferenceUnavailable("server down")
    monkeypatch.setitem(inference._PROVIDERS, "lmstudio", Down())
    svc = inference.InferenceService(parallel=1)
    with pytest.raises(inference.InferenceUnavailable):
        svc.complete("text", "hi")
    assert svc.state["errors"] == 1 and svc.state["active"] == 0


def test_heavy_routing_and_swap(monkeypatch):
    _cfg(monkeypatch, {})  # default: cloud
    assert inference.route_for("heavy") == "gemini"
    _cfg(monkeypatch, {"local_first": True})
    assert inference.route_for("heavy") == "lmstudio-heavy"
    _cfg(monkeypatch, {"local_only": True, "inference": {"heavy_model": "qwen3-14b"}})
    assert inference.route_for("heavy") == "lmstudio-heavy"

    fake = FakeProvider(text="deep answer")
    monkeypatch.setitem(inference._PROVIDERS, "lmstudio-heavy", fake)
    calls = []

    class R:
        returncode = 0

    def runner(cmd, **kw):
        calls.append(cmd)
        return R()

    svc = inference.InferenceService(parallel=1)
    svc._swap_runner = runner
    r = svc.complete("heavy", "think hard")
    assert r.content == "deep answer"
    assert len(calls) == 2
    assert calls[0][1:] == ["unload", "qwen3-8b"]
    assert calls[1][1] == "load" and "qwen3-14b" in calls[1] and "8192" in calls[1]


def test_set_local_only_persists_and_preserves_keys(monkeypatch, tmp_path):
    path = tmp_path / "api_keys.json"
    path.write_text(json.dumps({"gemini_api_key": "secret", "user_name": "Mo"}))
    monkeypatch.setattr(inference, "CONFIG_PATH", path)
    monkeypatch.setattr(models, "CONFIG_PATH", path)
    monkeypatch.setattr(inference, "_config",
                        lambda: json.loads(path.read_text()))
    assert inference.set_local_only(True) is True
    data = json.loads(path.read_text())
    assert data["local_only"] is True
    assert data["gemini_api_key"] == "secret" and data["user_name"] == "Mo"
    assert inference.set_local_only(False) is False
