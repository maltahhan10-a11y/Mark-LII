"""Accessibility-first screen control: the tree, the batch loop, the safeguards."""
import json
import sys
import time

import pytest

from actions import screen_agent as sa
from core import ax, confirm, escape_stop


def _el(i, role, name, value="", enabled=True):
    return ax.Element(id=i, role=role, title=name, value=value, enabled=enabled, frame=(10, 10 * i, 80, 20), ref=f"ref{i}")


def _snap(*els, app="Notes", window="Untitled", pid=7):
    s = ax.Snapshot(app=app, pid=pid, window=window, elements=list(els))
    return s.index()


FORM = lambda **kw: _snap(  # noqa: E731
    _el(1, "AXButton", "New Note"), _el(2, "AXButton", "Share"), _el(3, "AXTextField", "Title", kw.get("title", "")),
    _el(4, "AXButton", "Send"), _el(5, "AXCheckBox", "Pin", kw.get("pin", "0")), _el(6, "AXButton", "Delete"),
    _el(7, "AXStaticText", "Hello"))


def test_snapshot_finds_elements_by_name_and_is_usable_only_with_enough_controls():
    s = FORM()
    assert s.usable and s.find("new note").id == 1 and s.find("send", "button").id == 4
    assert s.find("title", "textfield").id == 3 and s.find("nothing here") is None
    assert not _snap(_el(1, "AXButton", "OK")).usable and _snap(_el(1, "AXButton", "OK"), _el(2, "AXButton", "Cancel")).usable
    err = ax.Snapshot(error="no permission").index()
    assert not err.usable
    text = s.listing()
    assert "App: Notes | Window: Untitled" in text and "[3] textfield “Title”" in text and "[5] checkbox “Pin” value=0" in text


def test_diff_reads_changes_from_the_tree():
    before = FORM()
    changed, what = ax.diff(before, FORM(title="Plans", pin="1"))
    assert changed and "Title" in what and "Plans" in what and "Pin" in what
    assert ax.diff(before, FORM()) == (False, "nothing on screen changed")
    opened = _snap(*before.elements, _el(8, "AXButton", "Save"), window="Untitled 2")
    changed, what = ax.diff(before, opened)
    assert changed and "new: button “Save”" in what and "Untitled 2" in what


def test_a_missing_permission_says_how_to_fix_it(monkeypatch):
    if ax._OK:
        monkeypatch.setattr(ax.AS, "AXIsProcessTrusted", lambda: False)
    snap = ax.snapshot()
    assert snap.error and not snap.usable


def test_double_escape_window():
    t = [0.0]
    d = escape_stop.DoublePress(.6, clock=lambda: t[0])
    seq = []
    for x in (1.0, 1.3, 3.0, 3.8, 4.0, 4.2):
        t[0] = x
        seq.append(d.press())
    assert seq == [False, True, False, False, True, False]


class _Run(sa._Run):
    pass


@pytest.fixture
def world(monkeypatch):
    """A fake front window: ax.snapshot returns queued trees; presses and fills are recorded."""
    class W:
        trees, did, plans = [], [], []
        pressed_ok = True
    w = W()
    w.trees, w.did, w.plans = [], [], []
    monkeypatch.setattr(ax, "snapshot", lambda *a, **k: w.trees.pop(0) if len(w.trees) > 1 else w.trees[0])
    monkeypatch.setattr(ax, "press", lambda el: (w.did.append(("press", el.name)), f"pressed {el.kind} “{el.name}”")[1])
    monkeypatch.setattr(ax, "set_value", lambda el, t: (w.did.append(("type", el.name, t)), f"filled {el.kind} “{el.name}”")[1])
    monkeypatch.setattr(ax, "menu", lambda path, pid=0: (w.did.append(("menu", path)), f"chose menu {path}")[1])
    monkeypatch.setattr(sa.models, "call", lambda task, prompt, config_overrides=None: type("R", (), {"text": json.dumps(w.plans.pop(0))})())
    monkeypatch.setattr(sa, "AX_SETTLE_S", 0)
    return w


def _go(w, **kw):
    snap = w.trees[0]
    run = sa._Run("do things")
    return sa._ax_round("do things", run, snap, 1, 10, kw.get("approved", False), lambda m: None), run


