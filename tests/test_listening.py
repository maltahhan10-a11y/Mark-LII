"""Listening speed and pickup: the voice lock's timing and the mic conditioner.

The gate runs with its models stubbed -- a scripted VAD and a scripted
similarity -- so what is tested is the timing policy: how long your first
words are held, that short replies are judged instead of dropped, and that a
conversation you are already in passes without a hold.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import numpy as np

from core import voice_gate as vg
from core.mic_conditioner import MAX_GAIN, MicConditioner

BLOCK = 512                                  # 32 ms at 16 kHz, as main.py sends
MS = BLOCK * 1000 // vg.SAMPLE_RATE


class _Print:
    open_threshold, close_threshold = 0.6, 0.45


class Gate(vg.VoiceGate):
    """The real state machine, with scripted perception and a fake clock."""

    def _init_engines(self):
        self._ready = True

    def __init__(self):
        self.out = []
        super().__init__(on_output=self.out.append, enabled=True, log=lambda m: None)
        self._stop.set()                     # drive _step by hand, not the thread
        self.print = _Print()
        self.speech_now, self.sim = False, 0.9
        self.t = 1000.0
        self.clock = lambda: self.t

    def _vad_step(self, f):
        return self.speech_now

    def _verify(self, recent_n=None):
        return self.sim

    def feed_ms(self, ms, speech):
        """Feed `ms` of audio; return how many ms of real (non-silent) audio came out."""
        self.speech_now = speech
        before = len(self.out)
        for _ in range(ms // MS):
            self._step((np.ones(BLOCK, dtype=np.int16) * 1000).tobytes())
            self.t += MS / 1000
        return sum(len(b) // 2 for b in self.out[before:] if any(b)) * 1000 // vg.SAMPLE_RATE


def test_first_words_released_within_about_half_a_second():
    g = Gate()
    assert g.feed_ms(352, True) == 0                 # still deciding
    released = g.feed_ms(224, True)                  # by ~0.55 s of speech: out, as one burst
    assert released >= 500, released
    assert g.state == vg.OPEN


def test_a_short_reply_is_judged_not_dropped():
    g = Gate()
    g.feed_ms(320, True)                             # "yes" / "stop": ~0.3 s of speech
    out = g.feed_ms(224, False)                      # then a short silence
    assert out >= 300 and g.stats["opened"] == 1


def test_a_cough_is_still_ignored():
    g = Gate()
    g.feed_ms(160, True)
    assert g.feed_ms(640, False) == 0 and g.stats["opened"] == 0


def test_follow_ups_in_a_conversation_pass_without_a_hold():
    g = Gate()
    g.feed_ms(640, True)                             # first sentence: verified, opened
    g.feed_ms(800, False)                            # pause: the gate closes...
    assert g.state == vg.CLOSED
    first_block = g.feed_ms(MS, True)                # ...but the next sentence is instant
    assert first_block > 0 and g.state == vg.OPEN


def test_trust_survives_a_long_answer_and_expires_after():
    g = Gate()
    g.feed_ms(640, True); g.feed_ms(800, False)
    g.assistant_speaking(True); g.t += 50; g.assistant_speaking(False)   # a 50 s answer
    assert g.feed_ms(MS, True) > 0                   # your reply: instant
    g.feed_ms(800, False)
    g.t += vg.TRUST_S + 1                            # long quiet: back to verifying first
    assert g.feed_ms(MS, True) == 0


def test_someone_else_mid_conversation_is_cut_off_and_loses_trust():
    g = Gate()
    g.feed_ms(640, True); g.feed_ms(800, False)
    g.sim = 0.1                                      # a different voice starts talking
    g.feed_ms(800, True)
    assert g.state == vg.REJECT and not g._trusted()


def test_a_stranger_cold_is_never_released():
    g = Gate()
    g.sim = 0.1
    assert g.feed_ms(2000, True) == 0 and g.state == vg.REJECT


# ── mic conditioner ────────────────────────────────────────────────────────
def _tone(rms, n=BLOCK, seed=0):
    rng = np.random.default_rng(seed)
    x = rng.standard_normal(n).astype(np.float32)
    x *= rms / np.sqrt(np.mean(x * x))
    return (x * 32767).astype(np.int16)


def _rms(a):
    x = a.astype(np.float32) / 32768
    return float(np.sqrt(np.mean(x * x)))


def test_quiet_voice_is_lifted_but_bounded():
    c = MicConditioner()
    for i in range(40):
        c.process(_tone(0.003, seed=i))              # a quiet room first
    for i in range(120):
        out = c.process(_tone(0.02, seed=100 + i))   # then a soft voice
    assert 2.0 < c.gain <= MAX_GAIN + 1e-6
    assert _rms(out) > 0.04


def test_room_noise_alone_is_not_pumped():
    c = MicConditioner()
    for i in range(200):
        c.process(_tone(0.004, seed=i))
    assert c.gain < 1.3 or _rms(c.process(_tone(0.004, seed=999))) < 0.02


def test_loud_voice_is_left_alone_and_never_clips():
    c = MicConditioner()
    for i in range(100):
        out = c.process(_tone(0.25, seed=i))
    assert c.gain == 1.0 or c.gain < 1.05
    assert np.abs(out.astype(np.int32)).max() < 32767


def test_dc_offset_is_removed():
    c = MicConditioner()
    for i in range(200):
        out = c.process((_tone(0.05, seed=i).astype(np.int32) + 3000).clip(-32768, 32767).astype(np.int16))
    assert abs(float(out.astype(np.float32).mean())) < 400
