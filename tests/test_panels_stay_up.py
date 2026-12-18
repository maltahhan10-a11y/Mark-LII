"""One broken panel, button or phone message must not close JARVIS.

On 16 and 17 December 2026 he closed himself three times: twice because the Results panel asked for a function
that is not there (PyQt ends the program when a slot raises), once because a message from Telegram called into
the Phone page after it had been closed.
"""
import gc
import json
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace as NS

import pytest
from PyQt6.QtCore import QCoreApplication, QEvent
from PyQt6.QtWidgets import QApplication, QLabel, QPushButton, QWidget

from core import crash_guard

ROOT = Path(__file__).resolve().parent.parent
RESULTS = [("Morning brief", "# Today\n**Two things.** See [a page](https://example.com)\n- one\n- two\n```\ncode\n```", time.time() - 200_000),
           ("<b>News</b>", "1 < 2 && 3 > 2", time.time())]


def pump(n=5):
    for _ in range(n):
        QApplication.processEvents()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)


@pytest.fixture
def caught(monkeypatch):
    """The catcher as in the real app, without writing to the real log."""
    monkeypatch.setattr(crash_guard, "_on", False)
    monkeypatch.setattr(sys, "excepthook", sys.excepthook)
    monkeypatch.setattr(threading, "excepthook", threading.excepthook)
    crash_guard.errors.clear()
    crash_guard.catch()
    told = []
    monkeypatch.setattr(crash_guard, "on_error", told.append)
    yield told
    crash_guard.errors.clear()


# ── Results ─────────────────────────────────────────────────────────────────
def test_results_open_with_something_in_them(caught):
    from hub_pages import ResultsPage
    p = ResultsPage(list(RESULTS))
    assert p._list.count() == 2 and p._title.text() == "<b>News</b>" and "1 < 2" in p._text.toPlainText()
    p._list.setCurrentRow(1)
    assert "Two things." in p._text.toPlainText() and "**" not in p._text.toPlainText()
    assert not caught


def test_results_empty_then_filled_keeps_your_place(caught):
    from hub_pages import ResultsPage
    r = []
    p = ResultsPage(r)
    assert p._title.text() == "Nothing yet" and p._list.isHidden()
    r += RESULTS; p.refresh()
    p._list.setCurrentRow(1)
    r.append(("Weather", "Clear.", time.time() + 5)); p.refresh()
    assert p._title.text() == "Morning brief" and p._list.currentRow() == 2      # still reading the same one
    p._list.setCurrentRow(0); r.append(("Scores", "2-1", time.time() + 9)); p.refresh()
    assert p._title.text() == "Scores"                                          # at the top, it follows what is new
    assert not caught


def test_results_survive_a_restart(tmp_path, monkeypatch):
    import hub_pages
    monkeypatch.setattr(hub_pages, "RESULTS_FILE", tmp_path / "cache" / "results.json")
    assert hub_pages.load_results() == []
    hub_pages.keep_results([(f"r{i}", "x", float(i)) for i in range(30)])
    got = hub_pages.load_results()
    assert len(got) == hub_pages.MOST_RESULTS and got[-1] == ("r29", "x", 29.0)
    hub_pages.RESULTS_FILE.write_text('{"not": "a list"}')
    assert hub_pages.load_results() == []


# ── the catcher ─────────────────────────────────────────────────────────────
def test_a_slot_that_fails_is_written_down_once_and_the_app_goes_on(caught):
    b = QPushButton()
    b.clicked.connect(lambda: 1 / 0)
    for _ in range(50):
        b.click()                                            # without the hook this line ends the test run
    assert len(crash_guard.errors) == 1 and crash_guard.errors[0]["times"] == 50
    assert len(caught) == 1 and "ZeroDivisionError" in caught[0]


def test_a_failing_thread_is_caught_too(caught):
    t = threading.Thread(target=lambda: [][1], name="weather-fx"); t.start(); t.join()
    assert "weather-fx" in caught[0] and "test_panels_stay_up.py" in crash_guard.errors[0]["where"]


def test_telling_the_user_cannot_make_it_worse(caught, monkeypatch):
    monkeypatch.setattr(crash_guard, "on_error", lambda text: 1 / 0)
    b = QPushButton(); b.clicked.connect(lambda: [][0]); b.click()
    assert crash_guard.errors


