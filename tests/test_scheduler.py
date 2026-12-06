"""Timers, alarms, focus sessions and routines on a fake clock -- no waiting,
no real config files, no live session."""
import os
import sys
from datetime import datetime
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

from core import scheduler as sch


class Clock:
    def __init__(self, t=None):
        self.t = t if t is not None else datetime(2026, 10, 5, 9, 0, 0).timestamp()   # a Monday, 09:00

    def __call__(self):
        return self.t


@pytest.fixture
def env(tmp_path, monkeypatch):
    clock, fired = Clock(), []
    s = sch.Scheduler(tmp_path / "schedule.json", clock, on_fire=lambda it, ev: fired.append((it, ev)))
    monkeypatch.setattr(sch, "_instance", s)
    return s, clock, fired, tmp_path


# ── parsing ────────────────────────────────────────────────────────────────
def test_parse_clock():
    assert sch.parse_clock("7:30") == (7, 30)
    assert sch.parse_clock("7pm") == (19, 0)
    assert sch.parse_clock("12:15 am") == (0, 15)
    assert sch.parse_clock("19.45") == (19, 45)
    assert sch.parse_clock("25:00") is None and sch.parse_clock("13pm") is None and sch.parse_clock("") is None


def test_repeat_and_next_at():
    assert sch.normalise_repeat("Mon, Wed") == "mon,wed"
    assert sch.normalise_repeat("once") == ""
    now = Clock()()                                           # Monday 09:00
    assert datetime.fromtimestamp(sch.next_at(8, 0, "", now)).day == 6        # tomorrow 08:00
    sat = datetime.fromtimestamp(sch.next_at(8, 0, "weekends", now))
    assert sat.weekday() == 5 and sat.hour == 8


# ── timers ─────────────────────────────────────────────────────────────────
def test_timer_fires_once_and_is_removed(env):
    s, clock, fired, _ = env
    it = s.add_timer(600, "pasta")
    assert s.tick() == 0
    clock.t += 599
    assert s.tick() == 0
    clock.t += 2
    assert s.tick() == 1 and fired[0][0].label == "pasta" and fired[0][1]["type"] == "done"
    assert s.items() == [] and s.tick() == 0
    assert it.id not in [i.id for i in s.items()]


def test_pause_resume_extend_and_countdown(env):
    s, clock, fired, _ = env
    s.add_timer(300, "tea")
    clock.t += 100
    s.pause("tea")
    clock.t += 1000                                           # paused: nothing moves
    assert s.tick() == 0 and s.countdown().remaining(clock.t) == pytest.approx(200)
    s.resume("tea")
    s.extend("tea", 60)
    assert s.countdown().remaining(clock.t) == pytest.approx(260)
    clock.t += 261
    assert s.tick() == 1


def test_cancel_never_wipes_everything_by_accident(env):
    s, *_ = env
    s.add_timer(60, "a"); s.add_timer(60, "b")
    assert s.cancel("") == []
    assert [i.label for i in s.cancel("a")] == ["a"]
    assert len(s.cancel("all")) == 1


def test_alarm_repeats(env):
    s, clock, fired, _ = env
    s.add_alarm(9, 30, "standup", "weekdays")
    clock.t += 31 * 60
    assert s.tick() == 1
    nxt = datetime.fromtimestamp(s.items("alarm")[0].due)
    assert (nxt.weekday(), nxt.hour, nxt.minute) == (1, 9, 30)  # Tuesday


def test_survives_restart_and_fires_late(env):
    s, clock, fired, tmp = env
    s.add_timer(60, "laundry")
    s.add_alarm(10, 0, "daily one", "daily")
    clock.t += 3 * 3600                                      # JARVIS was closed for three hours
    late = []
    s2 = sch.Scheduler(tmp / "schedule.json", clock, on_fire=lambda it, ev: late.append((it.label, ev)))
    assert [i.label for i in s2._late] == ["laundry"]         # the one-off fires, marked late
    assert [i.label for i in s2.items()] == ["daily one"]      # the repeating one just moves on
    assert s2.items()[0].due > clock.t


