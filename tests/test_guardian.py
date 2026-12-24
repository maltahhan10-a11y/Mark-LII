"""The guardian: start-up face scan, lock, ask the phone, unlock on a yes.

The camera, the screen lock, iMessage and the Keychain are all faked; what
is checked is the decision logic -- who counts as the owner, what happens
when they are not seen, and that nothing unlocks without the owner saying
so from their phone.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core import guardian as g  # noqa: E402
from actions import guardian_control as gc  # noqa: E402


class _World:
    def __init__(self, monkeypatch, sees, replies=(), cfg=None):
        self.sees = list(sees)             # what each look() returns, in order
        self.replies = list(replies)       # what the owner texts back, in order
        self.locked = []
        self.unlocked = []
        self.messages = []
        cfg = {"owner_name": "Mohammad Altahhan", "owner_phone": "+10000000000",
               "guardian_enabled": True, **(cfg or {})}
        monkeypatch.setattr(g, "_WIN", False)     # the PC's own path is in test_guardian_windows.py
        monkeypatch.setattr(g, "_cfg", lambda: cfg)
        monkeypatch.setattr(g, "owner_faces", lambda: ["Muhammad"])
        monkeypatch.setattr(g, "look", lambda: (self.sees.pop(0) if self.sees else [], None))
        monkeypatch.setattr(g, "SCAN_EVERY", 0.0)
        monkeypatch.setattr(g, "REPLY_POLL", 0.0)
        monkeypatch.setattr(g, "lock_screen", lambda reason="": self.locked.append(reason) or "Locked.")
        monkeypatch.setattr(g, "unlock_screen", lambda who="": self.unlocked.append(who) or "Unlocked.")
        monkeypatch.setattr(g, "notify_owner", lambda text, image=None: self.messages.append(text) or True)
        monkeypatch.setattr(g, "_owner_reply_since", lambda t0: self.replies.pop(0) if self.replies else None)
        monkeypatch.setattr(g, "_push", lambda msg: None)
        monkeypatch.setattr(g, "screen_is_locked", lambda: None)
        monkeypatch.setattr(g, "_owner_in_view", lambda: False)
        monkeypatch.setattr(g, "_watch_for_owner_face", lambda: None)
        g.state.locked = False
        g.state.verified = False


def test_owner_present_matches_enrolled_owner_faces(monkeypatch):
    monkeypatch.setattr(g, "owner_faces", lambda: ["Muhammad"])
    assert g.owner_present(["muhammad"])
    assert g.owner_present(["stranger", "Muhammad"])
    assert not g.owner_present(["stranger"])
    assert not g.owner_present([])


def test_the_owner_face_is_found_by_loose_name_match(monkeypatch):
    monkeypatch.setattr(g, "_cfg", lambda: {"owner_name": "Mohammad Altahhan"})
    import actions.face_id as fid
    monkeypatch.setattr(fid, "_load_faces", lambda: {"Muhammad": [], "Sarah": []})
    assert g.owner_faces() == ["Muhammad"]
    monkeypatch.setattr(g, "_cfg", lambda: {"owner_name": "Mohammad", "owner_faces": ["Mo", "Moe"]})
    assert g.owner_faces() == ["Mo", "Moe"]


def test_seeing_the_owner_at_start_up_changes_nothing(monkeypatch):
    w = _World(monkeypatch, sees=[["stranger"], ["Muhammad"]])
    out = g.startup_check(scan_seconds=5)
    assert out == "verified" and g.state.verified
    assert w.locked == [] and w.messages == []


def test_not_seeing_the_owner_locks_and_asks_the_phone(monkeypatch):
    w = _World(monkeypatch, sees=[["stranger"]], replies=["ALLOW"])
    g.state.locked = True     # lock_screen is faked; mirror what it would set
    out = g.startup_check(scan_seconds=0.01)
    assert out == "allowed by owner"
    assert len(w.locked) == 1 and "stranger" in w.locked[0]
    assert "saw stranger" in w.messages[0] and "ALLOW" in w.messages[0]
    assert w.unlocked == ["owner (phone)"]


def test_a_deny_from_the_phone_keeps_it_locked(monkeypatch):
    w = _World(monkeypatch, sees=[[]], replies=["no, keep it locked"])
    g.state.locked = True
    out = g.startup_check(scan_seconds=0.01)
    assert out == "denied by owner"
    assert w.unlocked == []
    assert "nobody" in w.messages[0]


def test_no_answer_stays_locked(monkeypatch):
    w = _World(monkeypatch, sees=[["stranger"]])
    g.state.locked = True
    monkeypatch.setattr(g, "REPLY_TIMEOUT", 0.0)
    assert g.startup_check(scan_seconds=0.01) == "locked; no answer"
    assert w.unlocked == []


def test_an_ambiguous_reply_is_not_an_allow(monkeypatch):
    _World(monkeypatch, sees=[], replies=["yes but no don't"])
    g.state.locked = True
    monkeypatch.setattr(g, "REPLY_TIMEOUT", 0.0)
    assert g.wait_for_decision(timeout=0.0) == "timeout"


def test_disabled_guardian_does_nothing(monkeypatch):
    w = _World(monkeypatch, sees=[["stranger"]], cfg={"guardian_enabled": False})
    assert g.startup_check() == "guardian disabled"
    assert w.locked == []


def test_unlock_without_a_stored_password_explains_how(monkeypatch):
    monkeypatch.setattr(g, "_WIN", False)
    monkeypatch.setattr(g, "keychain_password", lambda: "")
    out = g.unlock_screen()
    assert "security add-generic-password" in out


def test_the_spoken_tool_only_unlocks_a_locked_mac(monkeypatch):
    calls = []
    monkeypatch.setattr(g, "unlock_screen", lambda who="": calls.append(who) or "Unlocked.")
    g.state.locked = False
    assert gc.guardian_control({"action": "unlock"}) == f"The {g.MACHINE} isn't locked."
    assert calls == []
    g.state.locked = True
    assert gc.guardian_control({"action": "unlock"}, source="phone") == "Unlocked."
    assert calls == ["owner (phone)"]
    g.state.locked = False


def test_a_dead_camera_never_locks_the_owner_out(monkeypatch):
    w = _World(monkeypatch, sees=[])
    def boom():
        raise RuntimeError("camera unavailable")
    monkeypatch.setattr(g, "look", boom)
    assert g.startup_check(scan_seconds=0.01) == "camera unavailable"
    assert w.locked == [] and w.messages == []


def test_lock_screen_holds_jarvis_even_when_the_screen_will_not_lock(monkeypatch):
    monkeypatch.setattr(g, "_try_lock", lambda: False)
    monkeypatch.setattr(g, "_push", lambda msg: None)
    out = g.lock_screen("test")
    assert g.state.locked and "holding" in out
    g.state.locked = False


def test_a_keyboard_unlock_clears_the_guardian(monkeypatch):
    import time as _t
    monkeypatch.setattr(g, "_WIN", False)
    monkeypatch.setattr(sys, "platform", "darwin")   # only a Mac is asked to lock here
    monkeypatch.setattr(g, "_try_lock", lambda: True)
    monkeypatch.setattr(g, "_push", lambda msg: None)
    answers = iter([True, False])
    monkeypatch.setattr(g, "screen_is_locked", lambda: next(answers, False))
    monkeypatch.setattr(_t, "sleep", lambda s: None)
    g.lock_screen("test")
    deadline = _t.monotonic() + 3
    while g.state.locked and _t.monotonic() < deadline:
        pass
    assert not g.state.locked and g.state.verified


def test_the_owner_turning_up_at_the_camera_counts_as_allow(monkeypatch):
    w = _World(monkeypatch, sees=[["stranger"]])
    g.state.locked = True
    monkeypatch.setattr(g, "_owner_in_view", lambda: True)
    assert g.startup_check(scan_seconds=0.01) == "allowed by owner"
    assert w.unlocked == ["owner (phone)"]


def test_owner_reply_ignores_our_own_echo(monkeypatch):
    """Messaging your own number echoes the prompt back as an incoming
    message; it must never count as the owner's answer."""
    import time
    from core import guardian as g
    from actions import imessage
    sent = "Someone is at the Mac. Reply ALLOW to let them in, or DENY to keep it locked."
    with g._lock:
        g.state.sent_texts = [sent.lower()]
    stamp = time.strftime("%Y-%m-%d %H:%M:%S")
    monkeypatch.setattr(g, "owner_phone", lambda: "+10000000000")
    monkeypatch.setattr(imessage, "_get_latest_from", lambda c: f"[{stamp}] {sent}")
    assert g._owner_reply_since(time.time() - 60) is None
    monkeypatch.setattr(imessage, "_get_latest_from", lambda c: f"[{stamp}] allow")
    assert g._owner_reply_since(time.time() - 60) == "allow"
    monkeypatch.setattr(imessage, "_get_latest_from", lambda c: f"[{stamp}] allow or deny?")
    assert g._owner_reply_since(time.time() - 60) is None


