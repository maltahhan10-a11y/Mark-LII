"""The three voices: exact speed and pitch, a character that never clips, and one source for every caller."""
import json

import numpy as np
import pytest

from core import voice_style as vs
from core import voices

SR = 24_000
PLAIN = voices.Persona("plain", "", "", "", "", 1.0, "", "")


def _tone(f=220.0, secs=1.0, level=.4):
    t = np.arange(int(SR * secs)) / SR
    return (level * np.sin(2 * np.pi * f * t) * 32767).astype(np.int16).tobytes()


def _run(fx, pcm, chunk=2400):
    out = b"".join(fx.process(pcm[i:i + chunk]) for i in range(0, len(pcm), chunk))
    return out + fx.flush()


def _peak_hz(pcm):
    x = np.frombuffer(pcm, np.int16).astype(np.float32)
    spec = np.abs(np.fft.rfft(x * np.hanning(x.size)))
    return np.fft.rfftfreq(x.size, 1 / SR)[int(np.argmax(spec))]


@pytest.fixture(autouse=True)
def fresh():
    vs.set_live(**vs.DEFAULTS)
    voices.use("jarvis")
    yield
    vs.set_live(**vs.DEFAULTS)
    voices.use("jarvis")


def test_there_are_exactly_three_and_each_is_complete():
    from core.win.parts import SPEAKERS
    assert list(voices.ALL) == ["jarvis", "edith", "ultron"]
    for p in voices.ALL.values():
        assert p.kokoro in SPEAKERS and p.gemini and p.direction and p.hello
        assert (voices.SAMPLES / f"{p.id}.pcm").stat().st_size > SR * 2 * 3
    assert len({p.gemini for p in voices.ALL.values()}) == len({p.kokoro for p in voices.ALL.values()}) == 3


@pytest.mark.parametrize("saved, want", [("", "jarvis"), (None, "jarvis"), ("Algieba", "jarvis"), ("Puck", "jarvis"),
                                         ("Kore", "edith"), ("ultron", "ultron"), ("E.D.I.T.H.", "edith"), ("ULTRON", "ultron")])
def test_whatever_was_saved_before_maps_to_one_of_them(saved, want):
    assert voices.find(saved).id == want


def test_the_choice_is_kept_and_used_at_once(tmp_path, monkeypatch):
    from memory import config_manager as cm
    f = tmp_path / "api_keys.json"
    f.write_text(json.dumps({"voice_name": "Fenrir", "keep": 1}), encoding="utf-8")
    monkeypatch.setattr(cm, "CONFIG_FILE", f)
    assert cm.get_voice() == "jarvis"
    cm.save_voice("ultron")
    assert cm.get_voice() == "ultron" and voices.get().id == "jarvis"      # the sentence being said is finished first
    assert json.loads(f.read_text(encoding="utf-8"))["keep"] == 1


def test_each_voice_is_directed_differently():
    said = {p.id: voices.delivery(p) for p in voices.ALL.values()}
    assert "Received Pronunciation" in said["jarvis"] and "American" in said["edith"] and "menacing" in said["ultron"]
    assert "never threaten" in said["ultron"]


def test_a_plain_voice_at_normal_speed_is_untouched():
    out = np.frombuffer(_run(vs.VoiceFX(persona=PLAIN), _tone()), np.int16).astype(int)
    assert np.abs(out - np.frombuffer(_tone(), np.int16)).max() <= 1


@pytest.mark.parametrize("speed", [0.8, 1.25, 1.4])
def test_speed_changes_duration_not_pitch(speed):
    out = _run(vs.VoiceFX(persona=PLAIN, speed=speed), _tone(secs=2.0))
    assert abs(len(out) / 2 / (2.0 * SR) - 1 / speed) < 0.06
    assert abs(_peak_hz(out) - 220.0) < 6


def test_ultron_is_deeper_and_no_slower():
    out = _run(vs.VoiceFX(persona=voices.ULTRON), _tone(secs=2.0))
    assert abs(_peak_hz(out) - 220 * voices.ULTRON.sound.pitch) < 5
    assert abs(len(out) / 2 / SR - 2.0) < .25


@pytest.mark.parametrize("who", list(voices.ALL))
def test_no_voice_ever_clips_and_no_chunk_size_changes_it(who):
    loud = _tone(150, 1.0, 1.0)
    a = np.frombuffer(_run(vs.VoiceFX(persona=voices.ALL[who]), loud, 960), np.int16)
    b = np.frombuffer(_run(vs.VoiceFX(persona=voices.ALL[who]), loud, 7000), np.int16)
    assert np.abs(a).max() < 32767 * .995
    n = min(a.size, b.size)
    assert abs(a.size - b.size) < 8 and np.abs(a[:n].astype(int) - b[:n]).max() < 40       # no seams


def test_a_change_of_voice_is_heard_on_the_next_chunk():
    fx = vs.VoiceFX()
    fx.process(_tone(secs=.2))
    voices.use("ultron")
    fx.process(_tone(secs=.2))
    assert fx._who is voices.ULTRON


def test_reset_drops_state_for_an_interrupt():
    fx = vs.VoiceFX(persona=voices.ULTRON)
    fx.process(_tone(secs=0.5))
    fx.reset()
    assert fx.flush() == b""


def test_limits_are_enforced_and_old_sliders_are_ignored():
    assert vs.set_live(speed=9, robotic=100, accent=3) == {"speed": 1.4}


def test_local_speech_is_not_sped_up_twice():
    from core.voice.session import LocalSession

    class Host:
        declarations = staticmethod(list)
    s = LocalSession(Host(), {"voice_name": "ultron", "voice_style": {"speed": 1.3}})
    assert (s.voice.voice, s.voice.speed) == (voices.ULTRON.kokoro, voices.ULTRON.rate)
