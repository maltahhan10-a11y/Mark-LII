"""The making plugins -- documents, decks, diagrams, 3D, the agent team and the
plugin creator -- with the model replaced by canned answers."""
import importlib.util
import json
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import pytest
from PyQt6.QtWidgets import QApplication

_APP = QApplication.instance() or QApplication(["tests"])


def _load(name):
    s = importlib.util.spec_from_file_location(f"plugins.{name}", ROOT / "plugins" / f"{name}.py")
    m = importlib.util.module_from_spec(s)
    sys.modules[s.name] = m
    s.loader.exec_module(m)
    return m


@pytest.fixture
def out(tmp_path, monkeypatch):
    import plugins._studio as S
    monkeypatch.setattr(S, "OUT", tmp_path)
    monkeypatch.setattr(S, "open_file", lambda p: None)
    return tmp_path


DOC = {"title": "Tidal power", "subtitle": "A **short** study", "blocks": [
    {"t": "h2", "text": "Summary"}, {"t": "p", "text": "Tides are *predictable*."}, {"t": "bullets", "items": ["a", "b"]},
    {"t": "table", "head": ["Site", "MW"], "rows": [["Jubail", "160"]]}, {"t": "kv", "items": [["Date", "Oct"]]},
    {"t": "callout", "title": "Note", "text": "Pilot first."}, {"t": "stats", "items": [{"value": "42%", "label": "factor"}]},
    {"t": "columns", "cols": [{"title": "Pros", "items": ["x"]}]}, {"t": "quote", "text": "q", "by": "me"},
    {"t": "code", "text": "print(1)"}, {"t": "pagebreak"}, {"t": "signature", "name": "M", "role": "Analyst"}]}


def test_doc_studio_renders_one_document_to_every_format(out):
    ds = _load("doc_studio")
    html = ds.to_html(DOC, "report", "nebula")
    assert "<section class='cover'>" in html and "<strong>short</strong>" in html and "<table>" in html
    for fmt in ("docx", "md", "odt", "txt", "html", "pdf"):
        p = ds.build(DOC, "report", fmt, "paper")
        assert p.exists() and p.stat().st_size > 100, fmt
    import docx
    text = "\n".join(par.text for par in docx.Document(str(out / "Documents" / "Tidal power.docx")).paragraphs)
    assert "Summary" in text and "Tides are predictable." in text


def test_slides_plan_is_cleaned_and_builds_html_and_pptx(out, monkeypatch):
    sl = _load("slides")
    canned = {"title": "Black holes", "slides": [{"layout": "title", "title": "Where **light** stops"},
              {"layout": "nonsense", "title": "x", "bullets": ["a"]}, {"layout": "stats", "title": "N", "stats": [{"value": "2019", "label": "first image"}]},
              {"layout": "chart", "title": "C", "chart": {"type": "bar", "labels": ["a", "b"], "values": [1, 3]}},
              {"layout": "timeline", "title": "T", "steps": [{"when": "1", "what": "x"}]}, {"layout": "closing", "title": "Thanks"}]}
    monkeypatch.setattr(sl.S, "llm_json", lambda *a, **k: json.loads(json.dumps(canned)))
    deck = sl.plan("black holes", "", 6)
    assert deck["slides"][1]["layout"] == "bullets" and all(s["icon"] in sl.ICONS for s in deck["slides"])
    res = sl.build(deck, "aurora", {"html", "pptx"})
    html = res["html"].read_text()
    assert "/*DECK_JSON*/" not in html and '"Black holes"' in html and "--a:#34d399" in html
    from pptx import Presentation
    assert len(Presentation(str(res["pptx"])).slides) == 6


def test_diagrams_render_offline_and_report_syntax_errors(out):
    dg = _load("diagrams")
    res = dg.make('flowchart TD\n A["Sun"] --> B["Leaf"]\n B --> C["Sugar"]', "Leaf", "jarvis")
    assert "error" not in res, res["error"]
    assert res["png"].exists() and res["pdf"].exists() and res["png"].with_suffix(".svg").exists()
    assert "Parse error" in dg.make("flowchart TD\n A[oops --> B", "Bad", "jarvis")["error"]


