"""The screen agent, with the model and the mouse both faked.

What matters: grid coordinates land on the right logical pixel whatever the
capture size, the takeover loop executes what the model decides and stops
where it should (done, ask, irreversible, stop, cap), and nothing that
sends, buys or deletes is clicked without the user having said yes.
"""
import sys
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
        monkeypatch.setattr(sa, "_capture", lambda: (b"img", "image/jpeg", (1280, 800)))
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

    def execute_then_stop(step):
        r = orig(step)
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
