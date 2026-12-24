"""Screen control must never read JARVIS's own window, and must never take JARVIS down.

2026-12-16: "open screen control" read the accessibility tree of the front app
from a worker thread. The front app was JARVIS's own hub; inside one process
that call runs AppKit and Chromium on the calling thread, and Chromium aborts
when it is not its own (SIGTRAP). No except clause can catch that, so the rule
is that the call is never made.
"""
import os
import subprocess
import sys
import textwrap

import pytest

from actions import screen_agent as sa
from core import ax, crash_guard, escape_stop, selection

mac = pytest.mark.skipif(sys.platform != "darwin" or not ax._OK, reason="macOS only")


@mac
def test_our_own_process_is_never_read(monkeypatch):
    def boom(*_a):
        raise AssertionError("asked AppKit for our own tree")
    monkeypatch.setattr(ax.AS, "AXIsProcessTrusted", lambda: True)
    monkeypatch.setattr(ax.AS, "AXUIElementCreateApplication", boom)
    snap = ax.snapshot(pid=os.getpid())
    assert snap.error and not snap.usable
    assert "could not" in ax.menu("File > Quit", os.getpid())
    assert selection._ax_selection(os.getpid()) == ""


@mac
def test_the_app_behind_jarvis_is_read_when_jarvis_is_in_front(monkeypatch):
    me = os.getpid()
    win = lambda pid, name, layer=0, w=900, h=600, alpha=1.0: {  # noqa: E731
        "kCGWindowOwnerPID": pid, "kCGWindowOwnerName": name, "kCGWindowLayer": layer, "kCGWindowAlpha": alpha,
        "kCGWindowBounds": {"Width": w, "Height": h, "X": 0, "Y": 0}}
    monkeypatch.setattr(ax, "_windows_front_to_back", lambda: [
        win(me, "Python"), win(50, "Dock", layer=20), win(51, "Ghost", alpha=0.0), win(52, "Tiny", w=20, h=20),
        win(60, "Notes"), win(61, "Safari")])
    monkeypatch.setattr(ax, "front_app", lambda: (me, "Python"))
    assert ax.target_app() == (60, "Notes")
    monkeypatch.setattr(ax, "front_app", lambda: (61, "Safari"))
    assert ax.target_app() == (61, "Safari")
    monkeypatch.setattr(ax, "front_app", lambda: (me, "Python"))
    monkeypatch.setattr(ax, "_windows_front_to_back", lambda: [win(me, "Python")])
    assert ax.target_app() == (0, "")
    monkeypatch.setattr(ax.AS, "AXIsProcessTrusted", lambda: True)
    assert "no app" in ax.snapshot().error.lower()


@mac
def test_the_crash_itself_stays_fixed():
    """The real thing: a process with a web view whose worker thread takes a snapshot of itself."""
    code = textwrap.dedent("""
        import os, sys, threading, time
        sys.path.insert(0, %r)
        from PyQt6.QtWebEngineWidgets import QWebEngineView
        from PyQt6.QtCore import QTimer
        from PyQt6.QtWidgets import QApplication
        app = QApplication(["t"])
        v = QWebEngineView(); v.setHtml("<button>x</button>")
        from core import ax, selection
        ax.AS.AXIsProcessTrusted = lambda: True
        def work():
            time.sleep(.5)
            s = ax.snapshot(pid=os.getpid()); ax.menu("File", os.getpid()); selection._ax_selection(os.getpid())
            print("ALIVE", bool(s.error), flush=True); os._exit(0)
        threading.Thread(target=work).start()
        QTimer.singleShot(20000, app.quit); app.exec()
    """) % os.getcwd()
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60,
                         env={**os.environ, "QT_QPA_PLATFORM": "offscreen"})
    assert "ALIVE True" in out.stdout, out.stderr[-600:]


# ── taking over ─────────────────────────────────────────────────────────────
class Player:
    def __init__(self, visible=True):
        self.hub_visible, self.log = visible, []

    def hide_hub(self):
        self.hub_visible = False

    def write_log(self, t):
        self.log.append(t)


