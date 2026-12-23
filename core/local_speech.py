"""Speech without the network: Whisper in, macOS out.

Everything JARVIS says and hears has until now gone through Gemini Live,
which does speech-to-text and text-to-speech natively and does both well.
The cost is that it is the only way the assistant can hear or speak: when
the free-tier quota runs out -- 500 requests a day, shared across the whole
app -- JARVIS goes deaf and mute. That happened on 2026-09-14 and is the
reason this module exists.

So this is the floor the assistant can always stand on. Both halves are free
for good, run offline, and are chosen for latency over polish:

* **Ears.** faster-whisper `base.en`, int8 on the CPU. Measured here:
  0.58 s for 6.8 s of speech -- about twelve times faster than real time, so
  a two-second command is transcribed in roughly a fifth of a second. `tiny`
  is twice as quick again and noticeably worse at proper nouns; `small` is
  three times slower for no gain on short commands.
* **Mouth.** macOS's own speech synthesiser, which every Mac already has.
  `Daniel` is the British male voice and sits close to the register the
  assistant is written for. It is not as good as Gemini's native audio and
  is not meant to be -- it is what speaks when Gemini cannot.

The model is loaded once and kept; the first load costs ~20 s and every
transcription after it is fast, so `warm()` is called at start-up rather
than leaving the first command of the day to pay for it.
"""
from __future__ import annotations

import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import numpy as np

SAMPLE_RATE = 16_000
DEFAULT_MODEL = "base.en"        # measured best accuracy-per-second for commands
DEFAULT_VOICE = "Daniel"         # en_GB male, shipped with macOS
DEFAULT_RATE = 180               # words per minute; 180 reads as unhurried


class LocalEars:
    """Speech in, text out, entirely on this machine."""

    def __init__(self, model: str = DEFAULT_MODEL):
        self.model_name = model
        self._model = None
        self._lock = threading.Lock()
        self.error = ""
        self.stats = {"clips": 0, "seconds": 0.0, "ms": 0.0}

    @property
    def ready(self) -> bool:
        return self._model is not None

    def warm(self) -> bool:
        """Load the model. Slow once, so do it before it is needed."""
        with self._lock:
            if self._model is not None:
                return True
            try:
                from faster_whisper import WhisperModel
                self._model = WhisperModel(self.model_name, device="cpu",
                                           compute_type="int8")
                return True
            except Exception as exc:
                self.error = str(exc)
                return False

    def transcribe(self, audio, sample_rate: int = SAMPLE_RATE) -> str:
        """PCM (int16 bytes, or float32 array) -> text. '' when unsure."""
        if not self.warm():
            return ""
        if isinstance(audio, (bytes, bytearray)):
            audio = np.frombuffer(audio, dtype=np.int16).astype(np.float32) / 32768.0
        audio = np.asarray(audio, dtype=np.float32)
        if sample_rate != SAMPLE_RATE and audio.size:
            # Nearest-neighbour is enough: Whisper's own front end filters far
            # more aggressively than any resampling artefact we could add.
            idx = (np.arange(int(audio.size * SAMPLE_RATE / sample_rate))
                   * sample_rate / SAMPLE_RATE).astype(int)
            audio = audio[np.clip(idx, 0, audio.size - 1)]
        if audio.size < SAMPLE_RATE // 5:          # under 200 ms is not a command
            return ""

        t0 = time.perf_counter()
        try:
            # beam_size=1 is greedy. On short commands the beam buys nothing
            # measurable and costs a multiple of the time.
            segments, _ = self._model.transcribe(audio, beam_size=1,
                                                 vad_filter=True, language="en")
            text = " ".join(s.text for s in segments).strip()
        except Exception as exc:
            self.error = str(exc)
            return ""
        self.stats["clips"] += 1
        self.stats["seconds"] += audio.size / SAMPLE_RATE
        self.stats["ms"] += (time.perf_counter() - t0) * 1000
        return text


class LocalMouth:
    """Text out, through the synthesiser macOS already ships."""

    def __init__(self, voice: str = DEFAULT_VOICE, rate: int = DEFAULT_RATE):
        self.voice, self.rate = voice, rate
        self._proc: subprocess.Popen | None = None

    @property
    def available(self) -> bool:
        return sys.platform in ("darwin", "win32")

    def say(self, text: str, blocking: bool = False) -> bool:
        """Speak. Interrupts whatever was being said, as an assistant should."""
        if not (self.available and text and text.strip()):
            return False
        self.stop()
        if sys.platform == "win32":
            from core.win import speech
            return speech.say(text.strip(), self.rate, blocking=blocking)
        try:
            self._proc = subprocess.Popen(
                ["say", "-v", self.voice, "-r", str(self.rate), text.strip()],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            if blocking:
                self._proc.wait(timeout=120)
            return True
        except Exception:
            return False

    def to_wav(self, text: str, path: Path) -> Path | None:
        """Render to a file -- for the phone relay, which needs bytes."""
        if not self.available:
            return None
        if sys.platform == "win32":
            try:
                from core.win import speech
                return path if speech.to_wav(text, path) else None
            except Exception:
                return None
        aiff = Path(tempfile.mkstemp(suffix=".aiff")[1])
        try:
            subprocess.run(["say", "-v", self.voice, "-r", str(self.rate),
                            "-o", str(aiff), text], check=True,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            subprocess.run(["afconvert", "-f", "WAVE", "-d", "LEI16@24000",
                            str(aiff), str(path)], check=True,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return path
        except Exception:
            return None
        finally:
            aiff.unlink(missing_ok=True)

    def speaking(self) -> bool:
        if sys.platform == "win32":
            from core.win import speech
            return speech.speaking()
        return self._proc is not None and self._proc.poll() is None

    def stop(self) -> None:
        if self.speaking():
            try:
                self._proc.terminate()
            except Exception:
                pass


_ears: LocalEars | None = None
_mouth: LocalMouth | None = None


def ears() -> LocalEars:
    global _ears
    if _ears is None:
        _ears = LocalEars()
    return _ears


def mouth() -> LocalMouth:
    global _mouth
    if _mouth is None:
        _mouth = LocalMouth()
    return _mouth


def warm_async() -> None:
    """Load the recogniser in the background at start-up."""
    threading.Thread(target=ears().warm, daemon=True,
                     name="local-speech-warm").start()
