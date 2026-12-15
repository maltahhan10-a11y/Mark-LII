"""How long JARVIS takes to answer, measured where the user feels it.

Three moments per turn: the last block of your voice (microphone), the first
audio from the model (network), the first sample out of the speaker. The
difference between the first and the last is the wait. Only turns that begin
with speech count -- a typed command or an announcement has no "you stopped
talking" to measure from.
"""
from __future__ import annotations

import statistics
import threading
import time
from collections import deque

VOICE_LEVEL = 0.10                  # 0..1 mic level that counts as you talking
LONGEST_S = 12.0                    # beyond this it was not an answer to that sentence


class TurnTimer:
    def __init__(self, clock=time.monotonic, log=print):
        self._clock, self._log = clock, log
        self._lock = threading.Lock()
        self._voice = self._model = 0.0
        self._open = False
        self.turns: deque = deque(maxlen=50)        # (total, model, speaker) seconds

    def voice(self, level: float) -> None:
        """Every microphone block that is let through. Audio thread: two stores."""
        if level >= VOICE_LEVEL:
            self._voice, self._open, self._model = self._clock(), True, 0.0

    def model_audio(self) -> None:
        if self._open and not self._model:
            self._model = self._clock()

    def speaker(self) -> None:
        with self._lock:
            if not (self._open and self._model):
                return
            self._open = False
            now = self._clock()
            total = now - self._voice
            if not 0 < total < LONGEST_S:
                return
            turn = (total, self._model - self._voice, now - self._model)
            self.turns.append(turn)
        self._log(f"[Timing] answered in {turn[0] * 1000:.0f} ms "
                  f"(model {turn[1] * 1000:.0f}, speaker {turn[2] * 1000:.0f})")

    def typical(self) -> float | None:
        """Median wait over the recent turns, in seconds; None until there are three."""
        got = [t[0] for t in self.turns]
        return statistics.median(got) if len(got) >= 3 else None

    def summary(self) -> dict:
        got = list(self.turns)
        if not got:
            return {}
        ms = lambda i: round(statistics.median(t[i] for t in got) * 1000)
        return {"answers_measured": len(got), "typical_answer_ms": ms(0), "waiting_on_model_ms": ms(1),
                "speaker_buffer_ms": ms(2), "last_answer_ms": round(got[-1][0] * 1000)}


TIMER = TurnTimer()
