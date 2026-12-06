"""One eco/paused decision for the graphics, from power, lock and meeting state."""
import pytest
from PyQt6.QtCore import QCoreApplication

import hub_power as hp


@pytest.fixture
def watch(monkeypatch):
    QCoreApplication.instance() or QCoreApplication([])
    monkeypatch.setattr(hp, "_on_battery", lambda: False)
    monkeypatch.setattr(hp, "_low_power", lambda: False)
    monkeypatch.setattr(hp, "_screen_off", lambda: False)
    w = hp.PowerWatch("auto")
    got = []
    w.changed.connect(got.append)
    w.got = got
    return w


def test_full_on_ac(watch):
    assert watch.state()["eco"] is False and watch.state()["paused"] is False


def test_battery_or_low_power_goes_eco(watch):
    watch.battery = True
    assert watch.state()["eco"]
    watch.battery, watch.low_power = False, True
    assert watch.state()["eco"]


def test_meeting_forces_eco_even_in_full_mode(watch):
    watch.set_mode("full")
    assert not watch.state()["eco"]
    watch.set_meeting(True)
    assert watch.state()["eco"] and watch.got[-1]["meeting"]


def test_forced_eco_on_ac(watch):
    watch.set_mode("eco")
    assert watch.state()["eco"]


def test_locked_screen_pauses_rendering(watch, monkeypatch):
    monkeypatch.setattr(hp, "_screen_off", lambda: True)
    watch._poll_screen()
    assert watch.got[-1]["paused"]


def test_only_changes_are_emitted(watch):
    watch.emit_now(); watch.emit_now(); watch.emit_now()
    assert len(watch.got) == 1


def test_unknown_mode_falls_back_to_auto(watch):
    watch.set_mode("turbo")
    assert watch.mode == "auto"
