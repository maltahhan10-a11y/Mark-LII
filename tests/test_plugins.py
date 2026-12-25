"""The plugin host (pages, Holo displays, services, events, shutdown) and the
bundled plugins' own logic -- no network, no microphone, no model calls."""
import importlib.util
import json
import os
import re
import sys
import threading
import time
import wave
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import numpy as np
import pytest
from PyQt6.QtWidgets import QApplication

_APP = QApplication.instance() or QApplication([])

from core import plugin_host
from core.plugin_loader import discover_plugins


def _load(name):
    s = importlib.util.spec_from_file_location(f"plugins.{name}", ROOT / "plugins" / f"{name}.py")
    m = importlib.util.module_from_spec(s)
    sys.modules[s.name] = m
    s.loader.exec_module(m)
    return m


@pytest.fixture
def enabled(monkeypatch):
    state = {}
    monkeypatch.setattr(plugin_host, "_enabled", lambda n: state.get(n, True))
    import core.plugin_loader as pl
    monkeypatch.setattr(pl, "get_plugin_enabled", lambda n: state.get(n, True))
    return state


def _pump(ms=60):
    end = time.time() + ms / 1000
    while time.time() < end:
        _APP.processEvents()
        time.sleep(0.005)


def test_every_bundled_plugin_loads_and_none_collide_with_core_tools(enabled):
    core = set(re.findall(r'"name":\s*"([a-z_]+)"', (ROOT / "main.py").read_text()))
    reg = discover_plugins(ROOT / "plugins", core_tool_names=core, logger=lambda m: None)
    rows = {r["name"]: r for r in reg.list_for_ui()}
    want = {"orb_skin", "weather_fx", "music_visualizer", "holo_widgets", "boot_cinematic", "interpreter", "lecture", "find_files",
            "doc_studio", "make_presentation", "make_diagram", "model_3d", "blueprint", "agent_team", "plugin_creator",
            "reactor_show", "vision_search", "holo_lab", "holo_feeds", "workout", "nutrition", "disk_map", "flashcards"}
    assert want <= set(rows), rows
    assert all(rows[n]["valid"] for n in want), {n: rows[n]["error"] for n in want}
    tools = {d["name"] for d in reg.get_tool_declarations()}
    assert {"orb_skin", "interpreter", "lecture", "find_files", "doc_studio", "make_presentation", "make_diagram",
            "model_3d", "blueprint", "agent_team", "plugin_creator", "reactor_show", "vision_search", "workout", "nutrition", "disk_map", "flashcards"} <= tools
    assert not tools & {"weather_fx", "music_visualizer", "holo_widgets", "boot_cinematic", "holo_lab", "holo_feeds"}   # visual-only
    assert rows["weather_fx"]["kind"] == "visual + service" and "voice" in rows["orb_skin"]["kind"]


class _Rec:
    def __init__(self, name, module, hooks):
        self.name, self.module, self.hooks, self.run = name, module, hooks, None


class _Reg:
    def __init__(self, recs):
        self._r = recs

    def records(self):
        return self._r


def _host():
    ui = type("UI", (), {"write_log": lambda self, m: None, "_win": None})()
    return plugin_host.PluginHost(ui)


def test_host_injects_pages_starts_services_and_follows_the_switch(enabled, tmp_path, monkeypatch):
    monkeypatch.setattr(plugin_host, "WEB_DIR", tmp_path)
    (tmp_path / "x.js").write_text("JP.register('demo', {})")
    calls = []
    mod = type(sys)("demo")
    mod.PAGES = {"orb": "x.js"}
    mod.start = lambda ctx: calls.append("start")
    mod.stop = lambda ctx: calls.append("stop")
    mod.on_page = lambda ctx, page: calls.append(("page", page))
    mod.on_event = lambda ctx, kind, *a: calls.append((kind,) + a)
    mod.on_shutdown = lambda ctx: 0.05
    host, js = _host(), []
    host.page_ready("orb", js.append)                       # the page can come first...
    host.attach(_Reg([_Rec("demo", mod, ("PAGES", "start", "stop", "on_event", "on_shutdown"))]))
    _pump()
    assert "start" in calls and ("page", "orb") in calls
    assert any("JP.register('demo'" in c for c in js) and any("JP.setEnabled('demo', true)" in c for c in js)
    host.emit("transcript", "user", "hello")
    _pump()
    assert ("transcript", "user", "hello") in calls
    enabled["demo"] = False
    host.set_enabled("demo", False)
    _pump()
    assert calls.count("stop") == 1 and any("JP.setEnabled('demo', false)" in c for c in js)
    enabled["demo"] = True
    host.set_enabled("demo", True)
    _pump()
    t = threading.Thread(target=host.shutdown, args=(1.0,))
    t.start()
    while t.is_alive():
        _pump(10)
    assert calls.count("start") == 2


