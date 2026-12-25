"""Gestures of the user's own: kept, read, held, run once, recorded, and never allowed to break a built-in one."""
import math

import numpy as np
import pytest

from core import hand_shapes as shapes, my_gestures as mg


def hand(name, at=(.5, .6), size=.15, turn=0.0):
    """The usual outline of a sign, somewhere in the picture."""
    p = np.asarray(shapes.typical(name), np.float32)
    p = p / shapes.size(p)
    c, s = math.cos(turn), math.sin(turn)
    return (p @ np.array([[c, s], [-s, c]], np.float32)) * size + np.array(at, np.float32)


class Film:
    """Pictures at 30 a second for a Watcher."""

    def __init__(self, tmp_path, *things):
        self.store = mg.Store(tmp_path / "mine.json")
        for g in things:
            self.store.put(g)
        self.ran, self.now = [], 1000.0
        self.w = mg.Watcher(lambda g: self.ran.append(g.command), self.store)

    def show(self, points, ms, **more):
        r = None
        for _ in range(int(ms / 33)):
            self.now += 33
            r = self.w.update(self.now, [{"points": points, "side": "Right", "busy": "", **more}] if points is not None else [])
        return r

    def draw(self, path, ms=900, name="point"):
        """One finger moves along `path` (fractions of the picture)."""
        path = np.array(path, float)
        n = int(ms / 33)
        along = np.linspace(0, len(path) - 1, n)
        base = hand(name)
        self.show(base + (path[0] - base[8]), 500)
        for a in along:
            i = min(int(a), len(path) - 2)
            q = path[i] + (path[i + 1] - path[i]) * (a - i)
            self.now += 33
            self.w.update(self.now, [{"points": base + (q - base[8]), "side": "Right", "busy": ""}])
        self.show(base + (path[-1] - base[8]), 500)


@pytest.mark.parametrize("name", [k for k in mg.FREE if k in shapes.NAMES] + list(mg.TAKEN))
def test_every_sign_is_read_from_its_own_picture(name):
    assert shapes.read(hand(name))[0] == name


def test_a_held_sign_runs_its_command_once(tmp_path):
    f = Film(tmp_path, mg.Gesture("Thumbs up", "play my music", known="thumbs_up"))
    r = f.show(hand("thumbs_up"), 300)
    assert r.key == "thumbs_up" and r.label == "Thumbs up" and 0 < r.held < 1 and not f.ran
    assert f.show(hand("thumbs_up"), 3000).held == 1 and f.ran == ["play my music"]
    f.show(None, 1500)
    f.show(hand("thumbs_up"), 900)
    assert len(f.ran) == 2


def test_nothing_runs_while_practising_busy_resting_or_switched_off(tmp_path):
    g = mg.Gesture("Thumbs up", "play my music", known="thumbs_up")
    f = Film(tmp_path, g)
    f.w.practice = True
    assert f.show(hand("thumbs_up"), 1500).key == "thumbs_up" and not f.ran
    f.w.practice = False
    f.show(None, 100)
    r = f.show(hand("thumbs_up"), 1500, busy="Fist")
    assert r.label == "Fist" and not r.command and not f.ran
    f.show(hand("thumbs_up"), 1500, ignore=True)
    g.on = False
    f.store.put(g)
    f.show(hand("thumbs_up"), 1500)
    assert not f.ran


def test_a_moving_or_far_away_hand_is_not_a_held_sign(tmp_path):
    f = Film(tmp_path, mg.Gesture("Rock on", "open spotify", known="rock"))
    for i in range(60):
        f.now += 33
        f.w.update(f.now, [{"points": hand("rock", at=(.2 + .01 * i, .5)), "busy": ""}])
    assert not f.ran
    f.show(None, 100)
    f.show(hand("rock", size=.02), 2000)
    assert not f.ran