def test_focus_cycles_through_breaks(env):
    s, clock, fired, _ = env
    s.start_focus(work=25, brk=5, cycles=2)
    clock.t += 25 * 60
    s.tick()
    assert fired[-1][1] == {"type": "focus_phase", "phase": "break", "cycle": 1, "cycles": 2, "minutes": 5}
    s.skip_phase()
    s.tick()
    assert fired[-1][1]["phase"] == "work" and fired[-1][1]["cycle"] == 2
    clock.t += 25 * 60
    s.tick()
    assert fired[-1][1] == {"type": "focus_complete", "cycles": 2}
    assert s.items("focus") == []


def test_stopwatch(env):
    s, clock, *_ = env
    s.stopwatch_start(); clock.t += 12.5
    assert s.stopwatch_lap() == pytest.approx(12.5)
    clock.t += 2
    assert s.stopwatch_stop() == pytest.approx(14.5)
    clock.t += 100
    assert s.stopwatch_elapsed() == pytest.approx(14.5)


# ── the tools ──────────────────────────────────────────────────────────────
def test_timer_tool(env):
    from actions.timers import timer
    s, clock, *_ = env
    assert "8 minutes" in timer({"action": "set", "minutes": 8, "label": "pasta"})
    assert "How long" in timer({"action": "set"})
    assert "Alarm set" in timer({"action": "alarm", "time": "7:15 am", "repeat": "weekdays"})
    lst = timer({"action": "list"})
    assert "pasta" in lst and "Alarm" in lst
    assert "Added 2 minutes" in timer({"action": "add", "minutes": 2})
    assert "Cancelled pasta" in timer({"action": "cancel", "label": "pasta"})
    assert "Focus session started" in timer({"action": "focus_start"})
    assert "ended" in timer({"action": "focus_stop"})
    assert "Stopwatch running" in timer({"action": "stopwatch_start"})
    assert s.stopwatch["start"] is not None


def test_routines_tool(env, monkeypatch):
    from actions import routines as rt
    s, *_ , tmp = env
    monkeypatch.setattr(rt, "STORE", tmp / "routines.json")
    out = rt.routine({"action": "create", "name": "Study mode",
                      "steps": "1. open Notes 2. set volume to 20; start a 25 minute focus session"})
    assert "3 steps" in out
    run = rt.routine({"action": "run", "name": "study mode please"})
    assert run.startswith("[ROUTINE: Study mode]") and "2. set volume to 20" in run
    assert "Study mode: 3 steps" in rt.routine({"action": "list"})
    assert "weekdays" in rt.routine({"action": "schedule", "name": "study mode", "time": "16:00", "repeat": "weekdays"})
    assert s.items("routine")[0].label == "study mode"
    assert "Deleted" in rt.routine({"action": "delete", "name": "study mode"})
    assert s.items("routine") == []
    assert "don't have" in rt.routine({"action": "run", "name": "nope"})


def test_split_steps_bounds():
    from actions.routines import MAX_STEPS, split_steps
    assert split_steps("open mail then check calendar") == ["open mail", "check calendar"]
    assert len(split_steps(";".join(f"step {i}" for i in range(40)))) == MAX_STEPS


# ── heads-up cards ─────────────────────────────────────────────────────────
_APP = None


def test_headsup_stack_limit_and_dismiss():
    from PyQt6.QtWidgets import QApplication
    global _APP
    _APP = QApplication.instance() or QApplication([])
    import hub_headsup as hu
    m = hu.HeadsUp()
    for i in range(6):
        m.show(f"card {i}", "body", "info")
    assert len(m.cards) <= 4
    hit = []
    c = m.show("timer", "done", "timer", sticky=True, buttons=[("Stop", lambda: hit.append(1))], key="k")
    c.buttons[0].click()
    assert hit == [1] and c.t_out >= 0                    # dismissing, fades out
    m.show("again", key="k2"); m.dismiss("k2")
    assert all(x.t_out >= 0 for x in m.cards if x.key == "k2")
