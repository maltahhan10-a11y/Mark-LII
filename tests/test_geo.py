"""The location helper: a fix gets through, and a slow one holds nothing up."""
import sys
import time

import pytest
from PyQt6.QtCore import QCoreApplication

from core import geo


@pytest.fixture
def app():
    return QCoreApplication.instance() or QCoreApplication([])


def _wait(app, until, seconds=8):
    end = time.monotonic() + seconds
    while not until() and time.monotonic() < end:
        app.processEvents()
        time.sleep(0.005)
    return until()


def _pretend(monkeypatch, tmp_path, body):
    """Stand in for core/geo_source.py with a script of our own."""
    script = tmp_path / "helper.py"
    script.write_text("import sys, time\nsay = lambda *w: print(*w, flush=True)\n" + body, "utf-8")
    real = geo.subprocess.Popen
    monkeypatch.setattr(geo.subprocess, "Popen", lambda args, **kw: real([sys.executable, str(script)], **kw))
    monkeypatch.setattr(geo, "LAST_FIX", tmp_path / "fix.json")


def test_fixes_arrive_and_another_can_be_asked_for(app, monkeypatch, tmp_path):
    _pretend(monkeypatch, tmp_path, "say('state granted')\nsay('fix 24.7 46.7 12')\nsys.stdin.readline()\nsay('fix 25.2 55.3 8')\nsys.stdin.read()")
    got, loc = [], geo.GeoLocator()
    loc.fix.connect(got.append)
    loc._begin_on_its_own()
    assert _wait(app, lambda: got) and got[0] == {"lat": 24.7, "lon": 46.7, "acc": 12.0} and loc.status == "granted"
    loc.refresh()
    assert _wait(app, lambda: len(got) == 2) and got[1]["lat"] == 25.2
    loc._helper.kill()


def test_a_windows_that_takes_its_time_does_not_hold_the_app(app, monkeypatch, tmp_path):
    _pretend(monkeypatch, tmp_path, "time.sleep(30)")
    loc, start = geo.GeoLocator(), time.monotonic()
    loc._begin_on_its_own()
    worst, last = 0.0, time.monotonic()
    while time.monotonic() < start + 1:
        app.processEvents()
        time.sleep(0.005)
        now = time.monotonic()
        worst, last = max(worst, now - last), now
    assert worst < 0.5
    loc._helper.kill()


def test_nonsense_from_the_helper_is_harmless(app):
    loc = geo.GeoLocator()
    for line in ("", "fix", "fix a b c", "state", "hello there"):
        loc._heard(line)
    assert loc.status == "unknown"
