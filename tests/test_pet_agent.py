"""Pet mode: the typed panel's engine (core.pet_agent), its tool bridge
(core.pet_bridge) and the panel itself (hub_pet), with a fake model -- no
network, no live session."""
import threading
import types as pytypes

import pytest
from google.genai import types as gt

from core import pet_agent, pet_bridge


def _reply(*parts):
    return gt.GenerateContentResponse(candidates=[gt.Candidate(content=gt.Content(role="model", parts=list(parts)))])


def _call(name, **args):
    return gt.Part(function_call=gt.FunctionCall(name=name, args=args))


DECLS = [{"name": "open_app", "description": "open", "parameters": {"type": "OBJECT", "properties": {}}},
         {"name": "send_message", "description": "send", "parameters": {"type": "OBJECT", "properties": {}}}]


def test_classify_reads_intent_from_the_wording():
    assert pet_agent.classify("open Safari and go to github") == pet_agent.DO
    assert pet_agent.classify("please tidy my Downloads folder") == pet_agent.DO
    assert pet_agent.classify("Can you set a timer for 5 minutes") == pet_agent.DO
    assert pet_agent.classify("what is a monad?") == pet_agent.ASK
    assert pet_agent.classify("write me a cover letter") == pet_agent.ASK
    assert pet_agent.classify("explain this file") == pet_agent.ASK


def test_attach_file_reads_text_and_describes_binary(tmp_path):
    t = tmp_path / "notes.md"
    t.write_text("# Plan\nship pet mode")
    a = pet_agent.attach_file(str(t))
    assert "ship pet mode" in a.text and not a.inline
    b = tmp_path / "blob.bin"
    b.write_bytes(b"\x00\x01\x02" * 100)
    a = pet_agent.attach_file(str(b))
    assert "binary" in a.text
    with pytest.raises(FileNotFoundError):
        pet_agent.attach_file(str(tmp_path / "nope.txt"))


def test_attach_folder_lists_and_skips_noise(tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "app.py").write_text("print(1)")
    (tmp_path / "node_modules").mkdir()
    (tmp_path / "node_modules" / "junk.js").write_text("x")
    (tmp_path / "README.md").write_text("A tiny project")
    a = pet_agent.attach_folder(str(tmp_path))
    assert "app.py" in a.text and "README.md" in a.text and "A tiny project" in a.text
    assert "junk.js" not in a.text


def test_ask_streams_and_keeps_history(monkeypatch):
    seen = {}

    def fake_stream(task, contents, cfg, on_delta, cancel):
        seen["task"], seen["n"] = task, len(contents)
        on_delta("Hel")
        on_delta("Hello")
        return "Hello"

    monkeypatch.setattr(pet_agent, "stream", fake_stream)
    conv = pet_agent.Conversation()
    deltas = []
    out = pet_agent.ask(conv, "hi", [], on_delta=deltas.append)
    assert out == "Hello" and deltas[-1] == "Hello" and seen["task"] == "text"
    pet_agent.ask(conv, "again", [], on_delta=deltas.append)
    assert seen["n"] == 3                      # previous user + model turns travel along
    shot = pet_agent.Attachment("screen", "Screen", data=b"\xff\xd8jpeg", mime="image/jpeg", text="shot")
    pet_agent.ask(conv, "what's this", [shot], on_delta=deltas.append)
    assert seen["task"] == "vision"


def test_stream_falls_through_models_and_keeps_partial(monkeypatch):
    monkeypatch.setattr(pet_agent, "routes", lambda task: iter([("m1", 0, "k1"), ("m2", 0, "k1")]))

    class Chunk:
        def __init__(self, t):
            self.candidates = [pytypes.SimpleNamespace(content=pytypes.SimpleNamespace(
                parts=[pytypes.SimpleNamespace(text=t, thought=False)]))]

    class Models:
        def generate_content_stream(self, model, contents, config):
            if model == "m1":
                raise RuntimeError("503 UNAVAILABLE")
            yield Chunk("Hi ")
            yield Chunk("there")

    monkeypatch.setattr(pet_agent, "_client", lambda key: pytypes.SimpleNamespace(models=Models()))
    got = []
    out = pet_agent.stream("text", [], {}, got.append, threading.Event())
    assert out == "Hi there" and got == ["Hi ", "Hi there"]


