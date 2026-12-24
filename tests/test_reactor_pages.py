"""The orb and hub pages: the clean reactor, the sleeping diagram, Reduce Motion.

Runs the real pages in headless Chromium (Playwright) with software GL; skipped
where Playwright or its browser is not installed.
"""
import sys
import time
from pathlib import Path

import pytest

pw = pytest.importorskip("playwright.sync_api")
ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(scope="module")
def browser():
    with pw.sync_playwright() as p:
        try:
            gl = ["--use-angle=metal", "--enable-gpu"] if sys.platform == "darwin" else ["--use-angle=swiftshader", "--enable-unsafe-swiftshader"]
            b = p.chromium.launch(args=[*gl, "--ignore-gpu-blocklist", "--allow-file-access-from-files"])
        except Exception as exc:
            pytest.skip(f"no headless Chromium: {exc}")
        yield b
        b.close()


def _page(browser, name, size):
    ctx = browser.new_context(viewport={"width": size[0], "height": size[1]})
    g = ctx.new_page()
    errors = []
    g.on("pageerror", lambda e: errors.append(str(e)))
    g.goto(f"file://{ROOT}/orb3d/{name}.html")
    g.wait_for_function("() => typeof R !== 'undefined' && R.anchors", timeout=30000)
    return g, errors


def test_hub_sleeps_into_a_labelled_diagram_and_wakes_fast(browser):
    g, errors = _page(browser, "hub", (1000, 700))
    g.evaluate("() => { window.__t = 0; }")
    # sleeping for under four seconds (a reconnect) must not move the reactor at all
    g.evaluate("() => hub.setState('sleeping')")
    time.sleep(1.0)
    g.evaluate("() => hub.setState('idle')")
    assert g.evaluate("() => R.sleepK()") == 0 and g.evaluate("() => !R.sleeping()")
    g.evaluate("() => { hub.setState('sleeping'); }")
    g.wait_for_function("() => R.sleepSettled()", timeout=20000)
    assert g.evaluate("() => R.sleepK()") > .98
    g.wait_for_function("() => document.getElementById('lead').classList.contains('on')", timeout=5000)
    labels = g.evaluate("() => [...document.querySelectorAll('.lbl')].map(l => l.textContent)")
    assert labels == ["CORE", "COIL ARRAY", "HOUSING", "BACK PLATE", "FASTENERS"]
    assert g.evaluate("() => document.getElementById('lead').querySelectorAll('path').length") == 5
    g.evaluate("() => hub.setState('listening')")
    assert not g.evaluate("() => document.getElementById('lead').classList.contains('on')")   # labels go first
    g.wait_for_function("() => R.sleepK() === 0", timeout=3000)                                # back together within ~0.6 s
    assert not errors, errors


def test_reduce_motion_dims_without_moving(browser):
    g, errors = _page(browser, "hub", (900, 600))
    g.evaluate("() => hub.setPower({eco: false, paused: false, calm: true})")
    g.evaluate("() => hub.setState('sleeping')")
    g.wait_for_function("() => R.sleeping()", timeout=8000)
    time.sleep(2.0)
    assert g.evaluate("() => R.sleepK()") == 0                                                 # nothing flies apart
    assert not g.evaluate("() => document.getElementById('lead').classList.contains('on')")
    assert not errors, errors


def test_clean_reactor_has_one_ring_and_nothing_spins_on_its_own(browser):
    g, errors = _page(browser, "hub", (900, 600))
    g.evaluate("() => hub.setStyle('clean')")
    assert g.evaluate("() => R.isClean()")
    assert g.evaluate("() => R.parts.gyros.every(x => !x.g.visible) && !R.parts.motes.points.visible")
    assert g.evaluate("() => document.documentElement.classList.contains('clean')")
    g.wait_for_function("() => !R.booting()", timeout=30000)                                   # the power-up spin is over
    a = g.evaluate("() => R.spin.rotation.z"); time.sleep(1.0); b = g.evaluate("() => R.spin.rotation.z")
    assert abs(b - a) < 0.05, "idle housing turns about one degree a second"
    g.evaluate("() => hub.setStyle('full')")
    assert not g.evaluate("() => R.isClean()") and g.evaluate("() => R.parts.gyros.every(x => x.g.visible)")
    assert not errors, errors


def test_orb_page_takes_the_same_commands(browser):
    g, errors = _page(browser, "orb", (260, 260))
    for st in ("listening", "thinking", "speaking", "idle"):
        g.evaluate(f"() => orb.setState('{st}')")
    g.evaluate("() => orb.setStyle('full')"); g.evaluate("() => orb.setStyle('clean')")
    g.evaluate("() => orb.setState('sleeping')")
    g.wait_for_function("() => R.sleepSettled()", timeout=20000)
    g.evaluate("() => orb.setState('idle')")
    g.wait_for_function("() => R.sleepK() === 0", timeout=3000)
    assert not errors, errors
