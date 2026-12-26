"""Three voices, each with a job: who says what, when, and that it is said once."""
import asyncio
from types import SimpleNamespace as NS

import numpy as np
import pytest

from actions import system_monitor as sm
from core import crew, voices


@pytest.fixture
def heard(monkeypatch):
    """A crew that may speak, and what it said: (who, words)."""
    out = []
    c = crew.CREW
    monkeypatch.setattr(crew, "sound", lambda who, text: b"\1\0" * 2400)
    monkeypatch.setattr(c, "_last", {})
    monkeypatch.setattr(c, "on", True)
    monkeypatch.setattr(c, "may", lambda: True)
    monkeypatch.setattr(c, "play", lambda pcm, who, words: out.append((who, words, pcm)))
    return out


def test_every_line_has_one_owner_and_is_short_enough_to_say():
    assert not set(crew.EDITH) & set(crew.ULTRON)
    for who, text in crew.script():
        assert 3 < len(text) < 110 and text[-1] in ".?" and not any(c.isdigit() for c in text) and "—" not in text, text
    assert {crew.WHO[k] for k in sm.RULES} == {"edith"} and {crew.WHO[r.clear] for r in sm.RULES.values() if r.clear} == {"edith"}


def test_the_recordings_there_are_fit_their_lines():
    """The lines are recorded once the voices are settled. Until then the chosen voice passes the news on."""
    script = list(crew.script())
    made = {crew.file_of(w, t) for w, t in script}
    assert not [f.name for f in crew.FOLDER.glob("*.z") if f not in made]          # none left over from an old line
    for who, text in script:
        pcm = crew.sound(who, text)
        if pcm is not None:
            s = len(pcm) / 2 / crew.RATE
            assert .5 < s < 12 and s > len(text) / 32, (text, s)


def test_packed_sound_comes_back_exactly():
    x = np.random.default_rng(1).integers(-32768, 32767, 5000, dtype=np.int16)
    assert crew.unpack(crew.pack(x)) == x.tobytes()


def test_a_line_is_not_said_twice_running(heard):
    said = [crew.say("ram.high") for _ in range(12)]
    assert all(a != b for a, b in zip(said, said[1:])) and {h[0] for h in heard} == {"edith"}


def test_it_keeps_quiet_when_it_must(heard, monkeypatch):
    monkeypatch.setattr(crew.CREW, "may", lambda: False)
    assert crew.say("ram.high") == "" and not heard
    monkeypatch.setattr(crew.CREW, "may", lambda: True)
    monkeypatch.setattr(crew.CREW, "on", False)
    assert crew.say("ram.high") == "" and not heard
    monkeypatch.setattr(crew.CREW, "on", True)
    monkeypatch.setattr(crew, "sound", lambda who, text: None)
    assert crew.say("ram.high") == "" and not heard
    assert crew.say("no.such.line") == ""


# ── EDITH's watch ────────────────────────────────────────────────────────────

class Machine:
    def __init__(self, **now):
        self.t, self.now = 1000.0, {"cpu": 10, "ram": 50, "cpu_temp": -1, "disk_used": 40, "gpu": 5, "gpu_temp": 40, "vram": 20, **now}
        self.m = sm.SystemMonitor(read=lambda: dict(self.now), who=lambda by: ("chrome.exe", "6.2 GB"), clock=lambda: self.t)

    def run(self, looks, **now):
        self.now.update(now)
        out = []
        for _ in range(looks):
            self.t += 10
            out += [n.key for n in self.m.look()]
        return out


def test_a_calm_machine_says_nothing():
    assert Machine().run(500) == []


def test_full_memory_is_mentioned_once_and_again_when_it_is_over():
    m = Machine()
    assert m.run(60, ram=93) == ["ram.high"]
    assert m.run(5, ram=86) == []                         # hovering under the line is not over
    assert m.run(5, ram=92) == []
    assert m.run(5, ram=60) == ["ram.clear"]
    assert m.run(5, ram=93) == ["ram.high"]


def test_it_gets_worse_and_that_is_said_too():
    m = Machine()
    assert m.run(5, ram=92) == ["ram.high"]
    assert m.run(5, ram=98) == ["ram.critical"]
    assert m.run(3, ram=90) == []
    assert m.run(3, ram=50) == ["ram.clear"]


def test_a_spike_is_not_news():
    m = Machine()
    for _ in range(20):
        assert m.run(2, cpu=100) == [] and m.run(1, cpu=20) == []


def test_a_game_that_uses_the_whole_card_is_mentioned_once_in_an_evening():
    m = Machine()
    assert m.run(6 * 60 * 4, gpu=99) == ["gpu.high"]
    assert m.run(5, gpu_temp=86) == ["gpu.hot"]


def test_who_is_behind_it():
    m = Machine(ram=93)
    m.m.look()
    n = m.m.look()[0]
    assert n.who == "who.chrome" and "chrome, 6.2 GB" in n.body and n.key == "ram.high"
    assert crew.culprit("Code.exe") == "who.code" and crew.culprit("System") == "who.windows" and crew.culprit("strange.exe") == ""
    assert all(crew.culprit(s[0]) in crew.EDITH for _k, s in crew.APPS)