# ── teaching it the owner's face the first time ─────────────────────────────

def _camera_with_a_face(monkeypatch, cfg, saved):
    import types
    from actions import face_id as fid
    from core import face_unlock
    monkeypatch.setattr(g, "_WIN", False)
    monkeypatch.setattr(g, "_cfg", lambda: cfg)
    monkeypatch.setattr(fid, "_load", lambda: (object(), None))
    monkeypatch.setattr(fid, "_load_faces", lambda: dict(saved))
    monkeypatch.setattr(fid, "_save_faces", lambda people: (saved.clear(), saved.update(people)))
    monkeypatch.setattr(fid, "_detect", lambda e, f: ["face"])
    monkeypatch.setattr(fid, "_embed", lambda e, f, face: types.SimpleNamespace(flatten=lambda: types.SimpleNamespace(tolist=lambda: [0.1])))
    monkeypatch.setattr(face_unlock, "frames", lambda until: iter(["frame"]))
    monkeypatch.setattr(g, "_remember_owner", lambda name: cfg.update(owner_name=name))


def test_a_new_owner_needs_no_config_file(monkeypatch):
    cfg, saved = {}, {}
    _camera_with_a_face(monkeypatch, cfg, saved)
    assert "as Ada" in g.learn_owner(name="Ada")
    assert cfg["owner_name"] == "Ada" and list(saved) == ["Ada"]

    cfg.clear(); saved.clear()
    monkeypatch.setattr(g, "_account_name", lambda: "Ada Lovelace")
    g.learn_owner()
    assert cfg["owner_name"] == "Ada Lovelace"