@pytest.fixture
def ready(monkeypatch):
    monkeypatch.setattr(sa, "_PYAUTOGUI", True)
    monkeypatch.setattr(sa, "pyautogui", type("P", (), {"FAILSAFE": True, "size": staticmethod(lambda: (1000, 800))})())
    monkeypatch.setattr(sa, "problem", lambda: "")
    monkeypatch.setattr(sa, "_ax_wanted", lambda: True)
    monkeypatch.setattr(sa, "_mouse_pos", lambda: (0.0, 0.0))
    monkeypatch.setattr(escape_stop, "start", lambda cb: None)
    monkeypatch.setattr(ax, "activate", lambda pid: True)
    monkeypatch.setattr(ax, "target_app", lambda: (60, "Notes"))


@pytest.mark.parametrize("words", ["open screen control", "screen control", "go into screen control mode", "take over",
                                   "take control of my screen", "Enter Screen Control.", "control my computer"])
def test_asking_for_the_mode_without_a_job_asks_what_to_do(ready, monkeypatch, words):
    monkeypatch.setattr(ax, "snapshot", lambda *a, **k: pytest.fail("there is nothing to do yet"))
    out = sa.do(words, player=Player())
    assert out.startswith("[READY]") and (sa._WIN or "Notes" in out)
    assert not sa._busy.locked()


def test_a_real_job_is_not_mistaken_for_the_mode(ready):
    for words in ("open the settings tab and turn on dark mode", "take over and reply to Sam", "click Continue"):
        assert not sa._just_the_mode(words)


def test_the_hub_steps_aside_before_the_first_look(ready, monkeypatch):
    p, seen = Player(), []
    monkeypatch.setattr(ax, "snapshot", lambda *a, **k: (seen.append(p.hub_visible), ax.Snapshot(app="Notes", error="x").index())[1])
    monkeypatch.setattr(sa, "_look", lambda *a: (b"", "image/png", None))
    monkeypatch.setattr(sa, "_stream", lambda *a, **k: iter(['{"action": "done", "text": "ok"}']))
    assert sa.do("click Continue", player=p) == "Done. ok"
    assert seen == [False]


def test_a_failure_inside_the_loop_is_reported_not_raised(ready, monkeypatch):
    monkeypatch.setattr(ax, "snapshot", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("tree fell over")))
    monkeypatch.setattr(sa, "_look", lambda *a: (_ for _ in ()).throw(RuntimeError("no screen")))
    out = sa.do("click Continue", player=Player(False))
    assert "no screen" in out and "still running" in out
    assert not sa._busy.locked()


def test_missing_permissions_are_named_before_anything_moves(ready, monkeypatch):
    monkeypatch.setattr(sa, "problem", lambda: "I need the Accessibility permission")
    p = Player()
    assert "Accessibility" in sa.do("click Continue", player=p) and p.hub_visible


# ── when something does kill the process ────────────────────────────────────
def test_an_unexpected_end_is_remembered_and_explained(tmp_path, monkeypatch):
    monkeypatch.setattr(crash_guard, "STATE", tmp_path / "running.json")
    monkeypatch.setattr(crash_guard, "_on", False)                         # put back afterwards: only the app writes the real file
    monkeypatch.setattr(crash_guard, "TRACES", tmp_path / "trace.log")
    assert crash_guard.start(handlers=False) is None
    monkeypatch.setattr(crash_guard, "_before_boot", lambda at: at < 5)
    with crash_guard.doing("screen control: click Continue"):
        with crash_guard.doing("reading Notes"):
            pass
        monkeypatch.setattr(crash_guard, "_alive", lambda pid: False)
        last = crash_guard.start(handlers=False)                       # a new launch, the old one never said goodbye
    assert last["doing"] == "screen control: click Continue" and "screen control" in crash_guard.explain(last)
    crash_guard.clean_exit()
    assert crash_guard.start(handlers=False) is None


def test_after_a_crash_in_screen_control_the_next_run_uses_the_screenshot(monkeypatch):
    monkeypatch.setattr(crash_guard, "last", {"doing": "screen control: reading Notes"})
    monkeypatch.setattr(ax, "available", lambda: True)
    monkeypatch.setattr(ax, "trusted", lambda: True)
    assert sa._ax_wanted() is False
    monkeypatch.setattr(crash_guard, "last", None)
