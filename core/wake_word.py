"""Say "Hey Jarvis" to wake him -- heard on this Mac, sent nowhere.

Asleep used to mean deaf: the microphone's audio was thrown away, so only a
clap, a pinch, the orb or a key could bring him back. With this switched on
(Settings -> Controls), the first two seconds of anything said while he is
asleep are turned into text by the local Whisper model, and if they call him
by name he wakes. Nothing is stored, nothing leaves the machine, and a
microphone you muted yourself stays muted: this listens only in sleep.

A dedicated wake-word model was tried first and caught 25 of 56 test calls
(28 synthetic voices); Whisper, already here for offline use, caught 54, with
no false wakes in 112 near-misses. Quiet and noisy together is harder: 36 of
56. A voice detector runs ahead of it, so a quiet room costs nothing.
"""
from __future__ import annotations

import queue
import re
import threading
import time

import numpy as np

RATE = 16_000
PRE_S, LONGEST_S, END_S = 0.35, 2.0, 0.40       # kept before speech; judged at most; quiet that ends a phrase
GAP_S = 0.5                                      # a call starts after at least this much quiet
MIN_S = 0.35
QUIET_AFTER_S = 2.0                              # one wake per call

_NAME = r"(?:j|ch|dj)[aeou]r+v[aeiou]s+"         # jarvis, jervis, jarvus, charvis...
_CALL = re.compile(rf"^\W*(?:(?:hey+|hi|hay|okay|ok|hello|yo|oi|a|eh|wake up|good (?:morning|evening|afternoon))\W+)?{_NAME}\b",
                   re.IGNORECASE)


def calls_him(text: str) -> bool:
    """Is this somebody calling Jarvis, rather than talking about him?"""
    return bool(_CALL.match(text or ""))


def _transcriber():
    from core import native
    if native.built():                                       # Parakeet hears better than Whisper base, and 10x sooner
        from core.voice.ears import parakeet
        return lambda pcm: parakeet(pcm)[0]
    from core.local_speech import ears
    e = ears()
    if not e.warm():
        raise RuntimeError(e.error or "the local speech model would not load")
    return lambda pcm: e.transcribe(pcm.tobytes())


def _log_wake(said: str) -> None:
    """Every phrase judged in sleep, so wakes that were missed or wrong can be found and tuned."""
    try:
        from core.commands import log
        log.write({"heard": said[:80], "by": "wake", "ok": calls_him(said)})
    except Exception:
        pass


def _detector():
    """int16 block -> is somebody speaking?"""
    try:
        from pywebrtc_audio import VoiceDetector
        vad = VoiceDetector(sample_rate=RATE)
        return lambda x: vad.process(x) > 0.5 and float(np.sqrt(np.mean(x.astype(np.float32) ** 2))) > 90
    except ImportError:
        return lambda x: float(np.sqrt(np.mean(x.astype(np.float32) ** 2))) > 350


class WakeEar:
    """feed() from the audio callback; on_wake() from this class's own thread."""

    def __init__(self, on_wake, transcriber=_transcriber, detector=_detector, log=print, clock=time.monotonic):
        self._on_wake, self._make_text, self._make_vad = on_wake, transcriber, detector
        self._log, self._clock = log, clock
        self._q: queue.Queue = queue.Queue(maxsize=128)       # ~4 s; a busy Mac drops audio, never memory
        self._thread: threading.Thread | None = None
        self.failed = ""
        self.judged = 0                                        # phrases transcribed, for the curious
        self._clear()

    def _clear(self) -> None:
        self._pre, self._phrase = np.zeros(0, np.int16), []
        self._quiet, self._in = GAP_S, False                   # seconds of quiet so far; inside a phrase?

    def feed(self, pcm: np.ndarray) -> None:
        if self.failed:
            return
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, daemon=True, name="wake-word")
            self._thread.start()
        try:
            self._q.put_nowait(pcm.copy())
        except queue.Full:
            pass

    def _run(self) -> None:
        try:
            text, speech = self._make_text(), self._make_vad()
        except Exception as exc:
            self.failed = str(exc)[:160]
            self._log(f"Wake word unavailable: {self.failed}")
            return
        last, fired = 0.0, -QUIET_AFTER_S
        while True:
            x = self._q.get()
            now = self._clock()
            if now - last > 1.0:
                self._clear()                                  # a new sleep: forget the last one
            last = now
            phrase = self._step(x, speech(x))
            if phrase is None or now - fired < QUIET_AFTER_S:
                continue
            self.judged += 1
            said = text(phrase)
            _log_wake(said)
            if calls_him(said):
                fired = self._clock()
                self._clear()
                self._log("Heard my name")
                self._on_wake()

    def _step(self, x: np.ndarray, speaking: bool) -> np.ndarray | None:
        """One block in; the opening of a phrase out, once there is one to judge."""
        dt = len(x) / RATE
        if not self._in:
            if speaking and self._quiet >= GAP_S:
                self._in, self._phrase = True, [self._pre, x]
                self._quiet = 0.0
            else:
                self._quiet = 0.0 if speaking else self._quiet + dt
            self._pre = np.concatenate([self._pre, x])[-int(PRE_S * RATE):]
            return None
        self._phrase.append(x)
        self._quiet = 0.0 if speaking else self._quiet + dt
        length = sum(len(p) for p in self._phrase) / RATE - PRE_S
        if self._quiet < END_S and length < LONGEST_S:
            return None
        out = np.concatenate(self._phrase)
        self._in, self._phrase, self._pre = False, [], x
        return out if length - self._quiet >= MIN_S - 0.05 else None