def test_a_circle_drawn_in_the_air(tmp_path):
    f = Film(tmp_path, mg.Gesture("Circle clockwise", "take a screenshot", known="circle_right"))
    f.draw([(.5 + .15 * math.sin(a), .4 - .15 * math.cos(a)) for a in np.linspace(0, 2 * math.pi, 30)])
    assert f.ran == ["take a screenshot"] and f.w.last_move[0] == "Circle clockwise"


def test_a_sign_recorded_here_is_read_and_the_others_are_not(tmp_path):
    rec, now = mg.Recorder("shape"), 0.0
    odd = hand("three")
    odd[20] = odd[17] + (odd[20] - odd[17]) * .2              # no sign that is known
    lm = [[_P(x, y) for x, y in odd]]
    while not rec.done and now < 8000:
        now += 33
        rec.feed(lm, ["Right"], 1.0, now)
    assert rec.done and rec.progress == 1
    f = Film(tmp_path, rec.gesture("Claw", "mute"))
    f.show(odd, 1500)
    assert f.ran == ["mute"]
    f.show(None, 1500)
    f.show(hand("fist"), 1500)
    f.show(hand("palm"), 1500)
    assert f.ran == ["mute"]
    again = mg.Store(tmp_path / "mine.json")                 # and it is still there after a restart
    assert [g.name for g in again.items] == ["Claw"] and again.items[0].reader() is not None


class _P:
    def __init__(self, x, y):
        self.x, self.y, self.z = float(x), float(y), 0.0


def test_a_recording_that_looks_like_a_built_in_one_is_warned_about(tmp_path):
    rec, now = mg.Recorder("shape"), 0.0
    lm = [[_P(x, y) for x, y in hand("palm")]]
    while not rec.done and now < 8000:
        now += 33
        rec.feed(lm, ["Right"], 1.0, now)
    assert "already works" in rec.looks_like(mg.Store(tmp_path / "x.json"))


def test_one_sign_has_one_job_and_a_bad_file_loses_nothing(tmp_path):
    st = mg.Store(tmp_path / "mine.json")
    st.put(mg.Gesture("Thumbs up", "a", known="thumbs_up"))
    st.put(mg.Gesture("Thumbs up", "b", known="thumbs_up"))
    assert [g.command for g in st.items] == ["b"]
    text = (tmp_path / "mine.json").read_text()
    (tmp_path / "mine.json").write_text(text.replace('{"gestures": [', '{"gestures": [{"nonsense": 1}, '))
    assert [g.command for g in mg.Store(tmp_path / "mine.json").items] == ["b"]
    (tmp_path / "mine.json").write_text("not json")
    assert mg.Store(tmp_path / "mine.json").items == []


def test_made_and_removed_by_voice(tmp_path, monkeypatch):
    from actions import my_gestures as tool
    st = mg.Store(tmp_path / "mine.json")
    monkeypatch.setattr(mg, "store", lambda: st)
    say = lambda **a: tool.my_gestures(a)                    # noqa: E731
    assert "now does this: open spotify" in say(action="add", gesture="rock sign", command="open spotify")
    assert "Before, it did: open spotify" in say(action="add", gesture="rock", command="open discord")
    assert "Rock on: open discord" in say(action="list")
    assert "built in" in say(action="add", gesture="fist", command="open discord")
    assert say(action="add", gesture="moonwalk", command="x").startswith("Error: I do not know")
    assert "is off" in say(action="off", gesture="rock") and not st.items[0].on
    assert "Removed" in say(action="remove", gesture="rock") and not st.items
    assert say(action="remove", gesture="rock").startswith("Error")


def test_voices_by_voice(monkeypatch):
    from actions import my_gestures as tool
    from memory import config_manager as cm
    now = ["jarvis"]
    monkeypatch.setattr(cm, "get_voice", lambda: now[0])
    monkeypatch.setattr(cm, "save_voice", lambda v: now.__setitem__(0, v))
    assert "Ultron" in tool.change_voice({"voice": "the Ultron voice".replace("the ", "")}) and now == ["ultron"]
    assert "already" in tool.change_voice({"voice": "ultron"})
    assert tool.change_voice({"voice": "Edeth"}) and now == ["edith"]
    assert tool.change_voice({"voice": "morgan"}).startswith("Error") and now == ["edith"]