def test_a_batch_runs_locally_and_each_step_is_checked_against_the_tree(world):
    world.trees = [FORM(), FORM(title="Plans"), FORM(title="Plans", pin="1")]
    world.plans = [{"thought": "fill and pin", "steps": [{"action": "type", "id": 3, "text": "Plans"}, {"action": "press", "id": 5}],
                    "done": "Titled and pinned the note."}]
    out, run = _go(world)
    assert out == "Done. Titled and pinned the note."
    assert world.did == [("type", "Title", "Plans"), ("press", "Pin")]
    assert len(run.steps) == 3 and "Title" in run.steps[0] and "Pin" in run.steps[1]


def test_a_step_that_changes_nothing_stops_the_batch_so_the_model_can_replan(world):
    world.trees = [FORM(), FORM(), FORM()]
    world.plans = [{"thought": "x", "steps": [{"action": "press", "id": 1}, {"action": "press", "id": 2}]}]
    out, run = _go(world)
    assert out is sa._CONTINUE and world.did == [("press", "New Note")]
    assert "nothing on screen changed" in run.steps[0]


def test_irreversible_presses_wait_for_the_on_screen_confirmation(world, monkeypatch):
    shown = []
    monkeypatch.setattr(confirm, "_ask_touch_id", lambda *a: None)
    confirm.bind(show=lambda t, d: shown.append((t, d)), hide=lambda: None)
    try:
        world.trees = [FORM(), FORM()]
        world.plans = [{"thought": "send it", "steps": [{"action": "press", "id": 4}]}]
        out, _ = _go(world)
        assert "CONFIRMATION_PENDING" in out and world.did == [] and "Send" in shown[0][0]
        confirm.resolve(True)
        for _ in range(100):
            if world.did:
                break
            time.sleep(.01)
        assert world.did == [("press", "Send")]
        world.did.clear(); shown.clear()
        world.plans = [{"thought": "send it", "steps": [{"action": "press", "id": 4}]}]
        _go(world, approved=True)                                               # already approved: no question
        assert world.did == [("press", "Send")] and not shown
    finally:
        confirm.bind(None, None)


def test_asking_for_eyes_or_returning_nothing_falls_back_to_the_screenshot(world):
    world.trees = [FORM()]
    world.plans = [{"thought": "need to see", "look": True}]
    assert _go(world)[0] is None
    world.plans = [{"thought": "?", "steps": []}]
    assert _go(world)[0] is None


def test_ask_and_fail_are_passed_on(world):
    world.trees = [FORM()]
    world.plans = [{"thought": "pw", "steps": [], "ask": "What is the password?"}]
    assert _go(world)[0].startswith("[NEEDS_USER] What is the password?")
    world.plans = [{"thought": "no", "steps": [], "fail": "There is no such button."}]
    assert "couldn't finish: There is no such button." in _go(world)[0]


def test_do_stops_when_the_user_moves_the_mouse_and_uses_the_tree_first(world, monkeypatch):
    monkeypatch.setattr(sa, "_PYAUTOGUI", True)
    monkeypatch.setattr(sa, "pyautogui", type("P", (), {"FAILSAFE": True})())
    monkeypatch.setattr(sa, "_ax_wanted", lambda: True)
    monkeypatch.setattr(sa, "problem", lambda: "")
    monkeypatch.setattr(sa, "_step_aside", lambda *a: "Notes")
    monkeypatch.setattr(escape_stop, "start", lambda cb: None)
    pos = [(100.0, 100.0)]
    monkeypatch.setattr(sa, "_mouse_pos", lambda: pos[0])
    world.trees = [FORM(), FORM(title="x")]
    seen = []
    world.plans = [{"thought": "a", "steps": [{"action": "press", "id": 1}]}, {"thought": "b", "steps": [{"action": "press", "id": 2}]}]
    real = sa._ax_round

    def spy(*a, **k):
        seen.append(1)
        pos[0] = (400.0, 400.0)                                                  # the user grabs the mouse mid-task
        return real(*a, **k)
    monkeypatch.setattr(sa, "_ax_round", spy)
    out = sa.do("press things", max_steps=5)
    assert out.startswith("You moved the mouse") and len(seen) == 1
    assert not sa._busy.locked()


def test_real_tree_of_a_real_window():
    """Reads this machine's front window when Accessibility is allowed; skipped otherwise."""
    if sys.platform != "darwin" or not ax.trusted():
        pytest.skip("needs macOS and the Accessibility permission")
    s = ax.snapshot()
    assert s.app and (s.error or s.took_ms < 2500)