def test_a_broken_hook_never_takes_the_host_down(enabled):
    mod = type(sys)("bad")
    mod.start = lambda ctx: 1 / 0
    host = _host()
    host.attach(_Reg([_Rec("bad", mod, ("start",))]))
    _pump()                                                   # no exception escapes


def test_holo_desk_takes_plugin_displays_on_and_off():
    import hub_holodesk as hd
    v = hd.HoloDeskView()
    drawn = []
    v.add_display("radar", "WEATHER RADAR", lambda p, r, c, now: drawn.append(r.width()))
    assert ("radar", "WEATHER RADAR") in v.displays and len(v._wheel_items()) == 0
    v.resize(900, 600); v.spawn("radar", .5, .5)
    v.panels[-1].born -= 2                                     # past its materialise animation
    v.grab()
    assert drawn
    v.remove_display("radar")
    assert ("radar", "WEATHER RADAR") not in v.displays and all(p.closing >= 0 for p in v.panels if p.kind == "radar")


def test_orb_skin_names_and_cycling():
    m = _load("orb_skins")
    assert m.resolve("Ferrofluid") == "ferro" and m.resolve("galaxy") == "nebula" and m.resolve("mark 3") == "mk3"
    assert m.resolve("next", "mk3") == "mark1" and m.resolve("banana") is None


def test_weather_codes_become_effects():
    m = _load("weather_fx")
    assert [m.kind_for(c) for c in (0, 3, 45, 61, 73, 95)] == ["clear", "clouds", "fog", "rain", "snow", "thunder"]
    assert m.kind_for(0, dust=400) == "dust" and m.kind_for(61, dust=400) == "rain"
    d = m.describe({"weather_code": 65, "precipitation": 6, "wind_speed_10m": 40, "wind_direction_10m": 270,
                    "temperature_2m": 18.4, "is_day": 0}, 0, "London")
    assert d["kind"] == "rain" and d["intensity"] == 1.0 and d["wind"] == 1.0 and not d["day"] and d["label"] == "RAIN 18° · LONDON"


def test_the_weather_stays_inside_the_reactor_and_its_words_go_to_the_header():
    """On the PC it was a brown square with "DUST 12" printed across the reactor."""
    js = (ROOT / "plugins" / "web" / "weather_fx.js").read_text(encoding="utf-8")
    assert "mask-image" in js and "closest-side" in js and "textContent" not in js
    m, said = _load("weather_fx"), []
    ctx = type("Ctx", (), {"state": {}, "win": type("Win", (), {"set_weather": lambda self, words: said.append(words)})()})()
    m._say(ctx, "DUST 12°")
    m.stop(ctx)
    assert said == ["DUST 12°", ""]


def test_music_analyzer_finds_the_beat_and_falls_silent():
    m = _load("music_visualizer")
    a, R = m.Analyzer(), 16000
    t = np.arange(R * 3) / R
    sig = 0.2 * np.sin(2 * np.pi * 440 * t)
    for k in range(6):
        s = int(k * .5 * R)
        sig[s:s + 1600] += 0.9 * np.sin(2 * np.pi * 60 * t[:1600]) * np.exp(-t[:1600] * 30)
    beats, out = 0, None
    for i in range(0, len(sig) - 512, 512):
        out = a.feed(sig[i:i + 512].astype(np.float32), i / R)
        beats += out["beat"]
    assert out["playing"] and beats >= 4 and len(out["bands"]) == 16 and max(out["bands"]) > .5
    for i in range(40):
        out = a.feed(np.zeros(512, np.float32), 4 + i * .032)
    assert not out["playing"] and out["level"] == 0


def test_interpreter_instruction_and_subtitles():
    m = _load("interpreter")
    assert "English ⇄ Arabic" in m.instruction("English", "Arabic") and "ONLY its faithful translation" in m.instruction("English", "Arabic")
    w = m.Subtitles("English", "Arabic")
    w.heard("user", "Where is the station?"); w.heard("jarvis", "أين المحطة؟")
    assert w.src == "Where is the station?" and w.dst == "أين المحطة؟"
    w.heard("user", "Thanks")                                  # a new exchange clears the old one
    assert w.src == "Thanks" and w.dst == ""
    w.grab(); w.close()