# ── the panel ────────────────────────────────────────────────────────────────

class Engine:
    running, last_error = True, None

    def __init__(self, things):
        self.mine, self.sink, self.capture = mg.Watcher(things=things), None, None

    def set_stage_sink(self, sink, picture=False):
        self.sink = sink

    def arm_capture(self, sink):
        self.capture = sink

    def disarm_capture(self):
        self.capture = None


@pytest.fixture
def page(tmp_path):
    from PyQt6 import QtWebEngineWidgets                      # noqa: F401  (must come before the application)
    from PyQt6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication(["test"])
    from hub_gestures import GesturesPage
    things = mg.Store(tmp_path / "mine.json")
    e, ran = Engine(things), []
    p = GesturesPage(lambda: e, ran.append, things=things)
    p.show()
    app.processEvents()
    p.e, p.ran, p.app = e, ran, app
    yield p
    p.hide()
    p.deleteLater()


def test_the_panel_makes_a_gesture(page):
    assert page.e.sink is not None                            # it watches while it is open
    page.open_form()
    assert page.e.mine.practice                               # nothing runs while one is being made
    f = page._side.currentWidget()
    assert not f._save.isEnabled()
    f._pick("rock")
    f._command.setText("open spotify")
    f._check()
    assert f._save.isEnabled() and f._name.text() == "Rock on"
    f._keep()
    page.app.processEvents()
    assert [(g.known, g.command) for g in page.things.items] == [("rock", "open spotify")]
    page._close_form()
    assert not page.e.mine.practice
    page.hide()
    page.app.processEvents()
    assert page.e.sink is None                                # and costs nothing once it is closed


def test_the_panel_records_one(page):
    page.open_form(record="shape")
    f = page._side.currentWidget()
    f._record("shape")
    assert page.e.capture is not None and page.stage.recording is not None
    now = 0.0
    lm = [[_P(x, y) for x, y in hand("call")]]
    while not f._rec.done:
        now += 33
        page.e.capture(lm, ["Right"], 1.0, now)
    f._watch()
    assert page.e.capture is None and page.stage.recording is None
    f._command.setText("mute")
    f._name.setText("Mine")
    f._keep()
    assert page.things.items[0].name == "Mine" and page.things.items[0].takes


def test_the_panel_draws_in_every_state(page):
    r = mg.Reading(hands=1, key="rock", label="Rock on", sure=.9, held=.5, command="open spotify", fingers=(0, 1, 0, 0, 1), size=.2)
    pts = [(float(x), float(y), 0.0) for x, y in hand("rock")]
    for hands, reading in (([], None), ([pts], r), ([pts, pts], mg.Reading(hands=2)), ([pts], mg.Reading(hands=1, moving=True, path=((.1, .1), (.2, .2), (.3, .3))))):
        page.stage._on_seen(hands, reading, np.zeros((36, 64, 3), np.uint8), {"fps": 30.0, "ms": 9.0}, .5625)
        assert not page.grab().isNull()
    page.e.running = False
    assert page.stage._state()[0] == "Hand gestures are off"


def test_the_page_fits_a_narrow_window():
    from PyQt6.QtWidgets import QApplication
    import hub_gestures
    app = QApplication.instance() or QApplication([])
    page = hub_gestures.GesturesPage(lambda: None, lambda _t: None)
    for w, h in ((560, 520), (1000, 760), (560, 520)):
        page.resize(w, h)
        page.show()
        app.processEvents()
        a, b = page.stage.geometry(), page._side.geometry()
        assert not a.intersects(b) and page.rect().contains(a) and page.rect().contains(b), (w, h, a, b)
        assert (b.top() > a.bottom()) == (w == 560)
    page.close()
