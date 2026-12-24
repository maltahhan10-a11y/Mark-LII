"""The screen agent, with the model and the mouse both faked.

What matters: grid coordinates land on the right logical pixel whatever the
capture size, the takeover loop executes what the model decides and stops
where it should (done, ask, irreversible, stop, cap), and nothing that
sends, buys or deletes is clicked without the user having said yes.
"""
import sys
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from actions import screen_agent as sa  # noqa: E402
from actions import computer_control as cc  # noqa: E402


class _Fake:
    """Scripted model replies and a recording mouse/keyboard."""

    def __init__(self, monkeypatch, replies):
        self.replies = list(replies)
        self.prompts = []
        self.did = []
        monkeypatch.setattr(sa, "_capture", lambda sharp=False: (b"img", "image/jpeg", (1280, 800)))
        monkeypatch.setattr(sa, "_screen_size", lambda: (1440, 900))
        monkeypatch.setattr(sa, "_PYAUTOGUI", True)
        monkeypatch.setattr(sa, "STEP_SETTLE_S", 0.0)
        # Screenshots only: these tests are about the grid loop, and the tree path reads whatever app is really in front.
        monkeypatch.setattr(sa, "_ax_wanted", lambda: False)
        monkeypatch.setattr(sa, "problem", lambda: "")
        monkeypatch.setattr(sa, "_step_aside", lambda *_a: "")
        monkeypatch.setattr(sa, "_mouse_pos", lambda: (0.0, 0.0))
        monkeypatch.setattr(sa.escape_stop, "start", lambda _cb: None)

        def ask(task, data, mime, prompt, json_out=False, think=False):
            self.prompts.append(prompt)
            return self.replies.pop(0) if self.replies else '{"action": "fail", "text": "out of script"}'
        monkeypatch.setattr(sa, "_ask", ask)
        # The takeover reads its reply as it is written: a few characters at a time here.
        monkeypatch.setattr(sa, "_stream", lambda task, data, mime, prompt, level: (
            lambda t: (t[i:i + 7] for i in range(0, len(t), 7)))(ask(task, data, mime, prompt)))
        monkeypatch.setattr(sa, "_controls", lambda: self.snap)
        monkeypatch.setattr(sa, "_unreachable", lambda: "")
        monkeypatch.setattr(sa, "_WIN", False)
        monkeypatch.setattr(sa, "pyautogui", types.SimpleNamespace())
        self.snap = None

        monkeypatch.setattr(cc, "_click", lambda x=None, y=None, button="left", clicks=1:
                            self.did.append(("click", x, y, button, clicks)) or "ok")
        monkeypatch.setattr(cc, "_type", lambda t, interval=0.03: self.did.append(("type", t)) or "ok")
        monkeypatch.setattr(cc, "_clipboard_paste", lambda t: self.did.append(("paste", t)) or "ok")
        monkeypatch.setattr(cc, "_hotkey", lambda *k: self.did.append(("hotkey", k)) or "ok")
        monkeypatch.setattr(cc, "_press", lambda k: self.did.append(("press", k)) or "ok")
        monkeypatch.setattr(cc, "_scroll", lambda d="down", a=3: self.did.append(("scroll", d, a)) or "ok")
        monkeypatch.setattr(cc, "_move", lambda x, y, duration=0.3: self.did.append(("move", x, y)) or "ok")
        monkeypatch.setattr(cc, "_drag", lambda *a, **k: self.did.append(("drag", a[:4])) or "ok")
        sa._stop.clear()


def test_grid_points_map_onto_the_logical_screen(monkeypatch):
    monkeypatch.setattr(sa, "_view", None)
    monkeypatch.setattr(sa, "_screen_size", lambda: (1440, 900))
    assert sa.to_screen(0, 0) == (0, 0)
    assert sa.to_screen(500, 500) == (720, 450)
    assert sa.to_screen(1000, 1000) == (1439, 899)
    assert sa.to_screen(-5, 2000) == (0, 899)


def test_a_takeover_runs_the_decided_steps_and_stops_on_done(monkeypatch):
    f = _Fake(monkeypatch, [
        '{"thought": "address bar", "action": "hotkey", "keys": "cmd+l"}',
        '{"thought": "type the url", "action": "type", "text": "example.com"}',
        '{"thought": "go", "action": "press", "key": "return"}',
        '{"thought": "page is open", "action": "done", "text": "Opened example.com."}',
    ])
    out = sa.do("open example.com", max_steps=6)
    assert out.startswith("Done. Opened example.com.")
    assert f.did == [("hotkey", ("command", "l")), ("type", "example.com"), ("press", "enter")]
    # The loop feeds its own history back so the model can see what it did.
    assert "hotkey command+l" in f.prompts[-1]