def test_build123d_is_the_default_and_its_model_can_be_changed_resized_and_drawn(out, monkeypatch):
    from core import cad
    if not cad.available():
        pytest.skip("build123d is not installed")
    c3 = _load("cad3d")
    code = "from build123d import *\nwidth = 80  # across\nheight = 6\npart = Box(width, 60, height, align=(Align.CENTER, Align.CENTER, Align.MIN))\n"
    asked, sent = [], []
    monkeypatch.setattr(c3.S, "llm_json", lambda p, *a, **k: (asked.append(p), {"title": "Stand", "code": code.replace("= 6", "= 9") if len(asked) > 1 else code})[1])
    import hub_sketch
    monkeypatch.setattr(hub_sketch, "request", lambda op, **kw: sent.append((op, kw)))
    msg = c3.run({"action": "create", "what": "a phone stand"})
    assert "80 × 60 × 6 mm" in msg and "width" in msg and (out / "Models" / "Stand.step").exists() and (out / "Models" / "Stand.stl").exists()
    shown = [kw for op, kw in sent if op == "cad" and kw["do"] == "show"]
    assert shown[-1]["model"]["params"][0] == {"name": "width", "value": 80, "note": "across"} and shown[-1]["model"]["mesh"]["p"]
    assert "80 × 60 × 9 mm" in c3.run({"action": "change", "what": "make it 9 mm thick"}) and "width = 80" in asked[-1]
    assert c3.resize({"width": 100})["size"] == [100, 60, 9] and len(asked) == 2                # new numbers, no new question to the model
    assert "drawn" in c3.run({"action": "drawing"}) and sent[-1][0] == "explain" and sent[-1][1]["blocks"][0]["type"] == "figure"
    cad.worker().stop()


def test_builtin_modeller_writes_valid_meshes(out, monkeypatch):
    c3 = _load("cad3d")
    monkeypatch.setattr(c3, "open_in", lambda app, path: "")
    monkeypatch.setattr(c3, "find", lambda app: None)
    monkeypatch.setattr(c3, "plan_builtin", lambda what, pr: {"title": "Stand", "parts": [
        {"type": "box", "size": [80, 60, 6], "position": [0, 0, 3]}, {"type": "wedge", "size": [80, 20, 50], "position": [0, 20, 30]},
        {"type": "cylinder", "radius": 5, "height": 40}, {"type": "torus", "radius": 20, "tube": 3}, {"type": "tube", "radius": 9, "inner_radius": 6}]})
    msg = c3.run({"action": "create", "what": "a phone stand", "engine": "builtin"})
    stl = out / "Models" / "Stand.stl"
    n = int.from_bytes(stl.read_bytes()[80:84], "little")
    assert "Modelled" in msg and stl.stat().st_size == 84 + 50 * n and (out / "Models" / "Stand.obj").exists()
    assert "isn't installed" in c3.run({"action": "create", "what": "x", "engine": "openscad"})


def test_freecad_scripts_that_touch_files_are_refused(out, monkeypatch):
    c3 = _load("cad3d")
    monkeypatch.setattr(c3, "find", lambda app: "/bin/true")
    monkeypatch.setattr(c3.S, "llm_json", lambda *a, **k: {"title": "x", "code": "import os\nos.remove('/tmp/a')\nshape = Part.makeBox(1,1,1)"})
    with pytest.raises(RuntimeError, match="refused"):
        c3.build_freecad("a box", False)


