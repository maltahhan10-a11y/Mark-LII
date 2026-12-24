"""The local voice loop with fake ears, voice and tools: nothing is recorded, played or opened."""
import asyncio
import threading
import time

import numpy as np
import pytest

from core.commands import log, router
from core.voice import ears, phrases, session, turn

W = ears.WINDOW


@pytest.fixture(autouse=True)
def _apps_here(monkeypatch):
    """"Open notes" is a command only where there is something called Notes to open."""
    from core.fast import apps
    monkeypatch.setattr(apps, "installed", lambda refresh=False: {"notes": "/Applications/Notes.app", "safari": "/Applications/Safari.app"})


def _run(e, pattern):
    """pattern: seconds of voice (positive) and quiet (negative)."""
    t = 0.0
    for s in pattern:
        for _ in range(int(abs(s) * ears.RATE / W)):
            e._vad = lambda x, v=s > 0: v
            e.step(np.full(W, 900 if s > 0 else 1, np.int16), t)
            t += W / ears.RATE


def _ears(text="Open notes.", done=0.9, got=None, **kw):
    return ears.Ears(got.append, hear=lambda a: (text, .95), quick=lambda a: (text, .95), vad=lambda x: False,
                     turn=lambda a: done, check=type("C", (), {"likeness": lambda s, x: .9})(), **kw)


def test_first_word_is_kept_and_the_end_is_quick():
    got = []
    e = _ears(got=got)
    _run(e, (-1.0, 0.8, -0.3))
    assert got[0].text == "Open notes."
    assert got[0].seconds > 0.8 + ears.PRE_ROLL_S - 0.1       # what came before the detector fired is in there


def test_a_dangling_sentence_waits():
    got = []
    e = _ears("Remind me to", got=got)
    _run(e, (-.5, .8, -1.0))
    assert got == []
    _run(e, (-.6,))
    assert len(got) == 1


def test_a_whole_sentence_with_an_odd_ending_waits_half_a_second():
    got = []
    e = _ears("How many are there?", done=.1, got=got)
    _run(e, (-.5, .8, -.3))
    assert got == []
    _run(e, (-.35,))
    assert len(got) == 1


@pytest.mark.parametrize("said, wait", [("open my gym note", .4), ("add milk to my groceries note", 1.4)])
def test_a_plain_request_without_a_full_stop_is_not_held_up(said, wait):
    got = []
    e = _ears(said, done=.1, got=got)
    _run(e, (-.5, .8, -.3))
    assert got == []
    _run(e, (-wait,))
    assert len(got) == 1


def test_clicks_are_ignored():
    got = []
    e = _ears(got=got)
    _run(e, (-.5, .05, -2))
    assert got == []


def test_turn_features_shape():
    f = turn.features(np.random.default_rng(1).normal(0, .1, 16000).astype(np.float32))
    assert f.shape == (80, 800) and f.dtype == np.float32


def test_sounds_are_short_and_quiet():
    for n in ("done", "fail", "listen", "thinking"):
        x = np.frombuffer(phrases.sound(n), np.int16)
        assert 0 < len(x) / phrases.RATE < .6 and np.abs(x).max() < 12000


class _Host:
    def __init__(self):
        self.ran, self.talking = [], False

    def run_tool(self, t, a):
        self.ran.append((t, a)); return "Done."
    declarations = lambda self: []
    see = lambda self, *a: "A desk."
    partial = lambda self, t: None
    progress = lambda self, t, s: None
    speaking = lambda self: self.talking


@pytest.fixture
def talk(monkeypatch, tmp_path):
    monkeypatch.setattr(log, "FILE", tmp_path / "c.jsonl")
    monkeypatch.setattr(session.LocalSession, "_warm", lambda self: None)
    monkeypatch.setattr(ears.Ears, "start", lambda self: None)
    monkeypatch.setattr(session.Voice, "say", lambda self, t, turn: (turn == self.turn and (self._emit(session._reply(data=b"\0\0")),
                        self._emit(session._content(output_transcription=t)))) or turn == self.turn)
    monkeypatch.setattr(router.answer, "question", lambda said, turns, long=False: iter(["It is."]))
    host = _Host()

    async def go(said, after=.3, cfg=None, mine=.9):
        async with session.LocalSession(host, cfg or {}) as s:
            s.ears._check = type("C", (), {"enrolled": True, "print": type("P", (), {"close_threshold": .5})})()
            for text in said:
                s._heard(ears.Heard(text, .9, time.monotonic(), time.monotonic(), 1.0, mine))
                await asyncio.sleep(after)
            out = []
            while not s._out.empty():
                out.append(s._out.get_nowait())
            return out
    host.talk = lambda *a, **k: asyncio.run(go(*a, **k))
    return host


def test_he_acts_only_when_spoken_to(talk):
    talk.talk(["Mute.", "Jarvis, mute.", "Louder."])
    assert [a["action"] for _, a in talk.ran] == ["mute", "volume_up"]


def test_another_voice_is_ignored(talk):
    assert talk.talk(["Jarvis, mute."], mine=.1) == [] and talk.ran == []


def test_replies_look_like_a_live_session(talk):
    out = talk.talk(["Jarvis, is a tomato a fruit?"])
    assert out[0].server_content.input_transcription.text.startswith("Jarvis")
    assert any(r.data for r in out) and out[-1].server_content.turn_complete
    assert all(hasattr(r, "tool_call") and hasattr(r, "session_resumption_update") for r in out)


def test_he_does_not_answer_himself_and_can_be_interrupted(talk):
    async def go():
        async with session.LocalSession(talk, {}) as s:
            s.voice.recent = "The fastest route takes twenty two minutes."
            talk.talking = True
            t = s.voice.turn
            s._partial("route takes twenty two")
            assert s.voice.turn == t
            s._partial("uh")
            assert s.voice.turn == t
            s._partial("no wait")
            assert s.voice.turn == t + 1
            s._partial("stop")
            assert s.voice.turn == t + 2
    asyncio.run(go())


def test_a_yes_reaches_a_job_that_is_waiting(talk):
    r = router.Router(lambda t, a: "Done.")
    got = []
    t = threading.Thread(target=lambda: got.append(r.ask_yes("Send it?")))
    t.start()
    while not r.waiting:
        time.sleep(.01)
    r.handle("yes")
    t.join(2)
    assert got == [True]