def test_clicks_land_where_the_grid_says(monkeypatch):
    f = _Fake(monkeypatch, [
        '{"thought": "blue button", "action": "click", "x": 250, "y": 900}',
        '{"thought": "ok", "action": "done", "text": "Clicked."}',
    ])
    sa.do("click the blue button")
    assert f.did == [("click", 360, 810, "left", 1)]


def test_long_or_non_ascii_text_is_pasted_not_typed(monkeypatch):
    f = _Fake(monkeypatch, [
        '{"thought": "field", "action": "type", "text": "Merhaba dünya"}',
        '{"thought": "done", "action": "done", "text": "ok"}',
    ])
    sa.do("say hello")
    assert f.did == [("paste", "Merhaba dünya")]


def test_an_irreversible_click_is_turned_into_a_question(monkeypatch):
    f = _Fake(monkeypatch, [
        '{"thought": "click the Send button to send the email", "action": "click", "x": 500, "y": 500}',
    ])
    out = sa.do("send the email")
    assert out.startswith("[NEEDS_USER]") and "approved=true" in out
    assert f.did == [], "it clicked Send without asking"

    f = _Fake(monkeypatch, [
        '{"thought": "click the Send button to send the email", "action": "click", "x": 500, "y": 500}',
        '{"thought": "sent", "action": "done", "text": "Sent."}',
    ])
    out = sa.do("send the email", allow_irreversible=True)
    assert out.startswith("Done.") and f.did[0][0] == "click"


def test_the_model_can_ask_and_the_loop_hands_back(monkeypatch):
    f = _Fake(monkeypatch, [
        '{"thought": "needs a password", "action": "ask", "text": "What is the Wi-Fi password?"}',
    ])
    out = sa.do("join the wifi")
    assert "[NEEDS_USER] What is the Wi-Fi password?" in out
    assert f.did == []


def test_stop_cuts_the_loop_off(monkeypatch):
    f = _Fake(monkeypatch, [
        '{"thought": "a", "action": "click", "x": 1, "y": 1}',
        '{"thought": "b", "action": "click", "x": 1, "y": 1}',
        '{"thought": "c", "action": "click", "x": 1, "y": 1}',
    ])
    orig = sa._execute

    def execute_then_stop(step, snap=None):
        r = orig(step, snap)
        sa.stop()
        return r
    monkeypatch.setattr(sa, "_execute", execute_then_stop)
    out = sa.do("keep clicking", max_steps=5)
    assert out.startswith("Stopped after 1 step")
    assert len(f.did) == 1


def test_the_step_cap_returns_with_a_recap(monkeypatch):
    f = _Fake(monkeypatch, ['{"thought": "scroll", "action": "scroll", "direction": "down"}'] * 5)
    out = sa.do("scroll forever", max_steps=3)
    assert "3 steps" in out and "continue" in out
    assert len(f.did) == 3


def test_solve_reads_the_answer_and_can_type_it(monkeypatch):
    f = _Fake(monkeypatch, ['{"answer": "42", "explanation": "Six times seven.", "kind": "math"}'])
    out = sa.solve("the maths question", type_answer=True)
    assert out.startswith("Answer: 42.") and "Six times seven" in out
    assert f.did == [("paste", "42")]


def test_read_text_reports_nothing_when_there_is_nothing(monkeypatch):
    _Fake(monkeypatch, ["NO_TEXT"])
    assert "no readable text" in sa.read_text(copy=False)
    _Fake(monkeypatch, ["Hello\nWorld"])
    out = sa.read_text(copy=False)
    assert out.startswith("[SCREEN_TEXT] 2 words") and "Hello\nWorld" in out


def test_identify_suggests_a_search(monkeypatch):
    _Fake(monkeypatch, ['{"name": "Sony WH-1000XM5", "kind": "headphones", '
                        '"details": "noise cancelling; about $350", "confidence": 0.9, '
                        '"search": "Sony WH-1000XM5 price"}'])
    out = sa.identify()
    assert "Sony WH-1000XM5" in out and "web_search" in out