def test_lecture_records_a_real_wav_and_hands_it_on(tmp_path, monkeypatch):
    m = _load("lecture_capture")
    rec = m.Recorder(tmp_path / "x.wav")
    rec._cb(np.zeros(1600, np.int16).tobytes(), 1600, None, None)
    assert rec.stop() == pytest.approx(0.1)
    with wave.open(str(tmp_path / "x.wav")) as w:
        assert (w.getframerate(), w.getnchannels(), w.getnframes()) == (16000, 1, 1600)
    ctx = plugin_host.PluginContext(_host(), _Rec("lecture", m, ()))
    monkeypatch.setattr(plugin_host, "DATA_DIR", tmp_path / "cfg")
    monkeypatch.setattr(m, "OUT_DIR", tmp_path / "lect")
    monkeypatch.setattr(m.Recorder, "start", lambda self: None)
    finished = []
    monkeypatch.setattr(m, "_finish", lambda ctx, rec, title, secs: finished.append((title, rec.path.exists())))
    m.start(ctx)
    assert "stay completely silent" in m.run({"action": "start", "title": "Biology"})
    assert "already" in m.run({"action": "start"}) and "Recording" in m.run({"action": "status"})
    assert "writing the notes" in m.run({"action": "stop"})
    time.sleep(.05)
    assert finished == [("Biology", True)] and "Not recording" in m.run({"action": "status"})


def test_file_finder_scores_then_lets_the_model_pick_only_real_files(tmp_path):
    m = _load("file_finder")
    a, b = tmp_path / "photosynthesis notes.txt", tmp_path / "shopping.txt"
    a.write_text("Chlorophyll absorbs light; the Calvin cycle fixes carbon."); b.write_text("milk, eggs")
    found = {"photosynthesis": [str(a)], "chlorophyll": [str(a), str(b)], "light": [str(b)]}
    p = {"keywords": list(found), "kind": "text", "since_days": None}
    c = m.candidates(p, search=lambda k, kind, since: found[k])
    assert [x["name"] for x in c] == ["photosynthesis notes.txt", "shopping.txt"]
    picked = m.rank("photosynthesis", c, ask=lambda prompt: {"picks": [{"i": 0, "why": "about photosynthesis"}, {"i": 7}]})
    assert [x["name"] for x in picked] == ["photosynthesis notes.txt"] and "Calvin" in m.snippet(str(a))
    assert m.plan("the pdf about photosynthesis", ask=lambda _: 1 / 0)["keywords"][:2] == ["pdf", "photosynthesis"]


def test_holo_widgets_parse_models_and_paint_offscreen(tmp_path):
    from PyQt6.QtCore import QRectF
    from PyQt6.QtGui import QColor, QImage, QPainter
    m = _load("holo_widgets")
    obj = tmp_path / "cube.obj"
    obj.write_text("v 0 0 0\nv 1 0 0\nv 1 1 0\nv 0 1 0\nf 1 2 3 4\n")
    (verts, edges), name = m.load_model(obj)
    assert name == "CUBE" and len(verts) == 4 and len(edges) == 4 and max(abs(c) for v in verts for c in v) <= 1.0001
    m.D.update(model=m.load_model(None), stocks=[{"sym": "AAPL", "price": 201.5, "chg": 1.2, "spark": [1, 2, 3, 2]}],
               music={"app": "Music", "name": "Song", "artist": "Band", "pos": 30, "dur": 200, "at": time.monotonic()})
    img = QImage(300, 160, QImage.Format.Format_ARGB32_Premultiplied); img.fill(0)
    p = QPainter(img)
    for fn in (m.paint_model, m.paint_stocks, m.paint_music, m.paint_radar):
        fn(p, QRectF(10, 10, 280, 140), QColor("#00d4ff"), 1.0)
    p.end()


def test_boot_cinematic_score_and_frames():
    m = _load("boot_cinematic")
    up, down = m.boot_sound(), m.down_sound()
    assert len(up) == int(m.SR * m.BOOT_S) and len(down) == int(m.SR * m.DOWN_S) and np.abs(up).max() <= 1
    for mode, ts in (("boot", (0.2, 1.2, 2.8, 3.4)), ("down", (0.3, 1.2))):
        w = m.Cinematic(mode, ["› CORE ...... ONLINE"])
        for t in ts:
            w.at(t); w.grab()
        w.close()
