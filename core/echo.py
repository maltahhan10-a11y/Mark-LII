"""Take JARVIS's own voice out of the microphone, so he can be interrupted
through speakers and not only through headphones.

WebRTC's echo canceller (pywebrtc-audio, the one Chrome uses) is given two
signals: what the microphone heard, and exactly what went to the speaker. The
speaker side is fed from the output callback after headroom and limiting, so
the reference is what was really played, silence included -- both streams then
run on the same clock and the canceller finds the delay between them itself.

What is left after cancelling is faint but not nothing, and the server would
take a faint copy of JARVIS for somebody interrupting him. So while he is
speaking a second test applies: only sound clearly louder than that leftover
goes through. Everything is silence until somebody really talks over him.
"""
from __future__ import annotations

import threading

import numpy as np

RATE = 16_000
FRAME = RATE // 100                 # 10 ms
MAX_LAG = RATE // 2                 # reference held at most this long before it is stale
OPEN_RATIO = 2.6                    # how far above the leftover echo counts as a person
OPEN_FLOOR = 260.0                  # int16 RMS: quieter than this is never an interruption
HOLD_BLOCKS = 12                    # ~0.4 s: do not chop the interruption into syllables
SETTLE_S = 1.2                      # the canceller needs this much echo before it can be trusted


def available() -> bool:
    import importlib.util
    return importlib.util.find_spec("pywebrtc_audio") is not None


class Resample24to16:
    """Streaming 3:2 for speech: low-pass, then linear interpolation."""

    def __init__(self):
        n = np.arange(-12, 13)
        h = np.sinc(n * 0.62) * np.hamming(25)                # cut-off ~7.4 kHz at 24 kHz
        self._h = (h / h.sum()).astype(np.float32)
        self._tail = np.zeros(24, np.float32)
        self._last = 0.0                                       # the sample before this block
        self._pos = 1.0                                        # next output, in samples after _last

    def __call__(self, x: np.ndarray) -> np.ndarray:
        y = np.concatenate([self._tail, x.astype(np.float32)])
        self._tail = y[-24:]
        y = np.concatenate([[self._last], np.convolve(y, self._h, "valid")])
        at = np.arange(self._pos, len(y) - 1 + 1e-9, 1.5)
        i = at.astype(int)
        f = (at - i).astype(np.float32)
        out = y[i] * (1 - f) + y[np.minimum(i + 1, len(y) - 1)] * f
        nxt = (at[-1] + 1.5) if len(at) else self._pos
        self._pos = nxt - (len(y) - 1)
        self._last = y[-1]
        return np.clip(out, -32768, 32767).astype(np.int16)


class EchoGuard:
    """played() from the speaker callback, clean() from the microphone callback."""

    def __init__(self, canceller=None):
        if canceller is None:
            from pywebrtc_audio import AudioProcessor
            canceller = AudioProcessor(sample_rate=RATE, echo_cancellation=True, noise_suppression=True, ns_level=2)
        self._aec = canceller
        self._far = np.zeros(0, np.int16)
        # The canceller works in 10 ms frames and pads anything else with
        # silence, which to it is a hole in the room: cancelling 512 samples
        # at a time left ten times more echo. So whole frames only, and the
        # remainder waits for the next block (10 ms of delay, at most).
        self._near = np.zeros(0, np.int16)
        self._out = np.zeros(FRAME, np.int16)
        self._lock = threading.Lock()
        self._down = Resample24to16()
        self._left = OPEN_FLOOR / OPEN_RATIO                   # running level of the leftover echo
        self._heard = 0                                        # echo samples cancelled so far
        self._hold = self._over = 0
        self.interrupting = False

    def played(self, pcm: bytes) -> None:
        """Exactly what went to the speaker: 24 kHz int16 mono. Audio thread."""
        x = self._down(np.frombuffer(pcm, dtype=np.int16))
        with self._lock:
            self._far = np.concatenate([self._far, x])[-MAX_LAG:]

    def clean(self, mic: np.ndarray, speaking: bool) -> np.ndarray:
        """16 kHz int16 mono in, the same length out, without JARVIS in it."""
        size = len(mic)
        self._near = np.concatenate([self._near, mic])
        n = len(self._near) // FRAME * FRAME
        near, self._near = self._near[:n], self._near[n:]
        with self._lock:
            far, self._far = self._far[:n], self._far[n:]
        if len(far) < n:
            far = np.concatenate([far, np.zeros(n - len(far), np.int16)])
        self._out = np.concatenate([self._out, self._aec.process(near.copy(), far.copy())])
        out, self._out = self._out[:size], self._out[size:]
        if not speaking:
            self._hold, self.interrupting = 0, False
            return out
        loud = float(np.sqrt(np.mean(far.astype(np.float32) ** 2)))
        if loud > 100:
            self._heard += n
        rms = float(np.sqrt(np.mean(out.astype(np.float32) ** 2)))
        if self._heard < SETTLE_S * RATE:
            self._left = max(self._left, rms * 0.6)
            return np.zeros_like(out)
        if rms > max(OPEN_FLOOR, self._left * OPEN_RATIO):
            self._over += 1
            if self._over >= 2 or self._hold > 0:              # one loud block is a click, not a person
                self._hold = HOLD_BLOCKS
        else:                                                  # leftover: learn its level, quickly down, slowly up
            self._over = 0
            self._left += (0.15 if rms < self._left else 0.04) * (rms - self._left)
        self.interrupting = self._hold > 0
        if self._hold > 0:
            self._hold -= 1
            return out
        return np.zeros_like(out)