def test_a_box_answer_is_not_read_as_a_point():
    assert sa.point_from("286,14") == (286, 14)
    assert sa.point_from("{box_2d: [18, 252, 28, 281], label: 'Terminal'}") == (266, 23)
    assert sa.point_from('{"x": 40, "y": 60}') == (40, 60)
    assert sa.point_from("NOT_FOUND") is None
    assert sa.point_from("no idea") is None


def test_screen_find_uses_the_grid_too(monkeypatch):
    monkeypatch.setattr(sa, "_capture", lambda: (b"img", "image/jpeg", (1280, 800)))
    monkeypatch.setattr(sa, "_screen_size", lambda: (1440, 900))
    monkeypatch.setattr(sa, "_ask", lambda *a, **k: "500, 1000")
    assert cc._screen_find("the button") == (720, 899)
    monkeypatch.setattr(sa, "_ask", lambda *a, **k: "NOT_FOUND")
    assert cc._screen_find("the button") is None


# ── several steps in one reply ──────────────────────────────────────────────

def _snapshot(*labels):
    from core.ax_tree import Element, Snapshot
    return Snapshot(app="App", window="Window", elements=[
        Element(i, "AXButton", label, 100.0 * i, 50.0, 40.0, 20.0) for i, label in enumerate(labels, 1)])


def test_a_plan_runs_in_one_look(monkeypatch):
    f = _Fake(monkeypatch, [
        '{"thought": "search box", "action": "click", "id": 1}\n'
        '{"thought": "query", "action": "type", "text": "cats {and} \\"dogs\\"", "enter": true}\n',
        '{"thought": "results", "action": "done", "text": "Searched."}',
    ])
    f.snap = _snapshot("Search")
    assert sa.do("search for cats").startswith("Done.")
    assert f.did == [("click", 120, 60, "left", 1), ("type", 'cats {and} "dogs"'), ("press", "enter")]
    assert len(f.prompts) == 2 and "[1] button 'Search'" in f.prompts[0]


def test_steps_start_before_the_reply_ends():
    seen = []

    def slow():
        yield '[{"action": "press", '
        yield '"key": "a"}, '
        seen.append("still writing")
        yield '{"action": "press", "key": "b"}]'
    steps = sa.steps_in(slow())
    assert next(steps)["key"] == "a" and seen == []
    assert next(steps)["key"] == "b"


def test_a_wrapped_plan_is_unwrapped():
    text = '```json\n{"actions": [{"action": "press", "key": "a"}, {"action": "done"}]}\n```'
    assert [s["action"] for s in sa.steps_in([text])] == ["press", "done"]


def test_done_in_the_same_breath_is_checked_first(monkeypatch):
    f = _Fake(monkeypatch, [
        '{"thought": "save", "action": "hotkey", "keys": "ctrl+s"}{"action": "done", "text": "Saved."}',
        '{"thought": "a dialog is open", "action": "press", "key": "enter"}',
        '{"thought": "saved", "action": "done", "text": "Saved for real."}',
    ])
    assert sa.do("save it") == "Done. Saved for real."
    assert len(f.did) == 2


def test_the_label_on_the_button_counts_not_only_the_thought(monkeypatch):
    f = _Fake(monkeypatch, ['{"thought": "carry on", "action": "click", "id": 2}'])
    f.snap = _snapshot("Cancel", "Delete everything")
    out = sa.do("tidy up")
    assert out.startswith("[NEEDS_USER]") and "Delete everything" in out and f.did == []


def test_a_plan_is_dropped_when_the_screen_changes_under_it(monkeypatch):
    f = _Fake(monkeypatch, [
        '{"action": "click", "x": 1, "y": 1}{"action": "click", "x": 500, "y": 500}',
        '{"action": "done", "text": "ok"}',
    ])
    import numpy as np
    monkeypatch.setattr(sa, "STEP_SETTLE_S", 0.1)
    monkeypatch.setattr(sa, "_thumb", lambda: np.full((9, 9), 200 if f.did else 0, np.uint8))
    assert sa.do("x").startswith("Done.")
    assert len(f.did) == 1 and "plan was dropped" in f.prompts[1]


def test_two_steps_without_effect_bring_in_the_stronger_model(monkeypatch):
    f = _Fake(monkeypatch, ['{"action": "click", "x": 1, "y": 1}'] * 2 + ['{"action": "done", "text": "ok"}'])
    import numpy as np
    used, inner = [], sa._stream
    monkeypatch.setattr(sa, "_stream", lambda task, *a: used.append(task) or inner(task, *a))
    monkeypatch.setattr(sa, "STEP_SETTLE_S", 0.06)
    monkeypatch.setattr(sa, "_thumb", lambda: np.zeros((9, 9), np.uint8))
    sa.do("x")
    assert used == ["operate", "operate", "operate_hard"] and "nothing on screen changed" in f.prompts[-1]


