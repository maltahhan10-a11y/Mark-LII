"""Holo lab / feeds widgets, vision search, the reactor show and
the sized Holo Desk panels -- no network, camera or printer."""
import importlib.util
import sys
import time
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import numpy as np
from PyQt6.QtCore import QRectF
from PyQt6.QtGui import QColor, QImage, QPainter
from PyQt6.QtWidgets import QApplication

_APP = QApplication.instance() or QApplication(["tests"])


def _load(name):
    s = importlib.util.spec_from_file_location(f"plugins.{name}", ROOT / "plugins" / f"{name}.py")
    m = importlib.util.module_from_spec(s)
    sys.modules[s.name] = m
    s.loader.exec_module(m)
    return m


def _paint(fn, w=320, h=240):
    img = QImage(w, h, QImage.Format.Format_ARGB32_Premultiplied); img.fill(0)
    p = QPainter(img)
    fn(p, QRectF(10, 10, w - 20, h - 20), QColor("#00d4ff"), 12.0)
    p.end()
    return img


def test_earth_has_real_continents_and_every_lab_display_paints(tmp_path):
    lab = _load("holo_lab")
    lab.D["ctx"] = SimpleNamespace(data_dir=tmp_path)
    land = lab.land_points(step=4)
    assert 600 < len(land) < 2000 and np.allclose(np.linalg.norm(land, axis=1), 1, atol=1e-4)
    riyadh, pacific = lab._sph(24.7, 46.7), lab._sph(0, -150)
    near = lambda v: (land @ v).max()
    assert near(riyadh) > .995 and near(pacific) < .99                     # land where land is, sea where it isn't
    lab.D.update(land=land, me=(24.7, 46.7), quakes=[(35, 139, 5)], sys={"cpu": 40, "mem": 70, "bat": 80, "disk": 50})
    for i in range(30):
        lab.D["net"].append((100 + i, 20))
    for fn in (lab.paint_earth, lab.paint_core, lab.paint_scope, lab.paint_clocks, lab.paint_orrery):
        _paint(fn)
    assert len(lab.planet_angles()) == 8


def test_feeds_join_one_utterance_and_paint(monkeypatch):
    fd = _load("holo_feeds")
    fd.D["log"].clear()
    fd.on_event(None, "transcript", "user", "pull up")
    fd.on_event(None, "transcript", "user", "the holo desk")
    fd.on_event(None, "transcript", "jarvis", "Done.")
    assert [(w, t) for w, t, _ in fd.D["log"]] == [("user", "pull up the holo desk"), ("jarvis", "Done.")]
    rss = b"<rss><channel><item><title>Big news</title><description>&lt;b&gt;Detail&lt;/b&gt;</description></item></channel></rss>"
    monkeypatch.setattr(fd, "_get", lambda url: rss)
    fd.D["news"] = fd.fetch_news()
    assert fd.D["news"] == [{"title": "Big news", "desc": "Detail"}]
    fd.D["wx"] = {"t": [20 + i % 5 for i in range(24)], "rain": [0] * 24, "hours": [f"{i:02d}:00" for i in range(24)], "where": "X"}
    for fn in (fd.paint_news, fd.paint_forecast, fd.paint_log, fd.paint_spectrum):
        _paint(fn)


def test_vision_search_reads_the_grounded_answer(monkeypatch):
    vs = _load("vision_search")
    from core import models
    monkeypatch.setattr(models, "call", lambda task, contents, config_overrides=None: SimpleNamespace(
        text="OBJECT: Monstera deliciosa\nCONFIDENCE: high\nANSWER: A Swiss cheese plant. Water weekly.", candidates=[]))
    res = vs.ask(b"\xff\xd8jpeg", "image/jpeg", "what plant is this")
    assert res["object"] == "Monstera deliciosa" and res["confidence"] == "high" and res["answer"].startswith("A Swiss cheese")
    _paint(vs.paint_lens)


