"""Gentle clean-up of the microphone before anything listens to it.

Two things, both per block and vectorised (~20 µs per 32 ms block):

  DC removal   cheap mics and some USB/Bluetooth paths sit off zero; an
               offset reads as constant low-level "sound" to a VAD.
  auto-gain    a quiet voice -- leaning back, talking across the room, a mic
               whose input volume is low -- is lifted toward a steady speech
               level so the voice-activity detectors (ours and the server's)
               catch the first syllable. Bounded to MAX_GAIN, it only learns
               from blocks clearly above the noise floor, so a quiet room is
               never pumped up into hiss, and loud speech is never boosted.
               A soft limiter keeps boosted peaks from clipping.
"""
from __future__ import annotations

import numpy as np

TARGET_RMS = 0.075      # ~ -22 dBFS: comfortable speech level
MAX_GAIN = 3.0          # +9.5 dB at most
NOISE_MARGIN = 2.5      # a block is "voice" when this far above the floor


class MicConditioner:
    def __init__(self, enabled: bool = True):
        self.enabled = enabled
        self.gain = 1.0
        self._dc = 0.0
        self._floor = 0.004          # running noise-floor estimate (RMS)
        self._voice = TARGET_RMS     # running speech-level estimate (RMS)

    def process(self, block: np.ndarray) -> np.ndarray:
        """int16 mono samples in -> int16 out (same length)."""
        if not self.enabled or block.size == 0:
            return block
        x = block.astype(np.float32) * (1.0 / 32768.0)
        self._dc += 0.05 * (float(x.mean()) - self._dc)
        x -= self._dc
        rms = float(np.sqrt(np.mean(x * x)) + 1e-9)

        # floor: falls fast to quiet, rises slowly through noise
        self._floor += (0.2 if rms < self._floor else 0.002) * (rms - self._floor)
        if rms > self._floor * NOISE_MARGIN:
            self._voice += 0.08 * (rms - self._voice)
        want = min(MAX_GAIN, max(1.0, TARGET_RMS / max(self._voice, 1e-4)))
        # quick to back off (a loud word), slow to come up (no pumping)
        self.gain += (0.3 if want < self.gain else 0.03) * (want - self.gain)

        if self.gain > 1.01:
            x *= self.gain
            peak = float(np.abs(x).max())
            if peak > 0.9:
                x = np.tanh(x * 1.1) / np.tanh(1.1)           # soft-limit, no hard clip
        return np.clip(x * 32767.0, -32768, 32767).astype(np.int16)
