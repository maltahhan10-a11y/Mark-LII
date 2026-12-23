"""Face ID and the lock on a PC: who gets in, and who does not.

The camera, Windows Hello and the lock window are faked. What is checked is
the decision: a photo, a stranger or a failed camera must never open Jarvis.
"""
import random
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core import face_unlock as fu  # noqa: E402
from core import guardian as g  # noqa: E402
from core import telegram  # noqa: E402
from core.win import curtain, system  # noqa: E402


def face(turn=0.0, x=100.0):
    """A YuNet row: box, right eye, left eye, nose. `turn` moves the nose."""
    f = np.zeros(15, dtype=np.float32)
    f[0:4] = x, 100, 100, 100
    f[4:9] = x + 30, 140, x + 70, 140, x + 50 + turn * 40
    return f


def check(direction="left"):
    c = fu.Check(True, random.Random(0))
    c.direction = direction
    return c


def feed(c, *looks):
    for f, s in looks:
        last = c.see(f, s)
    return last


GOOD, BAD = 0.8, 0.1


def test_a_matching_face_that_turns_as_asked_gets_in():
    c = check("left")
    assert feed(c, *[(face(), GOOD)] * fu.AGREEING_FRAMES) == "turn"
    assert feed(c, (face(0.3), None)) == "return"
    assert feed(c, (face(), GOOD), (face(), GOOD)) == "yes"


def test_a_photo_never_turns_so_it_never_gets_in():
    assert feed(check(), *[(face(), GOOD)] * 200) == "turn"


def test_the_wrong_way_starts_again():
    c = check("left")
    feed(c, *[(face(), GOOD)] * fu.AGREEING_FRAMES)
    assert feed(c, (face(-0.3), None)) == "match"


def test_a_stranger_never_matches():
    assert feed(check(), *[(face(), BAD)] * 200) == "match"


def test_somebody_else_turning_does_not_count():
    c = check("left")
    feed(c, *[(face(), GOOD)] * fu.AGREEING_FRAMES)
    assert feed(c, (face(0.3, x=400), None)) == "match"      # jumped across the picture


def test_a_stranger_facing_back_does_not_get_in():
    c = check("left")
    feed(c, *[(face(), GOOD)] * fu.AGREEING_FRAMES, (face(0.3), None))
    assert feed(c, *[(face(), BAD)] * 50) == "return"


def test_the_face_leaving_starts_again():
    c = check()
    feed(c, *[(face(), GOOD)] * fu.AGREEING_FRAMES)
    assert feed(c, (None, None)) == "match"


@pytest.mark.parametrize("mode,hello_face,hello_any,enrolled,expect", [
    ("auto", True, True, True, "hello"), ("auto", False, True, True, "camera"),
    ("auto", False, True, False, "hello"), ("auto", False, False, False, ""),
    ("camera", True, True, True, "camera"), ("camera", True, True, False, ""),
    ("hello", False, True, True, "hello"), ("off", True, True, True, ""),
])
def test_which_check_is_used(monkeypatch, mode, hello_face, hello_any, enrolled, expect):
    monkeypatch.setattr(fu, "_cfg", lambda: {"face_unlock": mode})
    monkeypatch.setattr(fu, "_hello_face", lambda: hello_face)
    monkeypatch.setattr(fu, "_hello_any", lambda: hello_any)
    monkeypatch.setattr(fu, "owner_enrolled", lambda: enrolled)
    assert fu.method() == expect


# ── start-up ────────────────────────────────────────────────────────────────

@pytest.fixture
def pc(monkeypatch):
    from core.win import hello
    did = {"locked": [], "asked": [], "answer": "timeout"}
    monkeypatch.setattr(g, "_WIN", True)
    monkeypatch.setattr(g, "_cfg", lambda: {"guardian_enabled": True})
    monkeypatch.setattr(g, "_push", lambda m: None)
    monkeypatch.setattr(g, "look", lambda: (["stranger"], b"jpeg"))
    monkeypatch.setattr(g, "lock_screen", lambda why="": did["locked"].append(why) or "Locked.")
    monkeypatch.setattr(g, "unlock_screen", lambda who="": "Unlocked.")
    monkeypatch.setattr(g, "escalate", lambda: did["asked"].append("escalated"))
    monkeypatch.setattr(g, "notify_owner", lambda text, image=None: did["asked"].append(text) or True)
    monkeypatch.setattr(g, "wait_for_decision", lambda timeout=None: did["answer"])
    monkeypatch.setattr(g, "_watch_for_owner_face", lambda: None)
    monkeypatch.setattr(fu, "method", lambda: "camera")
    monkeypatch.setattr(hello, "available", lambda: False)
    g.state.locked = g.state.verified = False
    yield did
    g.state.locked = g.state.verified = g.state.checking = False


