"""The Helix Core, version 5: twelve layers, each on its own spring, seen at an angle so it reads as deep.

The real page in headless Chromium on the Mac's own graphics chip; skipped where Playwright is not installed.
Most tests stop the page's own clock and step it by hand, so they measure the machine and not the machine they run on.
"""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
STATES = ("idle", "listening", "thinking", "speaking", "error", "sleeping")
# The spec of 18 December 2026: depth when whole, and how far each layer travels. The cradle goes with the rest
# (the spec has it both standing still and 2.3 back; standing still, the base plate would go through it).
SPEC = {"cradle": (-.74, -2.30), "base": (-.48, -1.75), "turbine": (-.38, -1.38), "stator": (-.31, -1.08), "gears": (-.235, -.72), "balance": (-.16, -.36),
        "core": (-.12, .08), "lens": (0, .32), "cells": (.05, .60), "iris": (.13, 1.02), "bezel": (.07, 1.42), "hud": (.56, 1.85)}
DEPTH = "Object.fromEntries(Object.entries(__core.core.layers).map(([k, o]) => [k, o.position.z]))"


@pytest.fixture(scope="module")
def browser():
    pw = pytest.importorskip("playwright.sync_api")
    with pw.sync_playwright() as p:
        try:
            b = p.chromium.launch(args=["--use-angle=metal", "--enable-gpu", "--ignore-gpu-blocklist"] if sys.platform == "darwin" else [])
        except Exception as exc:
            pytest.skip(str(exc))
        yield b
        b.close()


def _open(browser, size, query):
    pg = browser.new_page(viewport={"width": size[0], "height": size[1]}, device_scale_factor=2)
    pg.errors = []
    pg.on("pageerror", lambda e: pg.errors.append(str(e)))
    pg.on("console", lambda m: m.type == "error" and pg.errors.append(m.text))
    pg.goto((ROOT / "orb3d" / "exploded.html").as_uri() + query)
    pg.wait_for_function("window.__core && __core.renderer.info.render.frame > 5")
    return pg


@pytest.fixture(scope="module")
def page(browser):
    pg = _open(browser, (330, 330), "?still")        # still: no power-up on loading
    yield pg
    pg.close()


@pytest.fixture(scope="module")
def hub(browser):
    pg = _open(browser, (1000, 760), "?hub&still")
    yield pg
    pg.close()


def whole(pg):
    pg.evaluate("orb.setPower({}); orb.explode(false); __core.live.jump(false); orb.setLevel(0); orb.setState('idle')")


def step(pg, seconds, every=1 / 60, power=""):
    """Run the machine by hand."""
    pg.evaluate(f"orb.setPower({{{power} paused: true}})")
    pg.evaluate("([n, dt]) => { for (let i = 0; i < n; i++) __core.draw(dt); }", [max(1, round(seconds / every)), every])


# ── the stack ───────────────────────────────────────────────────────────────
def test_twelve_layers_stand_where_the_spec_puts_them(page):
    whole(page); step(page, .1)
    assert page.evaluate(DEPTH) == pytest.approx({k: z for k, (z, _) in SPEC.items()}, abs=1e-3)
    page.evaluate("orb.explode()"); step(page, 2.6)
    assert page.evaluate("orb.isApart()") and page.evaluate(DEPTH) == pytest.approx({k: z + away for k, (z, away) in SPEC.items()}, abs=1.5e-2)
    page.evaluate("orb.explode(false)"); step(page, 2.6)
    assert page.evaluate(DEPTH) == pytest.approx({k: z for k, (z, _) in SPEC.items()}, abs=1.5e-2) and not page.evaluate("orb.isApart()")