def test_the_readings_of_this_very_machine():
    r = sm.readings()
    assert 0 <= r["cpu"] <= 100 and 0 < r["ram"] <= 100 and 0 <= r["disk_used"] <= 100
    s = sm.get_system_status()
    assert s["disk_free_gb"] > 0 and "gpu_percent" in s
    name, much = sm.top("ram")
    assert name and much.endswith("GB")


def test_the_board_reads_the_numbers():
    keys = crew.board({"cpu_percent": 43.2, "ram_percent": 61, "gpu_percent": 3, "gpu_temp_c": 47})
    assert keys == ["board.open", "cpu.45", "ram.60", "gpu.5", "temp.45", "board.good"]
    assert crew.board({"cpu_percent": 12, "ram_percent": 95, "gpu_percent": None})[-1] == "board.bad"
    assert crew.board({"cpu_percent": 80, "ram_percent": 40, "gpu_percent": 90})[-1] == "board.busy"
    for c in range(0, 101, 7):
        for h in (0, 20, 61, 99):
            assert all(k in crew.EDITH for k in crew.board({"cpu_percent": c, "ram_percent": c, "gpu_percent": c, "gpu_temp_c": h}))


# ── ULTRON's controls ────────────────────────────────────────────────────────

def test_long_exact_work_is_taken_and_handed_back_by_ultron(heard):
    import time
    out = crew.precisely(lambda: time.sleep(.15) or "Done. Saved the file.", after=.05)
    assert [h[0] for h in heard] == ["ultron", "ultron"]
    assert heard[0][1] in crew.ULTRON["control.start"] and heard[1][1] in crew.ULTRON["control.done"]
    assert out.startswith(crew.SPOKEN) and "Saved the file" in out


@pytest.mark.parametrize("result,lines", [("[NEEDS_USER] Send it?", 1), ("You moved the mouse, so I've stopped and handed it back.", 1),
                                          ("I couldn't finish: no such button.", 2)])
def test_a_question_or_a_failure_is_still_told(heard, result, lines):
    import time
    assert crew.precisely(lambda: time.sleep(.15) or result, after=.05) == result
    assert len(heard) == lines and (lines == 1 or heard[1][1] in crew.ULTRON["control.failed"])


def test_a_quick_click_needs_no_speech(heard):
    assert crew.precisely(lambda: "Done. Clicked it.", after=5) == "Done. Clicked it." and not heard


def test_what_was_said_is_not_said_again():
    from core.commands import registry, router
    r = router.Router(lambda t, a: "", [], lambda *_a: None)
    s = registry.get("system_report")
    out = r._result(s, {}, "how's my pc doing", "direct", crew.answered("Clean across the board."))
    assert out.say is None and out.ok and not out.sound


def test_asking_how_the_pc_is_doing_reaches_edith():
    from core.commands import direct
    m = direct.match("how's my pc doing")
    assert m is not None and m.skill == "system_report"


# ── on its way to the speaker ────────────────────────────────────────────────

def test_a_line_is_shaped_as_its_owner_and_the_chosen_voice_comes_back(monkeypatch):
    from core import speech_output, voice_style
    monkeypatch.setattr(speech_output.sd, "RawOutputStream", lambda **kw: NS(start=lambda: None, latency=.1, stop=lambda: None, close=lambda: None))
    monkeypatch.setattr(speech_output.SpeechOutput, "_device_high_latency", staticmethod(lambda d: 0.0))
    voices.use("jarvis")
    out = speech_output.SpeechOutput()
    seen = []
    real = voice_style.VoiceFX.process
    monkeypatch.setattr(voice_style.VoiceFX, "process", lambda self, pcm: (r := real(self, pcm), seen.append((self._who.id, self._maker)))[0])
    tone = (np.sin(np.arange(9600) / 20) * 9000).astype(np.int16).tobytes()
    out.write(tone)
    out.write(crew.said(tone, "ultron"))
    out.write(tone)
    out.prime()
    assert seen == [("jarvis", ""), ("ultron", "own"), ("jarvis", "")]
    assert len(out._buf) >= 3 * len(tone)


def test_the_answer_about_the_machine_is_ediths_on_the_local_voice(monkeypatch):
    from core.voice import session
    s = session.LocalSession.__new__(session.LocalSession)
    s._maker, s.voice = "own", NS(voice="jarvis", who="")
    monkeypatch.setattr(crew.CREW, "on", True)
    assert s._whose(NS(skill="system_status")) == "edith" and s._whose(NS(skill="volume_up")) == "" and s._whose(NS(skill="")) == ""
    s._maker = "kokoro"
    assert s._whose(NS(skill="system_status")) == ""


def test_a_line_goes_through_the_speaker_loop():
    import main
    j = main.JarvisLive.__new__(main.JarvisLive)
    logged = []

    async def go():
        j._loop, j.session, j.audio_in_queue, j._turn_done_event = asyncio.get_running_loop(), None, asyncio.Queue(), asyncio.Event()
        j.ui = NS(write_log=logged.append)
        j._crew_play(crew.said(b"\0\0", "edith"), "edith", "Clean across the board.")
        await asyncio.sleep(0)
        return j.audio_in_queue.get_nowait().who, j._turn_done_event.is_set(), j._voice_tail
    assert asyncio.run(go()) == ("edith", True, True) and logged == ["E.D.I.T.H.: Clean across the board."]
