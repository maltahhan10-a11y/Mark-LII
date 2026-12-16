"""Cameras, services, memory watch, the reactor page and the replay tool."""
import plistlib
import sys
from pathlib import Path

import pytest

from actions import cameras
from core import memory_watch, services
from memory import journal

ROOT = Path(__file__).resolve().parent.parent


def test_cameras_near_a_place_come_from_official_sources_only(monkeypatch):
    asked = []
    monkeypatch.setattr(cameras, "listing", lambda s: asked.append(s) or [cameras._cam(s, 1, "ONE", 51.5, -.1, "https://x/1.jpg"), cameras._cam(s, 2, "Far", 10, 10, "https://x/2.jpg")])
    monkeypatch.setattr(cameras, "_windy", lambda a, b: [])
    got = cameras.near(51.51, -.12)
    assert asked == ["tfl"] and [c["name"] for c in got] == ["One"] and got[0]["credit"]
    assert cameras.near(24.7, 46.7) == []


def test_at_most_four_live(monkeypatch):
    monkeypatch.setattr(cameras.Live, "_run", lambda self: None)
    for i in range(6):
        assert cameras.Live.start({"id": str(i), "video": "v"}, lambda *a: None)
    assert list(cameras.Live._open) == ["2", "3", "4", "5"]
    assert not cameras.Live.start({"id": "x", "video": ""}, None)
    cameras.Live.stop()
    assert cameras.Live._open == {}


def test_services_restart_after_a_pause_and_hands_is_not_one(tmp_path, monkeypatch):
    p = services.plist("ears")
    assert p["ThrottleInterval"] == 10 and p["KeepAlive"] == {"SuccessfulExit": False}
    assert plistlib.loads(plistlib.dumps(p))["Label"] == "com.jarvis.ears" and "hands" not in services.PARTS


def test_memory_watch_frees_once_and_rests(monkeypatch):
    t, freed, level = [1000.0], [], [1]
    w = memory_watch.Watch(log=lambda m: None, read=lambda: level[0], clock=lambda: t[0])
    w.extra.append(("x", lambda: freed.append(1) or True))
    assert w.step() == []
    level[0] = 2
    assert "x" in w.step() and w.step() == []
    t[0] += 61
    w.step()
    assert len(freed) == 2


def test_idle_face_models_go(monkeypatch):
    from actions import face_id
    monkeypatch.setattr(face_id, "_engine", {"a": 1})
    monkeypatch.setattr(face_id, "_used_at", 0.0, raising=False)
    memory_watch.Watch(read=lambda: 1, clock=lambda: 121.0).step()
    assert face_id._engine is None


def test_facts_must_be_the_users_own_words():
    said = "User: my locker is 214 and I prefer tea over coffee"
    assert journal.grounded("prefers tea over coffee", said)
    assert not journal.grounded("works at a bank in London", said)


def test_replay_says_what_got_worse():
    from tools import test_commands as tc
    row = lambda **k: {"said": "a", "heard": "a", "errors": 0, "right": True, "skill": "x", "done_ms": 300, **k}
    assert tc.compare({"rows": [row()]}, {"rows": [row(done_ms=320)]}) == []
    assert len(tc.compare({"rows": [row()]}, {"rows": [row(right=False, errors=.5, done_ms=900)]})) == 3
    assert tc.kind_of_miss("Jarvis, open Notes", "open notes") == "first word"


@pytest.fixture(scope="module")
def page():
    pw = pytest.importorskip("playwright.sync_api")
    with pw.sync_playwright() as p:
        try:
            b = p.chromium.launch(args=["--use-angle=metal", "--enable-gpu", "--ignore-gpu-blocklist"] if sys.platform == "darwin" else [])
        except Exception as exc:
            pytest.skip(str(exc))
        pg = b.new_page(viewport={"width": 330, "height": 330}, device_scale_factor=2)
        pg.errors = []
        pg.on("pageerror", lambda e: pg.errors.append(str(e)))
        pg.goto((ROOT / "orb3d" / "exploded.html").as_uri())
        pg.wait_for_function("window.__core && __core.gl.info.render.frame > 5")
        yield pg
        b.close()


def test_reactor_snaps_together_in_under_a_second(page):
    page.evaluate("orb.setState('idle')")
    page.evaluate("__core.tl.progress(1)")
    page.evaluate("orb.setState('speaking')")
    page.wait_for_function("__core.tl.progress() === 0", timeout=1500)
    assert page.evaluate("Math.max(...Object.values(__core.live.layers).filter(Number.isFinite))") < .02


def test_reactor_is_light_and_never_turns_black(page):
    import io

    import numpy as np
    from PIL import Image
    page.evaluate("orb.setState('listening')")
    start = page.evaluate("(__core.gl.info.reset(), __core.gl.info.render.frame)")
    page.wait_for_timeout(500)
    calls, frame = page.evaluate("[__core.gl.info.render.calls, __core.gl.info.render.frame]")
    assert calls / max(1, frame - start) < 100
    for _ in range(12):                              # one undefined pixel used to black out whole frames now and then
        a = np.array(Image.open(io.BytesIO(page.screenshot())).convert("RGB")).astype(int)
        assert (a.max(axis=2) < 12).mean() < .15
        page.wait_for_timeout(90)


def test_reactor_answers_every_call_python_makes_and_honours_reduce_motion(page):
    page.evaluate("orb.setParts({}); orb.setStyle('clean'); hub.setTelemetry([]); hub.setName('J'); orb.setTimer({start: 0, end: 1}); orb.timerDone()")
    page.evaluate("orb.setPower({calm: true}); orb.setState('idle')")
    page.wait_for_timeout(300)
    assert page.evaluate("__core.tl.progress()") == 0 and page.errors == []
    page.evaluate("orb.setPower({})")
