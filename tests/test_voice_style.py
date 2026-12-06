"""Voice style: exact speed without a pitch change, robot blend, direction text."""
import numpy as np
import pytest

from core import voice_style as vs

SR = 24_000


def _tone(f=220.0, secs=1.0):
    t = np.arange(int(SR * secs)) / SR
    return (0.4 * np.sin(2 * np.pi * f * t) * 32767).astype(np.int16).tobytes()


def _run(fx, pcm, chunk=2400):
    out = b"".join(fx.process(pcm[i:i + chunk]) for i in range(0, len(pcm), chunk))
    return out + fx.flush()


def _peak_hz(pcm):
    x = np.frombuffer(pcm, np.int16).astype(np.float32)
    spec = np.abs(np.fft.rfft(x * np.hanning(x.size)))
    return np.fft.rfftfreq(x.size, 1 / SR)[int(np.argmax(spec))]


@pytest.fixture(autouse=True)
def style():
    vs.set_live(**vs.DEFAULTS)
    yield
    vs.set_live(**vs.DEFAULTS)


def test_defaults_are_a_bit_exact_bypass():
    fx = vs.VoiceFX()
    pcm = _tone()
    assert _run(fx, pcm) == pcm and not fx.active


@pytest.mark.parametrize("speed", [0.8, 1.25, 1.4])
def test_speed_changes_duration_not_pitch(speed):
    vs.set_live(speed=speed)
    out = _run(vs.VoiceFX(), _tone(secs=2.0))
    ratio = (len(out) / 2) / (2.0 * SR)
    assert abs(ratio - 1 / speed) < 0.06                    # duration scales by 1/speed
    assert abs(_peak_hz(out) - 220.0) < 6                     # ...and the pitch stays put


def test_stretch_keeps_the_level():
    vs.set_live(speed=1.25)
    out = np.frombuffer(_run(vs.VoiceFX(), _tone(secs=2.0)), np.int16).astype(np.float32)
    mid = out[SR // 4: -SR // 4]
    assert 0.3 * 32767 < np.abs(mid).max() < 0.5 * 32767


def test_robot_blends_and_stays_bounded():
    pcm = _tone()
    vs.set_live(robotic=100)
    out = np.frombuffer(_run(vs.VoiceFX(), pcm), np.int16)
    assert not np.array_equal(out, np.frombuffer(pcm, np.int16))
    assert np.abs(out).max() < 32767


def test_reset_drops_state_for_an_interrupt():
    vs.set_live(speed=1.3)
    fx = vs.VoiceFX()
    fx.process(_tone(secs=0.5))
    fx.reset()
    assert fx.flush() == b""


def test_limits_are_enforced():
    s = vs.set_live(speed=9, passion=-5, robotic=300, accent=50)
    assert s["speed"] == 1.4 and s["passion"] == 0 and s["robotic"] == 100


def test_direction_follows_passion_and_accent():
    calm = vs.delivery({**vs.DEFAULTS, "passion": 5, "accent": 0})
    hot = vs.delivery({**vs.DEFAULTS, "passion": 95, "accent": 100})
    assert "deadpan" in calm and "neutral" in calm
    assert "passionate" in hot and "strong" in hot and "Received Pronunciation" in hot
    assert "Received Pronunciation" in vs.delivery(vs.DEFAULTS)     # today's JARVIS