def test_nothing_passes_through_anything_on_the_way(page):
    """Every neighbour keeps its side of every other, opening, closing, and turned back half-way."""
    order = [k for k in SPEC if k != "iris"]                                # the iris is a small ring inside the bezel's hole, so those two may pass
    for say, seconds in (("orb.explode()", 1.6), ("orb.explode(false)", .5), ("orb.explode()", .4), ("orb.explode(false)", 2)):
        page.evaluate(say)
        for _ in range(int(seconds * 30)):
            step(page, 1 / 30)
            z = page.evaluate(DEPTH)
            for a, b in zip(order, order[1:]):
                assert z[b] - z[a] > .005, (say, a, b, z[a], z[b])


def test_the_explode_takes_about_as_long_as_the_spec_says_and_peels(page):
    whole(page); step(page, .1); page.evaluate("orb.explode()")
    step(page, .3); z = page.evaluate(DEPTH)
    gone = {k: (z[k] - a) / away for k, (a, away) in SPEC.items()}
    assert gone["hud"] > gone["bezel"] > gone["iris"] > gone["cells"] > gone["lens"] and gone["cradle"] > gone["base"] > gone["turbine"] > gone["stator"] > gone["gears"]
    step(page, 1.1); assert .9 < page.evaluate("__core.live.open.x") < 1.02  # 1.4 s
    whole(page)


def test_he_is_never_seen_flat(page):
    """The complaint that started this: from the front he looked like a disk. He always stands at an angle."""
    whole(page)
    for state in ("idle", "attending", "thinking", "speaking", "error"):
        page.evaluate(f"orb.setState('{state}')"); step(page, 2)
        for _ in range(40):
            step(page, .5, 1 / 20)
            x, y = page.evaluate("[__core.core.float.rotation.x, __core.core.float.rotation.y]")
            assert (x * x + y * y) ** .5 > .07, state
            assert abs(x) < .5 and abs(y) < .62, state                       # and never turned so far that you lose the front
    whole(page)


# ── light and state ─────────────────────────────────────────────────────────
def test_each_state_settles_where_the_spec_says(page):
    whole(page)
    want = {"idle": (.90, 1.0, 1.0, 1), "attending": (1, 1.1, 1.4, .6), "thinking": (.70, 1.0, 3.2, 1.3), "speaking": (1, 1.15, 1.8, 1), "error": (.35, .8, .4, .3)}
    for state, (iris, gain, speed, sway) in want.items():
        page.evaluate(f"orb.setState('{state}')"); step(page, 1.6)
        assert page.evaluate("[__core.live.iris.x, __core.live.gain, __core.live.speed, __core.live.sway]") == pytest.approx([iris, gain, speed, sway], abs=.04), state
    assert page.evaluate("__core.core.parts.lightning.visible")              # two weak arcs on error
    page.evaluate("orb.setState('idle')"); step(page, .1)
    assert not page.evaluate("__core.core.parts.lightning.visible") and page.errors == []


def test_the_voice_lights_its_own_cells_and_stops_at_once(page):
    whole(page); page.evaluate("orb.setState('speaking')"); step(page, 1)
    page.evaluate("const b = Array(18).fill(0); b[4] = 1; orb.setLevel(.6); orb.setBands(b)"); step(page, .15)
    cells = page.evaluate("Array.from(__core.live.cells)")
    assert cells[4] > max(c for i, c in enumerate(cells) if i != 4) + .5     # one band, one cell
    step(page, .5); page.evaluate("orb.setLevel(0); orb.setState('listening')"); step(page, .12)
    assert page.evaluate("__core.live.talk") < .06                           # he was talked over: 120 ms
    whole(page)


def test_the_power_up(page):
    whole(page); page.evaluate("orb.boot()")
    u = "__core.core.lit.u"
    step(page, .15); assert .4 < page.evaluate("__core.core.mat.uniforms.uDraw.value") < .6         # the cradle's ring draws itself
    step(page, .60); assert page.evaluate(f"{u}.uPlasma.value") == 0 and page.evaluate("__core.live.cells[0]") <= .02
    step(page, .75); lit = [c > .3 for c in page.evaluate("Array.from(__core.live.cells)")]; assert lit[0] and not lit[17] and page.evaluate("__core.live.iris.to") == 0
    step(page, 1.1); assert all(c > .3 for c in page.evaluate("Array.from(__core.live.cells)")) and page.evaluate("__core.live.iris.to") == .9
    assert page.evaluate(f"[{u}.uHud.value, {u}.uPlasma.value, __core.live.rise.to]") == pytest.approx([.7, 1, 0], abs=.02)
    whole(page)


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


