"""Answers appear as they are spoken: the activity entry, the subtitle, the results."""
import time

import pytest

pytest.importorskip("PyQt6")
from PyQt6.QtWidgets import QApplication  # noqa: E402


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def _run(app, seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        app.processEvents()
        time.sleep(.003)


@pytest.fixture
def log(app):
    import ui
    w = ui.LogWidget()
    yield w
    w.deleteLater()


def test_a_spoken_answer_is_one_entry_that_grows(app, log):
    log.stream("ai", "It is")
    _run(app, .2)
    assert "It is" in log.toPlainText()
    log.stream("ai", "It is seven o'clock.")
    log.append_log("Jarvis: It is seven o'clock.")
    log.stream("ai", "")
    _run(app, .5)
    assert log.toPlainText().count("It is") == 1 and "seven o'clock." in log.toPlainText()
    log.append_log("Jarvis: Another one.")
    _run(app, .4)
    assert log.toPlainText().count("Jarvis") == 2


def test_an_entry_goes_on_below_whatever_came_between(app, log):
    log.stream("ai", "First half,")
    _run(app, .3)
    log.append_log("SYS: a note")
    _run(app, .3)
    log.stream("ai", "First half, second half.")
    log.append_log("Jarvis: First half, second half.")
    _run(app, .6)
    text = log.toPlainText()
    assert text.count("First half,") == 1 and text.index("a note") < text.index("second half.")


def test_an_answer_cut_off_does_not_swallow_the_next(app, log):
    log.stream("ai", "I was about to")
    _run(app, .3)
    log.stream("ai", "")
    log.append_log("Jarvis: Of course.")
    _run(app, .4)
    assert "I was about to" in log.toPlainText() and "Of course." in log.toPlainText()


def test_subtitles_keep_pace_turn_the_page_and_go_away(app, monkeypatch):
    import hub_subtitle as hs
    from hub_fonts import F
    now = [100.0]
    monkeypatch.setattr(hs.time, "monotonic", lambda: now[0])
    w = hs.Words()
    text = "one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen"
    w.say("ai", text)
    first = w.lines(F(10), 120, 2)
    assert len(first) == 2 and first[0][0][1] == "one"
    for _ in range(400):
        now[0] += .02
        w.step()
    assert w.shown == len(text)
    assert w.lines(F(10), 120, 2)[-1][-1][1] == "sixteen"
    w.say("ai", "")
    now[0] += hs.LINGER + .1
    assert not w.step() and w.text == ""