def test_a_name_never_replaces_the_owner(monkeypatch):
    cfg, saved = {"owner_name": "Ada"}, {}
    _camera_with_a_face(monkeypatch, cfg, saved)
    g.learn_owner(name="Mallory")
    assert cfg["owner_name"] == "Ada" and list(saved) == ["Ada"]


def test_a_failed_look_names_nobody(monkeypatch):
    from actions import face_id as fid
    cfg, saved = {}, {}
    _camera_with_a_face(monkeypatch, cfg, saved)
    monkeypatch.setattr(fid, "_detect", lambda e, f: [])
    assert "never got a clear look" in g.learn_owner(name="Ada")
    assert not cfg and not saved


def test_remembering_the_owner_keeps_every_other_setting(monkeypatch, tmp_path):
    import json
    path = tmp_path / "config" / "api_keys.json"
    monkeypatch.setattr(g, "CONFIG_PATH", path)
    g._remember_owner("Ada")
    assert json.loads(path.read_text("utf-8")) == {"owner_name": "Ada"}
    path.write_text('{"gemini_api_key": "k", "theme": "dark"}', "utf-8")
    g._remember_owner("Ada")
    assert json.loads(path.read_text("utf-8")) == {"gemini_api_key": "k", "theme": "dark", "owner_name": "Ada"}
    path.write_text("{half", "utf-8")
    g._remember_owner("Ada")
    assert path.read_text("utf-8") == "{half"
