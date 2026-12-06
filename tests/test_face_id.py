"""Faces: local recognition, owner-only web lookup, no age/gender guessing."""
import pytest

import actions.face_id as fid


@pytest.fixture
def seen(monkeypatch):
    """Fake camera: `seen.set(who, owner)` decides who the nearest face is."""
    class S:
        web_calls = []

        def set(self, who, owner):
            monkeypatch.setattr(fid, "_look", lambda n=3: ("engine", ["frame"], [{"face": [0, 0, 9, 9], "frame": "f"}]))
            monkeypatch.setattr(fid, "_nearest", lambda e, g: (g[0], "emb", who, 0.9))
            monkeypatch.setattr(fid, "_is_owner", lambda e, emb, w: owner)
    s = S()
    monkeypatch.setattr(fid, "_annotate", lambda *a: None)
    monkeypatch.setattr(fid, "_web_profile", lambda name, known: s.web_calls.append(name) or s.reply)
    s.reply = {}
    fid._pending = None
    return s


def test_estimator_is_gone():
    assert set(fid.MODELS) == {"yunet.onnx", "sface.onnx"}
    for gone in ("guess_age", "_attributes_over", "AGE_BUCKETS"):
        assert not hasattr(fid, gone)


def test_lookup_refuses_anyone_but_the_owner(seen):
    seen.set("Sarah", owner=False)
    out = fid.lookup_me()
    assert "only run web lookups for the owner" in out
    assert seen.web_calls == []


def test_lookup_refuses_strangers(seen):
    seen.set(None, owner=False)
    assert "only run web lookups for the owner" in fid.lookup_me()
    assert seen.web_calls == []


def test_owner_lookup_searches_by_saved_name_and_offers_new_facts(seen, monkeypatch):
    seen.set("Muhammad", owner=True)
    monkeypatch.setattr(fid, "_owner_label", lambda: "Mohammad Altahhan")
    import actions.people as people
    monkeypatch.setattr(people, "facts_for", lambda name: {"school": "Dubai College"})
    seen.reply = {"found": True, "summary": "You're a student in Dubai.",
                  "facts": {"school": "Dubai College", "country": "UAE"}, "confidence": 0.8}
    out = fid.lookup_me()
    assert seen.web_calls == ["Mohammad Altahhan"]
    assert "[ASK_USER]" in out and "country UAE" in out
    assert fid._pending == {"name": "Mohammad Altahhan", "facts": {"country": "UAE"}}


def test_nothing_is_saved_until_asked(seen, monkeypatch):
    saved = []
    import memory.memory_manager as mm
    monkeypatch.setattr(mm, "update_memory", lambda d: saved.append(d))
    assert "nothing waiting" in fid.save_lookup()
    fid._pending = {"name": "Mohammad Altahhan", "facts": {"country": "UAE"}}
    assert "Saved 1 detail" in fid.save_lookup()
    assert saved == [{"people": {"mohammad_country": {"value": "UAE"}}}]
    assert fid._pending is None


def test_whoami_for_a_stranger_does_not_guess(seen):
    seen.set(None, owner=False)
    out = fid.whoami()
    assert "don't recognise you" in out


def test_scan_names_only_enrolled_people(monkeypatch):
    monkeypatch.setattr(fid, "_look", lambda n=3: ("engine", ["frame"], [
        {"face": [0, 0, 20, 20], "frame": "a"}, {"face": [0, 0, 9, 9], "frame": "b"}]))
    monkeypatch.setattr(fid, "_embed", lambda e, f, face: f)
    monkeypatch.setattr(fid, "_identify", lambda e, emb: ("Sarah", 0.9) if emb == "a" else (None, 0.1))
    monkeypatch.setattr(fid, "_profile", lambda name: (name, "", []))
    monkeypatch.setattr(fid, "_annotate", lambda *a: None)
    out = fid.scan()
    assert out.startswith("2 faces") and "Sarah" in out and "someone I don't know" in out