def test_act_runs_tools_reports_steps_and_respects_approval(monkeypatch):
    script = [_reply(gt.Part(text="Opening it."), _call("open_app", app_name="Safari")),
              _reply(_call("send_message", receiver="Sam", message_text="hi")),
              _reply(gt.Part(text="Opened **Safari**. I did not send the message."))]
    calls = []
    monkeypatch.setattr(pet_agent, "generate", lambda task, contents, cfg: script.pop(0))
    events = []

    def execute(name, args):
        calls.append((name, args))
        return "Opened Safari."

    asked = []
    out = pet_agent.act(pet_agent.Conversation(), "open safari and text Sam", [], decls=DECLS, execute=execute,
                        on_event=events.append, approve=lambda n, a, l: asked.append(n) or False)
    assert calls == [("open_app", {"app_name": "Safari"})]          # send_message was never executed
    assert asked == ["send_message"]
    states = [(e.get("name"), e.get("state")) for e in events if e["type"] == "step"]
    assert ("open_app", "running") in states and ("open_app", "done") in states
    assert ("send_message", "refused") in states
    assert any(e["type"] == "note" and e["text"] == "Opening it." for e in events)
    assert "Safari" in out


def test_act_stops_on_cancel_and_unknown_tools(monkeypatch):
    monkeypatch.setattr(pet_agent, "generate", lambda task, contents, cfg: _reply(_call("rm_rf_everything")))
    events = []
    cancel = threading.Event()

    def on_event(e):
        events.append(e)
        cancel.set()

    out = pet_agent.act(pet_agent.Conversation(), "do it", [], decls=DECLS, execute=lambda n, a: "x",
                        on_event=on_event, approve=lambda *a: True, cancel=cancel)
    assert out == "Stopped."
    assert events[0]["state"] == "failed"


def test_bridge_hides_talking_tools_and_adds_look():
    mod = pytypes.ModuleType("fake_main")
    mod.TOOL_DECLARATIONS = [{"name": "open_app"}, {"name": "screen_process"}, {"name": "shutdown_jarvis"}]

    class Live:
        _loop = None
        _plugin_registry = pytypes.SimpleNamespace(get_tool_declarations=lambda: [{"name": "plug"}])
    Live.__module__ = "fake_main"
    import sys
    sys.modules["fake_main"] = mod
    try:
        pet_bridge.install(Live())
        names = [d["name"] for d in pet_bridge.declarations()]
        assert names == ["open_app", "plug", "look_at_screen"]
        with pytest.raises(RuntimeError):
            pet_bridge.execute("open_app", {})                      # no event loop yet: a clear error
    finally:
        pet_bridge.install(None)
        sys.modules.pop("fake_main", None)


def test_panel_streams_steps_and_approval_offscreen(monkeypatch):
    from PyQt6.QtWidgets import QApplication
    import hub_pet
    app = QApplication.instance()
    panel = hub_pet.PetPanel()
    panel.open()
    assert panel.isVisible() and not panel._sugg.isHidden()
    panel.msgs = [{"role": "you", "text": "open safari", "mode": "do"}, {"role": "jarvis", "text": ""}]
    panel._busy = True
    panel._on_event({"type": "step", "name": "open_app", "args": {"app_name": "Safari"}, "state": "running",
                     "result": ""})
    panel._on_event({"type": "step", "name": "open_app", "args": {"app_name": "Safari"}, "state": "done",
                     "result": "Opened Safari."})
    panel._delta.emit("All done")
    app.processEvents()
    roles = [m["role"] for m in panel.msgs]
    assert roles == ["you", "step", "jarvis"]                        # one row per step, updated in place
    panel._on_done("Opened **Safari**.", True)
    panel._render()
    assert "Opened Safari" in panel._log.toPlainText()
    assert panel._go.toolTip().startswith("Send")

    # approval: a worker thread blocks until Allow/Deny in the panel
    result = {}
    t = threading.Thread(target=lambda: result.setdefault("ok", panel._approve("send_message", {"to": "Sam"}, "APPROVAL")))
    t.start()
    for _ in range(100):
        app.processEvents()
        if panel._approval is not None:
            break
        t.join(0.01)
    assert not panel._appr.isHidden()
    panel._answer_approval(True)
    t.join(2)
    assert result["ok"] is True and panel._appr.isHidden()
    panel.new_chat()
    assert panel.msgs == [] and not panel._sugg.isHidden()
    panel.hide()


def test_routes_skip_cooled_down_models(monkeypatch):
    from core import models
    monkeypatch.setattr(models, "api_keys", lambda: ["k1", "k2"])
    monkeypatch.setattr(models, "candidates", lambda task: ("m1", "m2"))
    models.reset_cooldowns()
    assert [(m, i) for m, i, _ in pet_agent.routes("text")][:4] == [("m1", 0), ("m1", 1), ("m2", 0), ("m2", 1)]
    pet_agent._penalise("m1", 0, "429 RESOURCE_EXHAUSTED GenerateRequestsPerDayPerProjectPerModel-FreeTier")
    pet_agent._penalise("m2", 1, "503 UNAVAILABLE")
    left = [(m, i) for m, i, _ in pet_agent.routes("text")]
    assert ("m1", 0) not in left and ("m2", 0) not in left and ("m1", 1) in left
    assert left[-1][0] == "gemini-flash-lite-latest"              # the last-resort model is always offered
    models.reset_cooldowns()