def test_holo_desk_panels_take_their_display_size():
    import hub_holodesk as hd
    v = hd.HoloDeskView()
    v.resize(1200, 800)
    v.add_display("earth", "EARTH", lambda *a: None, (300, 300))
    v.spawn("earth", .5, .5)
    r = v.panels[-1].rect(1200, 800)
    assert (r.width(), r.height()) == (300, 300)
    for k in range(14):                                                 # enough displays for the two-ring wheel
        v.add_display(f"k{k}", f"K {k}", lambda *a: None)
    v.open_wheel(.5, .5); v.wheel["born"] -= 1
    assert len(v._wheel_items()) == len(v.displays) > 10
    v.grab()


def test_reactor_show_reaches_orb_and_hub(monkeypatch):
    rf = _load("reactor_fx")
    shown = []
    win = SimpleNamespace(orb=SimpleNamespace(assemble=lambda t: shown.append(("orb", t))),
                          hud=SimpleNamespace(assemble=lambda t: shown.append(("hub", t))))
    rf._CTX = SimpleNamespace(win=win, gui=lambda fn: fn())
    assert "HELLO" in rf.run({"text": "hello"})
    assert shown == [("orb", "hello"), ("hub", "hello")]
    rf.on_event(rf._CTX, "reactor", "MISSION COMPLETE")
    assert shown[-1] == ("hub", "MISSION COMPLETE")


def test_agent_plan_carries_theme_queries_and_criteria():
    at = _load("agent_team")
    plan = at.plan("x", ask=lambda p: {"title": "T", "theme": "aurora", "agents": [
        {"id": "a1", "role": "researcher", "produces": "notes", "task": "r", "queries": ["a", "b", "c", "d"], "done_when": "3 sources"}]})
    a = plan["agents"][0]
    assert plan["theme"] == "aurora" and a["queries"] == ["a", "b", "c"] and a["done_when"] == "3 sources"
    assert at.plan("x", ask=lambda p: {"agents": [{"task": "t"}]})["theme"] == "nebula"


def _hand(x, y, pinch=True):
    """A hand as 21 normalised landmarks: wrist, palm centre (size 0.1), thumb and index tips together when pinching."""
    h = [(x, y + .1, 0)] * 21
    h[9] = (x, y, 0)
    h[4] = (x - (.005 if pinch else .08), y, 0)
    h[8] = (x + (.005 if pinch else .08), y, 0)
    return h


def test_holo_desk_throw_flies_off_and_a_plain_drag_stays(monkeypatch):
    import hub_holodesk as hd
    clock = [100.0]
    monkeypatch.setattr(hd.time, "monotonic", lambda: clock[0])
    v = hd.HoloDeskView()
    v.resize(1200, 800)
    v.add_display("clock", "CLOCK", lambda *a: None)

    def drive(path):
        """Pinch on the panel, follow `path` (normalised x per frame at 24 fps), open the hand at the end."""
        v.panels.clear(); v.spawn("clock", path[0], .5)
        v._hand_state = []                                               # a fresh hand: no smoothing from the last run
        for k, nx in enumerate(path):
            clock[0] += 1 / 24
            v._hands = [_hand(nx, .5)]
            v._interpret()
        clock[0] += 1 / 24
        v._hands = [_hand(path[-1], .5, pinch=False)]
        v._interpret()
        return v.panels[0] if v.panels else None

    slow = drive([.50 + .004 * k for k in range(14)])                  # a plain drag: 0.1 desk widths per second
    assert slow.closing < 0 and slow.fling is None and slow.grab is None
    fast = drive([.30 + .08 * k for k in range(6)])                    # 0.08 per frame at 24 fps is ~1.9 desk widths per second: a throw
    assert fast.closing == 0.0 and fast.fling and fast.fling[0] > hd.FLICK_W_PER_S and abs(fast.fling[1]) < .2
    x0 = fast.x
    for _ in range(6):
        v._step()
    assert fast.x > x0 + .02 and fast.closing > 0                          # it travels while it collapses
    for _ in range(12):
        v._step()
    assert fast not in v.panels                                           # and is gone
    assert hd.release_velocity([], 0, 1200) is None and hd.release_velocity([(0, 0, 0), (.01, 5, 0), (.02, 9, 0)], .02, 1200) is None