# ── the pointer ─────────────────────────────────────────────────────────────
def test_pulling_wheeling_and_looking_into_the_open_core(hub):
    whole(hub); hub.evaluate("orb.orbit(500, 0); orb.amount(.2)"); step(hub, .2)
    assert hub.evaluate("[__core.view.drag[0], __core.live.apart]") == [0, 0]                       # whole: nothing to pull
    hub.evaluate("orb.explode()"); step(hub, 2.4)
    assert hub.evaluate("document.getElementById('parts').classList.contains('on')") and hub.evaluate("document.querySelectorAll('.part').length") == 12
    hub.evaluate("for (let i = 0; i < 50; i++) orb.orbit(-90, 40)")
    assert hub.evaluate("__core.view.drag.map(Math.abs)") == pytest.approx([1.0472, 1.0472], abs=1e-3)                  # sixty degrees, no further
    hub.evaluate("orb.amount(-.4)"); step(hub, 2); assert hub.evaluate("__core.live.open.x") == pytest.approx(.6, abs=.02)
    hub.evaluate("orb.amount(.9)"); step(hub, 2); assert hub.evaluate("__core.live.open.x") == pytest.approx(1, abs=.02)
    hub.evaluate("__core.view.drag = [0, 0]"); step(hub, .6)
    x, y = hub.evaluate("(() => { const v = __core.view, g = __core.core.layers.gears, p = v.p.set(0, .55, g.position.z).applyMatrix4(g.parent.matrixWorld).clone(), [a, b] = v.spot(p); return [a, 1 - b]; })()")
    name = hub.evaluate(f"orb.pull({x}, {y})"); step(hub, 1)
    assert name in ("gears", "balance", "stator") and hub.evaluate(f"__core.live.pulled.{name}.x") == pytest.approx(1, abs=.02)
    hub.evaluate(f"orb.pull({x}, {y})"); step(hub, 1); assert hub.evaluate(f"__core.live.pulled.{name}.x") == pytest.approx(0, abs=.02)
    whole(hub); assert hub.errors == []


# ── what it costs ───────────────────────────────────────────────────────────
def test_three_levels_of_detail_and_none_of_them_is_heavy(hub):
    whole(hub); step(hub, .2)
    read = "[__core.tier(), __core.renderer.shadowMap.enabled, __core.core.mat.uniforms.uRich.value, __core.calls(), __core.renderer.info.render.triangles]"
    worst = [max(x) for x in zip(*[(step(hub, 1 / 60), hub.evaluate(read))[1] for _ in range(3)])]
    assert worst[:3] == [2, True, 1] and worst[3] < 110 and worst[4] < 400_000                          # the spec's limits: 250 draws, 400k triangles
    step(hub, .1, power="eco: true,"); t, shadow, rich, calls, tris = hub.evaluate(read)
    assert (t, shadow, rich) == (1, False, 1) and calls < 70 and tris < 240_000
    step(hub, .1, power="low: true,"); assert hub.evaluate(read)[:3] == [0, False, 0]
    whole(hub); step(hub, .1); assert hub.evaluate(read)[:3] == [2, True, 1] and hub.errors == []