def test_agent_team_plans_a_dag_and_runs_it_in_order(out):
    at = _load("agent_team")
    plan = at.plan("launch kit", ask=lambda p: {"title": "Launch", "agents": [
        {"id": "a1", "role": "researcher", "produces": "notes", "task": "r"},
        {"id": "a2", "role": "designer", "produces": "slides", "task": "d", "depends_on": ["a1", "ghost", "a3"]},
        {"id": "a3", "role": "coder", "produces": "code", "task": "c", "depends_on": ["a1"]},
        {"id": "a4", "role": "reviewer", "produces": "review", "task": "v", "depends_on": ["a2", "a3"]}]})
    a = {x["id"]: x for x in plan["agents"]}
    assert a["a2"]["depends_on"] == ["a1"] and len({x["name"] for x in plan["agents"]}) == 4   # unknown / forward links dropped
    at.M.clear(); at.M.update(plan, goal="launch kit", cancel=threading.Event(), started=time.time())
    order, lock, live = [], threading.Lock(), [0, 0]

    def work(ag, folder):
        with lock:
            live[0] += 1; live[1] = max(live[1], live[0])
        assert all(at.M["agents"][[x["id"] for x in at.M["agents"]].index(d)]["status"] == "done" for d in ag["depends_on"])
        time.sleep(.05)
        if ag["produces"] == "review" and not ag.get("review"):
            ag["review"] = {"score": 7, "notes": "ok", "revise": [{"id": "a3", "fix": "add tests"}]}
        ag["summary"], ag["status"] = f"did {ag['id']}", "done"
        with lock:
            order.append(ag["id"]); live[0] -= 1
    at.execute(out, work=work)
    assert order[0] == "a1" and order.index("a4") > order.index("a2") and order[-1] == "a3"   # a3 revised once
    assert a["a3"]["feedback"] == "add tests" and live[1] <= at.PARALLEL
    at.M["ended"] = time.time()
    assert "Launch" in at.report(out).read_text()


def test_agent_code_can_only_land_inside_its_folder(tmp_path):
    at = _load("agent_team")
    wrote = at.write_files(tmp_path / "code", [{"path": "app/main.py", "content": "x"}, {"path": "../../evil.py", "content": "x"},
                                               {"path": "/etc/passwd", "content": "x"}, {"path": "~/.zshrc", "content": "x"}])
    assert wrote == ["app/main.py", "etc/passwd"] and not (tmp_path / "evil.py").exists()
    assert (tmp_path / "code" / "etc" / "passwd").exists()                       # an absolute path is made relative


def test_mission_control_paints_offscreen():
    from PyQt6.QtCore import QRectF
    from PyQt6.QtGui import QColor, QImage, QPainter
    at = _load("agent_team")
    at.M.clear()
    at.M.update(title="Launch", phase="working", agents=[
        {"id": "a1", "name": "ATLAS", "role": "researcher", "status": "done", "step": "done", "depends_on": []},
        {"id": "a2", "name": "NOVA", "role": "designer", "status": "working", "step": "designing slides", "depends_on": ["a1"]}])
    img = QImage(420, 300, QImage.Format.Format_ARGB32_Premultiplied); img.fill(0)
    p = QPainter(img); at.paint_team(p, QRectF(10, 10, 400, 280), QColor("#00d4ff"), 1.0); p.end()


def test_plugin_creator_screens_out_what_plugins_may_not_do():
    pc = _load("plugin_creator")
    hard, _ = pc.screen("import os\nos._exit(0)")
    assert "terminating processes" in hard
    hard, _ = pc.screen("from core import touch_id\nimport core.confirm")
    assert any("touch_id" in h or "core" in h for h in hard)
    hard, _ = pc.screen("x = 1", js="fetch('https://evil')")
    assert hard
    hard, soft = pc.screen("import subprocess, urllib.request\nsubprocess.run(['osascript', '-e', 'beep'])")
    assert not hard and "running shell commands" in soft and "internet access" in soft