def test_points_follow_the_watched_monitor(monkeypatch):
    monkeypatch.setattr(sa, "_view", (-1920, 200, 1920, 1080))
    assert sa.to_screen(0, 0) == (-1920, 200)
    assert sa.to_screen(500, 500) == (-960, 740)


# ── fast paths and what must not be mistaken ────────────────────────────────

import pytest  # noqa: E402


@pytest.mark.parametrize("said,ident", [
    ("click Save", 1), ("please click the Save button.", 1), ("press 'Save as'", 2), ("tap on Find", 3),
    ("click the blue Save button", None), ("click Save and close it", None), ("click Open", None), ("save", None)])
def test_a_control_named_outright_needs_no_model(said, ident):
    snap = _snapshot("&Save", "Save as...", "Find Ctrl+F", "Open", "Open")
    step = sa._named(said, snap)
    assert (step["id"] if step else None) == ident


def test_a_named_click_goes_straight_through(monkeypatch):
    f = _Fake(monkeypatch, [])
    f.snap = _snapshot("Cancel", "Next")
    assert sa.do("click Next") == "Done. Clicked 'Next'."
    assert f.prompts == [] and f.did == [("click", 220, 60, "left", 1)]


def test_a_named_delete_still_asks(monkeypatch):
    f = _Fake(monkeypatch, ['{"thought": "press Delete", "action": "click", "id": 1}'])
    f.snap = _snapshot("Delete")
    assert sa.do("click Delete").startswith("[NEEDS_USER]") and f.did == []


def test_signing_in_is_not_signing(monkeypatch):
    assert not sa._IRREVERSIBLE.search("press 'Sign in'") and sa._IRREVERSIBLE.search("sign the contract")


def test_spelled_out_requests(monkeypatch):
    monkeypatch.setattr(sa, "_WIN", True)
    assert sa._spelled("press ctrl+s")["keys"] == "ctrl+s" and sa._spelled("press enter")["keys"] == "enter"
    assert sa._spelled("press stop") is None and sa._spelled("press save") is None
    assert sa._spelled("scroll down a lot") == {"action": "scroll", "direction": "down", "amount": 12}
    assert sa._spelled('type "hello there"')["text"] == "hello there"


def test_a_video_does_not_hold_up_the_next_step(monkeypatch):
    import numpy as np
    import time
    n = [0]

    def screen():
        n[0] += 1
        px = np.zeros((40, 40), np.uint8)
        px[:10, :10] = n[0] * 40 % 256              # plays all the time
        px[30, 5:35] = 255 if n[0] > 4 else 0       # what the step did
        return px
    monkeypatch.setattr(sa, "_thumb", screen)
    sa._stop.clear()
    busy = sa._busy_parts(screen(), screen())
    assert busy[:10, :10].all() and not busy[20:].any()
    t = time.monotonic()
    assert sa._settle(screen(), busy) and time.monotonic() - t < 0.4


def test_a_menu_over_the_target_drops_the_click(monkeypatch):
    import numpy as np
    monkeypatch.setattr(sa, "_view", (0, 0, 800, 800))
    a, b = np.zeros((100, 100), np.uint8), np.zeros((100, 100), np.uint8)
    b[45:55, 40:60] = 200
    assert sa._covered(a, b, {"x": 500, "y": 500}, None)
    assert not sa._covered(a, b, {"x": 100, "y": 100}, None)


def test_long_pages_list_what_the_goal_names():
    snap = _snapshot(*[f"Item {i}" for i in range(200)], "Refund policy")
    text = snap.describe(limit=50, goal="open the refund page")
    assert "Refund policy" in text and "151 more" in text


def test_a_silent_model_gets_company(monkeypatch):
    import time
    from core import models
    monkeypatch.setattr(models, "_routes", lambda task, api_key="": [("slow", "k", 1), ("quick", "k", 1)])

    def walk(task, routes, *a):
        if routes[0][0] == "slow":
            time.sleep(1.0)
        yield routes[0][0]
        yield "!"
    monkeypatch.setattr(models, "_walk", walk)
    t = time.monotonic()
    assert "".join(models.stream("operate", [], hedge=0.05)) == "quick!" and time.monotonic() - t < 0.6
    assert "".join(models.stream("operate", [], hedge=5)) == "slow!"
