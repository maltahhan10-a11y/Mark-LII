"""The speaker path, driven without a sound card.

What these check is what the user hears at the edges of an answer: no step
from silence into the first word, no step out of an interrupted one, nothing
ever at full scale, and the card never handed a run of pure zeros to sleep on.
"""
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import core.speech_output as so  # noqa: E402
from core.voice_style import VoiceFX  # noqa: E402
from core.voices import Persona  # noqa: E402


class _FakeStream:
    def __init__(self, **kw):
        self.kwargs = kw
        self.latency = kw.get("latency", 0.05)

    def start(self):
        pass


def _out(monkeypatch, device_high_latency=0.0, **kw):
    monkeypatch.setattr(so.sd, "RawOutputStream", _FakeStream)
    monkeypatch.setattr(so.sd, "query_devices",
                        lambda *a, **k: {"default_high_output_latency": device_high_latency})
    out = so.SpeechOutput(**kw)
    # The edges of the stream are measured here, on a tone; what a voice does to it is in test_voice_style.py.
    out._fx = VoiceFX(persona=Persona("plain", "", "", "", "", 1.0, "", ""))
    return out


def _pull(out, blocks, frames=480):
    played = bytearray()
    for _ in range(blocks):
        buf = bytearray(frames * 2)
        out._callback(buf, frames, None, None)
        played.extend(buf)
    return np.frombuffer(bytes(played), dtype=np.int16).astype(float)


def _tone(seconds=1.0, amp=0.98, hz=220, sr=24000):
    t = np.arange(int(sr * seconds)) / sr
    return (amp * np.sin(2 * np.pi * hz * t) * 32767).astype(np.int16).tobytes()


def _steps(x, slope_limit):
    """Sample-to-sample jumps larger than the signal's own slope."""
    return int((np.abs(np.diff(x)) > slope_limit).sum())


def test_idle_output_is_not_digital_silence_but_is_inaudible(monkeypatch):
    out = _out(monkeypatch)
    x = _pull(out, 20)
    assert np.abs(x).max() <= 2 and np.abs(x).max() > 0, "the amplifier would sleep"
    out = _out(monkeypatch, keepalive=False)
    assert np.abs(_pull(out, 5)).max() == 0


def test_the_first_word_ramps_in_and_nothing_reaches_full_scale(monkeypatch):
    out = _out(monkeypatch)
    _pull(out, 5)
    out.write(_tone())
    x = _pull(out, 60)
    first = np.flatnonzero(np.abs(x) > 8)[0]
    # A 220 Hz tone at this level moves at most ~1600 per sample; a step from
    # silence straight into it would be several thousand.
    assert _steps(x, 1700) == 0
    assert np.abs(x[first:first + 40]).max() < 0.5 * np.abs(x).max(), "no fade-in"
    assert np.abs(x).max() < 0.9 * 32767, "headroom was not applied"


def test_an_odd_byte_chunk_never_splits_a_sample(monkeypatch):
    out = _out(monkeypatch)
    tone = _tone()
    out.write(tone[:4801])
    out.write(tone[4801:])
    x = _pull(out, 60)
    assert _steps(x, 1700) == 0, "a half-sample shifted every sample after it"


def test_an_interrupt_ramps_out_instead_of_cutting(monkeypatch):
    out = _out(monkeypatch)
    out.write(_tone(2.0))
    _pull(out, 30)
    out.clear()
    x = _pull(out, 20)
    assert _steps(x, 1700) == 0
    assert np.abs(x[-2000:]).max() <= 2, "audio kept playing after the interrupt"
    assert not out._primed, "the next answer would skip its pre-buffer"


def test_a_short_tail_still_plays_when_the_model_says_it_is_done(monkeypatch):
    out = _out(monkeypatch)
    out.write(_tone(0.05))          # far shorter than the pre-buffer
    out.prime()
    x = _pull(out, 10)
    assert np.abs(x).max() > 1000


def test_built_in_speakers_get_a_real_buffer_not_the_devices_stingy_high_preset(monkeypatch):
    # Measured on this machine: PortAudio's own "high latency" preset gives
    # built-in speakers ~25 ms and Bluetooth headphones ~170 ms -- 25 ms is
    # gone the instant the callback shares the GIL with anything else, and
    # that gap is what static actually is.
    builtin = _out(monkeypatch, device_high_latency=0.025)
    assert builtin._stream.kwargs["latency"] >= 0.18 - 1e-9

    bluetooth = _out(monkeypatch, device_high_latency=0.17)
    assert bluetooth._stream.kwargs["latency"] >= 0.17 - 1e-9


def test_a_mid_turn_underrun_is_silent_not_a_burst_of_keepalive_noise(monkeypatch):
    # The keep-alive dither exists to stop an amplifier sleeping between
    # answers. Playing it during an ordinary transient underrun instead --
    # the buffer running dry for a beat mid-sentence -- turns an inaudible
    # gap into an audible fizz, and doing that every time the buffer runs
    # tight is what made static worse, not better.
    out = _out(monkeypatch, regap_ms=400)
    out.write(_tone(0.05))
    out.prime()                            # short tail; primed right away
    _pull(out, 3)                          # plays the 50ms out
    assert out._primed, "still within the regap window, not yet ended"
    x = _pull(out, 20, frames=480)         # ~400ms of pure underrun == regap
    assert np.abs(x).max() <= 2, "an ordinary underrun should be silent"
    assert not out._primed, "the turn should have ended once regap elapsed"


def test_at_48k_the_listeners_still_get_24k(monkeypatch):
    got = []
    monkeypatch.setattr(so.sd, "check_output_settings", lambda **k: None)
    out = _out(monkeypatch, detail=True, tap=got.append)
    assert out.samplerate == 48_000 and out.fed == 24_000 and out._stream.kwargs["samplerate"] == 48_000
    out._fx = None
    out._buf.extend(_tone(.5, .5, 440, sr=48_000))
    out._primed = True
    _pull(out, 10, frames=960)
    heard = np.frombuffer(b"".join(got), np.int16)
    assert heard.size == 10 * 480 and np.abs(heard).max() > 8000 and len(out.playing) == 480 * 2


def test_a_card_that_refuses_48k_is_used_at_24(monkeypatch):
    def no(**_k):
        raise ValueError("invalid sample rate")
    monkeypatch.setattr(so.sd, "check_output_settings", no)
    assert _out(monkeypatch, detail=True).samplerate == 24_000


def test_what_was_being_shaped_when_he_was_interrupted_is_not_played(monkeypatch):
    out = _out(monkeypatch)

    class Slow:
        def process(self, data):
            out._fx = None
            out.clear()
            return data
    out._fx = Slow()
    out.write(_tone(.1))
    assert not out._buf