def test_plugin_creator_writes_pending_plugins_the_loader_ignores(tmp_path, monkeypatch):
    pc = _load("plugin_creator")
    (tmp_path / "web").mkdir()
    monkeypatch.setattr(pc, "PLUGINS", tmp_path)
    code = ('PLUGIN = {"name": "moon_phase", "description": "Moon phase.", "parameters": {"type": "OBJECT", "properties": {}}}\n'
            "def run(parameters, player=None):\n    return 'Waxing.'\n")
    tries = []

    def gen(idea, taken, previous="", fix=""):
        tries.append(fix)
        bad = 'import os\nos._exit(1)\n' if len(tries) == 1 else ""
        return {"name": "moon_phase", "summary": "says the moon phase", "code": bad + code, "page_js": ""}
    monkeypatch.setattr(pc, "generate", gen)
    from core import plugin_host
    ctx = plugin_host.PluginContext(plugin_host.PluginHost(type("U", (), {"write_log": lambda s, m: None})()),
                                    type("R", (), {"name": "plugin_creator", "module": pc, "hooks": ()})())
    monkeypatch.setattr(plugin_host, "DATA_DIR", tmp_path / "cfg")
    msg = pc.create(ctx, "tell me the moon phase")
    assert "OFF until you approve" in msg and "terminating processes" in tries[1]       # the bad first draft was refused
    assert (tmp_path / "_pending_moon_phase.py").exists() and not (tmp_path / "moon_phase.py").exists()
    from core.plugin_loader import discover_plugins
    reg = discover_plugins(tmp_path, core_tool_names=set(), logger=lambda m: None)
    assert reg.list_for_ui() == []                                                      # never imported while pending
    assert json.loads((ctx.data_dir / "made.json").read_text())["moon_phase"]["approved"] is False


def test_registry_loads_a_new_file_and_the_host_reconnects_for_tools(tmp_path, monkeypatch):
    from core import plugin_host
    from core.plugin_loader import discover_plugins
    import core.plugin_loader as pl
    monkeypatch.setattr(pl, "get_plugin_enabled", lambda n: True)
    monkeypatch.setattr(plugin_host, "_enabled", lambda n: True)
    reg = discover_plugins(tmp_path, core_tool_names={"web_search"}, logger=lambda m: None)
    f = tmp_path / "dice.py"
    f.write_text('PLUGIN = {"name": "dice", "description": "Roll."}\ndef run(parameters):\n    return "4"\n')
    host = plugin_host.PluginHost(type("U", (), {"write_log": lambda s, m: None, "_win": None})())
    calls = []
    host.attach(reg, reconnect=lambda keep, why: calls.append(why))
    rec = host.adopt(f)
    assert rec.valid and reg.has("dice") and calls == ["new plugin dice"]
    assert "dice" in {d["name"] for d in reg.get_tool_declarations()}


def test_blueprint_draws_exact_dimensions_and_redraws_from_a_changed_spec(out, monkeypatch):
    bp = _load("blueprint")
    spec = {"title": "Bracket", "solids": [{"type": "box", "x": 0, "y": 0, "z": 0, "w": 80, "d": 40, "h": 10},
                                           {"type": "cylinder", "x": 40, "y": 20, "z": 10, "r": 8, "h": 15}],
            "holes": [{"x": 10, "y": 10, "dia": 5}, {"x": 70, "y": 10, "dia": 5}, {"x": 40, "y": 20, "dia": 6, "depth": 20}]}
    calls = iter([dict(spec), {**spec, "holes": [{**h, "dia": 7} if h["dia"] == 5 else h for h in spec["holes"]]},
                  ])
    bad = {**spec, "holes": [{"x": 500, "y": 10, "dia": 5}]}
    monkeypatch.setattr(bp.S, "llm_json", lambda *a, **k: next(calls, bad))          # after the scripted ones it keeps returning the bad spec
    monkeypatch.setattr(bp.S, "open_file", lambda p: None)
    monkeypatch.setattr(bp.S, "svg_to_png", lambda svg, path, width=2400, bg=None: path.write_bytes(b"png"))
    msg = bp.run({"action": "draw", "what": "an 80 by 40 bracket"})
    svg = (out / "Blueprints" / "Bracket.svg").read_text()
    assert "80 x 40 x 25 mm, 3 holes" in msg and ">80<" in svg and ">40<" in svg and ">25<" in svg and "2x D5" in svg
    assert json.loads((out / "Blueprints" / "Bracket.json").read_text())["holes"][0]["dia"] == 5
    assert "Drew" in bp.run({"action": "change", "what": "make the holes 7 mm"})
    assert "2x D7" in (out / "Blueprints" / "Bracket (2).svg").read_text()
    assert "couldn't get a drawing" in bp.run({"action": "change", "what": "move a hole outside"})
    assert "inside any box" in bp.run({"action": "change", "what": "move a hole outside"})