# ── panels ──────────────────────────────────────────────────────────────────
def _host(build):
    from hub_panels import PanelHost, Spec
    return PanelHost([Spec("overview", "Overview", "", QWidget, pinned=True), Spec("bad", "Weather", "", build), Spec("good", "Files", "", QWidget)])


def test_a_panel_that_cannot_open_says_so_and_can_be_tried_again(caught):
    from hub_panels import BrokenPanel
    broken = [True]

    def build():
        if broken[0]:
            raise ImportError("cannot import name 'to_html'")
        return QLabel("fine now")
    h = _host(build); h.open("overview"); h.open("bad")
    w = h.widget("bad")
    assert isinstance(w, BrokenPanel) and any("to_html" in x.text() for x in w.findChildren(QLabel))
    assert "opening the Weather panel" in caught[0]
    h.open("good"); assert h.front == "good"                 # everything else works
    h.pop_out("bad"); h.dock("bad"); h.close("bad"); h.open("bad")
    broken[0] = False
    h.widget("bad").findChildren(QPushButton)[0].click(); pump()
    assert isinstance(h.widget("bad"), QLabel) and h.front == "bad"


def test_a_phone_message_after_the_phone_page_closed(caught, monkeypatch):
    from core.remote.desk import Desk
    from hub_remote import RemoteOrders, bus
    d = Desk(NS(live=None, declarations=lambda: []), log=lambda t: None)
    seen = []
    for _ in range(20):
        p = RemoteOrders(desk=lambda: d)
        d.changed(); pump(1)
        p.deleteLater(); del p; pump(2); gc.collect()
        ts = [threading.Thread(target=d.changed) for _ in range(4)]      # used to be a call into freed memory
        [t.start() for t in ts]; [t.join() for t in ts]
        pump(1)
    bus().changed.connect(lambda: seen.append(1)); d.changed(); pump(2)
    assert seen and not caught


def test_no_page_hands_its_own_signal_to_something_that_outlives_it():
    """`x.callback = self.signal.emit` keeps a bare pointer to the page. Only objects that live as long as the app may."""
    import re
    bad = []
    for f in [*ROOT.glob("*.py"), *(ROOT / "plugins").glob("*.py")]:
        for i, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
            if re.search(r"\.\w+ = self\.\w+\.emit\s*(?:#.*)?$", line):
                bad.append(f"{f.name}:{i}")
    assert not bad, bad


def test_a_web_page_that_dies_is_loaded_again_a_few_times_only(monkeypatch, caught):
    import hub_web
    from PyQt6.QtCore import QObject, pyqtSignal

    class Page(QObject):
        renderProcessTerminated = pyqtSignal(object, int)

    class View(QObject):
        def __init__(self): super().__init__(); self.p, self.n = Page(self), 0
        def page(self): return self.p
        def reload(self): self.n += 1
    notes = []
    monkeypatch.setattr(crash_guard, "note", notes.append)
    monkeypatch.setattr(hub_web.QTimer, "singleShot", lambda ms, ctx, fn: fn())
    v = View(); hub_web.watch(v, "globe")
    v.p.renderProcessTerminated.emit(NS(name="NormalTerminationStatus"), 0)
    assert v.n == 0 and not notes                            # closed on purpose
    for _ in range(6):
        v.p.renderProcessTerminated.emit(NS(name="CrashedTerminationStatus"), 11)
    assert v.n == hub_web.MOST and "stays off" in notes[-1]


# ── the whole hub ───────────────────────────────────────────────────────────
@pytest.mark.skipif(sys.platform != "darwin", reason="the copy is sealed off with macOS's sandbox-exec")
def test_every_panel_opened_clicked_popped_out_and_closed(tmp_path):
    out = tmp_path / "r.json"
    r = subprocess.run([sys.executable, str(ROOT / "tools" / "crash_test.py"), "--rounds", "1", "--json", str(out)], capture_output=True, text=True, timeout=240)
    assert out.exists(), f"the app died (code {r.returncode}): {r.stdout[-600:]} {r.stderr[-2500:]}"
    d = json.loads(out.read_text())
    assert d["panels"] >= 19 and d["clicks"] > 60
    assert not d["trouble"], d["trouble"]