def _sees(monkeypatch, result):
    monkeypatch.setattr(fu, "authenticate", lambda *a, **k: result)


def test_the_owner_opens_jarvis(pc, monkeypatch):
    _sees(monkeypatch, fu.Result(True, "camera"))
    assert g.startup_check() == "verified" and g.state.verified and not pc["locked"]


def test_anybody_else_locks_it_and_asks_the_phone(pc, monkeypatch):
    _sees(monkeypatch, fu.Result(False, "camera", "no match"))
    assert g.startup_check() == "locked; no answer"
    assert pc["locked"] and "stranger" in pc["asked"][0] and not g.state.verified


def test_a_no_from_the_phone_goes_to_the_real_lock_screen(pc, monkeypatch):
    _sees(monkeypatch, fu.Result(False, "camera", "no match"))
    pc["answer"] = "deny"
    assert g.startup_check() == "denied by owner" and "escalated" in pc["asked"]


def test_an_unplugged_camera_does_not_lock_the_owner_out(pc, monkeypatch):
    _sees(monkeypatch, fu.Result(False, "camera", "camera unavailable"))
    assert g.startup_check() == "camera unavailable"
    assert not pc["locked"] and not g.state.verified


def test_nothing_is_heard_until_the_check_is_over(pc, monkeypatch):
    g.state.checking = True
    assert g.state.held
    _sees(monkeypatch, fu.Result(True, "hello"))
    g.startup_check()
    assert not g.state.checking and not g.state.held


def test_a_real_windows_lock_is_not_opened_from_outside(monkeypatch):
    monkeypatch.setattr(g, "_WIN", True)
    monkeypatch.setattr(system, "is_locked", lambda: True)
    g.state.locked = True
    assert "Sign in at the PC" in g.unlock_screen("owner (phone)") and g.state.locked
    g.state.locked = False


def test_the_keys_that_would_leave_the_lock_are_held():
    TAB, ESC, F4, LWIN = 0x09, 0x1B, 0x73, 0x5B
    assert curtain.blocked_key(LWIN, False, False)
    assert curtain.blocked_key(TAB, True, False) and curtain.blocked_key(F4, True, False)
    assert curtain.blocked_key(ESC, False, True)
    assert not curtain.blocked_key(TAB, False, False) and not curtain.blocked_key(ord("A"), False, False)


# ── the phone ───────────────────────────────────────────────────────────────

def _telegram(monkeypatch, updates):
    monkeypatch.setattr(telegram, "_cfg", lambda: {"telegram_bot_token": "123456:" + "a" * 30, "telegram_chat_id": "7"})
    monkeypatch.setattr(telegram, "_updates", lambda wait=0: updates)
    monkeypatch.setattr(telegram, "_api", lambda *a, **k: {"ok": True})


def test_only_the_owners_chat_can_answer(monkeypatch):
    _telegram(monkeypatch, [{"message": {"chat": {"id": 8}, "date": 1000, "text": "ALLOW"}},
                            {"callback_query": {"id": "1", "from": {"id": 8}, "data": "allow", "message": {"date": 1000}}}])
    assert telegram.reply_since(990) is None


def test_the_owner_answers_with_a_button_or_words(monkeypatch):
    _telegram(monkeypatch, [{"callback_query": {"id": "1", "from": {"id": 7}, "data": "allow", "message": {"date": 1000}}}])
    assert telegram.reply_since(990) == "allow"
    _telegram(monkeypatch, [{"message": {"chat": {"id": 7}, "date": 1000, "text": "deny"}}])
    assert telegram.reply_since(990) == "deny"


def test_an_old_button_does_not_answer_a_new_question(monkeypatch):
    _telegram(monkeypatch, [{"callback_query": {"id": "1", "from": {"id": 7}, "data": "allow", "message": {"date": 100}}}])
    assert telegram.reply_since(990) is None
