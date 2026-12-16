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
        pg.wait_for_function("window.__core && __core.renderer.info.render.frame > 5")
        yield pg
        b.close()


STATES = ("idle", "listening", "thinking", "speaking", "error", "sleeping")


def test_helix_core_has_ten_layers_where_the_spec_puts_them(page):
    spec = {"base": (-.22, -1.75), "turbine": (-.14, -1.38), "stator": (-.09, -1.08), "gears": (-.04, -.72), "balance": (.01, -.36),
            "core": (.02, .08), "coil": (.07, .55), "iris": (.215, 1.02), "bezel": (.255, 1.42), "hud": (.33, 1.85)}
    depth = "Object.fromEntries(Object.entries(__core.core.layers).map(([k, o]) => [k, o.position.z]))"
    page.evaluate("orb.setPower({}); orb.explode(false); __core.live.jump(false)")
    page.wait_for_timeout(120)
    whole = page.evaluate(depth)
    assert whole == pytest.approx({k: z for k, (z, _) in spec.items()}, abs=1e-3)
    page.evaluate("orb.explode()")
    page.wait_for_timeout(350)                       # the inner layers leave first, the outer ones follow
    part = page.evaluate(depth)
    gone = {k: (part[k] - z) / away for k, (z, away) in spec.items()}
    assert gone["balance"] > gone["stator"] > gone["base"] and page.evaluate("orb.isApart()")
    page.wait_for_function("__core.live.open.x > .995", timeout=4000)
    page.wait_for_timeout(100)
    assert page.evaluate(depth) == pytest.approx({k: z + away for k, (z, away) in spec.items()}, abs=1e-2)
    page.evaluate("orb.explode(false)")
    page.wait_for_function("__core.live.open.x < .002", timeout=3000)


def test_each_state_settles_where_the_spec_says(page):
    want = {"idle": (.90, 1.0, 1.0), "attending": (1, 1.1, 1.4), "thinking": (.70, 1.0, 3.2), "speaking": (1, 1.15, 1.8), "error": (.35, .8, .4)}
    for state, (iris, gain, speed) in want.items():
        page.evaluate(f"orb.setState('{state}')")
        page.wait_for_timeout(1500)
        got = page.evaluate("[__core.live.iris.x, __core.live.gain, __core.live.speed]")
        assert got == pytest.approx([iris, gain, speed], abs=.04), state
    arcs = "__core.core.parts.lightning.visible"
    assert page.evaluate(arcs)                       # two weak arcs on error
    page.evaluate("orb.setState('idle')")
    page.wait_for_timeout(100)
    assert not page.evaluate(arcs) and page.errors == []


def test_listening_rests_until_somebody_talks(page):
    """JARVIS is "listening" all day; the reactor only wakes up for a voice, and it wakes quickly."""
    page.evaluate("orb.setLevel(0); orb.setState('listening'); __core.live.attentive = 0")
    page.wait_for_timeout(200)
    assert page.evaluate("__core.live.shown") == "idle"
    page.evaluate("orb.setLevel(.4)")
    page.wait_for_function("__core.live.shown === 'listening'", timeout=1000)
    page.evaluate("orb.setLevel(0)")


def test_the_gears_really_mesh():
    """No tooth of a planet may stand where a tooth of the sun or the ring already is, at any angle of the carrier."""
    import math
    sun, planet, ring = 24, 12, 48
    turn = lambda zs, zp, at, a: at + math.pi + (zs * (at - a) - math.pi) / zp                # noqa: E731  (gears.js: planetAngle)
    fixed = -(planet * (0 - turn(sun, planet, 0, 0)) + math.pi) / ring                         # ringAngle at rest
    tooth = lambda z, towards, own: math.cos(z * (towards - own))                               # noqa: E731  1 on a tooth, -1 in a gap
    for step in range(60):
        c = step * .037
        for i in range(6):
            at = i / 6 * math.tau + c
            own = turn(sun, planet, at, 3 * c)
            assert tooth(sun, at, 3 * c) == pytest.approx(-tooth(planet, at + math.pi, own), abs=1e-6)
            assert tooth(ring, at, fixed) == pytest.approx(-tooth(planet, at, own), abs=1e-6)


def test_the_core_opens_by_voice_and_its_light_follows_the_start_up_screen():
    from types import SimpleNamespace

    from core import look
    from core.commands.direct import match
    from plugins import reactor_fx
    assert match("show me the core").skill == "core_open" and match("put the core back together").skill == "core_close"
    done = []
    view = SimpleNamespace(explode=lambda on: done.append(on), assemble=lambda t: done.append(t))
    reactor_fx.start(SimpleNamespace(win=SimpleNamespace(orb=view, hud=view), gui=lambda f: f()))
    reactor_fx.run({"action": "open"}); reactor_fx.run({"action": "close"}); reactor_fx.run({"text": "hello"})
    assert done == [True, True, False, False, "hello", "hello"]
    assert look.glow(look.accent({})) == look.HELIX_CYAN and look.glow("#ff00aa") == "#ff00aa" and look.glow("#6cb2eb", "clean") == "#6cb2eb"


def test_reactor_is_light_and_never_turns_black(page):
    import io

    import numpy as np
    from PIL import Image
    page.evaluate("orb.setPower({}); orb.explode(false)")
    for state in STATES:
        page.evaluate(f"orb.setState('{state}')")
        page.wait_for_timeout(700)
        assert page.evaluate("__core.calls()") < 60, state
        for _ in range(4):                           # one undefined pixel used to black out whole frames now and then
            a = np.array(Image.open(io.BytesIO(page.screenshot())).convert("RGB")).astype(int)
            h, w, _c = a.shape
            middle = a[h * 4 // 9:h * 5 // 9, w * 4 // 9:w * 5 // 9].max(axis=2)
            assert middle.mean() > 90, state         # the light in the middle is always there
            assert a[:4, :4].min() > 250, state      # and the corners stay see-through (the page behind is white)
            page.wait_for_timeout(60)


def test_reactor_answers_every_call_python_makes_and_honours_reduce_motion(page):
    page.evaluate("orb.setParts({}); orb.setStyle('clean'); hub.setTelemetry([]); hub.setName('J'); orb.setTimer({start: 0, end: 1}); orb.timerDone()")
    page.evaluate("orb.setPower({calm: true}); orb.setState('idle'); orb.assemble('HI')")
    page.wait_for_timeout(300)
    assert page.evaluate("__core.live.open.x") == 0 and page.errors == []
    page.evaluate("orb.explode()")                   # asked for by name it still opens, as a cut: nothing is ever half-way
    seen = [page.evaluate("__core.live.open.x") for _ in range(30) if page.wait_for_timeout(20) is None]
    assert set(seen) <= {0, 1} and seen[-1] == 1
    page.evaluate("orb.setPower({}); orb.explode(false)")