def test_copper_or_blued_titanium_and_old_colours_stay_out_of_it(page, tmp_path, monkeypatch):
    """His own settings hold a yellow "copper" and a black "brass" picked for the old looks: they made the first build yellow."""
    import json

    from memory import config_manager as cm
    f = tmp_path / "api_keys.json"
    f.write_text(json.dumps({"reactor_colors": {"copper": "#d5c240", "brass": "#000000"}, "reactor_parts_chosen": True}))
    monkeypatch.setattr(cm, "CONFIG_FILE", f); monkeypatch.setattr(cm, "ensure_config_dir", lambda: None); monkeypatch.setattr(cm, "_reactor_cache", (None, {}))
    wire = "__core.core.mat.uniforms.uWire.value.toArray()"
    page.evaluate(f"orb.setParts({json.dumps(cm.get_reactor_colors())})"); r, g, b = page.evaluate(wire); assert r > 2 * g > 2 * b > 0         # copper all the same
    cm.save_reactor_colors({**cm.get_reactor_colors(), "winding": "titanium"})
    assert cm.get_reactor_colors()["winding"] == "titanium" and cm.get_reactor_colors()["copper"] == "#d5c240"
    page.evaluate(f"orb.setParts({json.dumps(cm.get_reactor_colors())})"); assert page.evaluate(wire)[0] == -1                              # the spec's own two colours
    page.evaluate("orb.setParts({})")


def test_reactor_is_light_and_never_turns_black(page):
    import io

    import numpy as np
    from PIL import Image
    whole(page)
    for state in STATES:
        page.evaluate(f"orb.setState('{state}')")
        page.wait_for_timeout(700)
        assert page.evaluate("__core.calls()") < 60 and page.evaluate("__core.renderer.info.render.triangles") < 260_000, state
        for _ in range(4):                           # one undefined pixel used to black out whole frames now and then
            a = np.array(Image.open(io.BytesIO(page.screenshot())).convert("RGB")).astype(int)
            h, w, _c = a.shape
            middle = a[h * 4 // 9:h * 5 // 9, w * 4 // 9:w * 5 // 9].max(axis=2)
            assert middle.mean() > 90, state         # the light in the middle is always there
            assert a[:4, :4].min() > 250, state      # and the corners stay see-through (the page behind is white)
            page.wait_for_timeout(60)


def test_reactor_answers_every_call_python_makes_and_honours_reduce_motion(page):
    page.evaluate("orb.setParts({}); orb.setStyle('clean'); hub.setTelemetry([]); hub.setName('J'); orb.setTimer({start: 0, end: 1}); orb.timerDone()")
    whole(page)
    page.evaluate("orb.setPower({calm: true}); orb.setState('idle'); orb.assemble('HI')")
    page.wait_for_timeout(300)
    assert page.evaluate("__core.live.open.x") == pytest.approx(0, abs=1e-6) and page.errors == []
    page.evaluate("orb.explode()")                   # asked for by name it still opens, as a cut: nothing is ever half-way
    seen = [page.evaluate("__core.live.open.x") for _ in range(30) if page.wait_for_timeout(20) is None]
    assert set(seen) <= {0, 1} and seen[-1] == 1
    page.evaluate("orb.setPower({}); orb.explode(false)")


# ── his voice as eighteen levels ────────────────────────────────────────────
def test_voice_bands_put_deep_sounds_first():
    import numpy as np

    from core.voice_bands import COUNT, Bands
    t = np.arange(2048) / 24_000
    tone = lambda hz, loud=.5: (np.sin(2 * np.pi * hz * t) * loud * 32767).astype(np.int16).tobytes()       # noqa: E731
    b = Bands(24_000)
    peaks = [int(np.argmax(b.read(tone(hz)))) for hz in (100, 300, 1000, 3000, 7000)]
    assert peaks == sorted(set(peaks)) and peaks[0] <= 2 and peaks[-1] >= COUNT - 2
    assert len(b.read(tone(440))) == COUNT and max(b.read(tone(440))) > .9
    quiet = Bands(24_000); assert max(quiet.read(tone(440, .05))) == 1.0                                    # quiet voices fill the ring too
    assert Bands(24_000).read(b"\0" * 4096) is None and Bands(24_000).read(None) is None
