"""Microphone blocks in, sentences out.

  pre-roll     the last 400 ms are always kept and put in front of what follows,
               so the first word is never clipped
  partials     while somebody speaks, everything so far is transcribed again every
               third of a second (about 60 ms of Neural Engine time each)
  the end      after 160 ms of quiet the sentence is transcribed whole while the
               end-of-turn model listens to how it ended; both agreeing ends the turn
               at once, otherwise it waits, at most 1.5 s
  whose voice  the enrolled voice print is checked on the whole sentence, beside the
               transcription instead of before it, so it costs no time

Runs on its own thread; feed() from an audio callback returns at once.
"""
from __future__ import annotations

import queue
import re
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass

import numpy as np

from core import native

RATE = 16_000
WINDOW = 512                                         # Silero's step: 32 ms
PRE_ROLL_S, QUIET_S, LONGEST_QUIET_S = 0.40, 0.16, 1.5
SECOND_LOOK_S, FRAGMENT_S = 0.55, 0.75
PARTIAL_EVERY_S, LONGEST_S, SHORTEST_S = 0.35, 28.0, 0.12
OWN_VOICE_S = 0.6                                    # a shorter reply is too little to judge a voice by
# A sentence that stops here was not finished, whatever it sounded like.
_DANGLING = re.compile(r"\b(?:the|a|an|my|your|to|and|or|but|from|in|on|at|for|with|of|by|into|that|which|because|if|when|"
                       r"is|are|was|it's|i'm|about|called|named|saying|then|next|between|than)\W*$", re.I)


@dataclass
class Heard:
    text: str
    confidence: float
    ended: float                                     # monotonic time of the last voiced sound
    ready: float                                     # when the text was final
    seconds: float
    mine: float | None = None                        # likeness to the enrolled voice; None when not judged
    audio: np.ndarray | None = None                  # int16


def unfinished(text: str) -> bool:
    if not _DANGLING.search(text or ""):
        return False
    from core.commands import direct
    return not direct.exact(text)                    # "undo that" is all there is to say


def fragment(text: str) -> bool:
    """A word or two that mean nothing on their own: "Jarvis," and a breath, with the request still to come.
    Cut off there, the name alone is often misheard and the rest loses its start."""
    from core.commands import direct, router
    from core.commands.addressed import strip_name
    s = strip_name(text)
    if not s:
        return True
    return len(s.split()) <= 2 and not (direct.match(s) or router.YES.match(s) or router.NO.match(s) or router.STOP.match(s)
                                        or router.MORE.match(s) or s.endswith("?"))


def more_likely(text: str) -> bool:
    """A flight with a first date and no word on coming back: "..., back Sunday" often follows a breath later."""
    return bool(re.search(r"\bflights?\b", text, re.I)) and not re.search(r"\b(?:back|return\w*|one[- ]way|people|adults?)\b", text, re.I)


def is_command(text: str) -> bool:
    """A complete command that more words would not change. "Search flights to London" is left out: dates may follow."""
    from core.commands import direct
    m = direct.match(text)
    if m is None or m.loose or m.skill in ("timer_set", "alarm_set", "weather"):
        return False
    from core.commands import registry
    return not any(a.kind == "text" for a in registry.get(m.skill).args)     # a song, a message, a name: the next word may belong to it


def is_enough(text: str) -> bool:
    """Whole as it stands, though a word could follow ("open my gym note"): worth half a second, not the full wait."""
    from core.commands import direct
    m = direct.match(text)
    return m is not None and m.skill in ("open_app", "note_open", "timer_set", "alarm_set", "weather")


class Vad:
    """Silero through sherpa-onnx: a decision every 32 ms, about 0.1 ms of work each."""

    def __init__(self, threshold: float = 0.5):
        import sherpa_onnx as so

        from core import voice_gate as vg
        if not vg.VAD_MODEL.exists():
            vg.ensure_models()
        self._v = so.VoiceActivityDetector(so.VadModelConfig(silero_vad=so.SileroVadModelConfig(
            model=str(vg.VAD_MODEL), threshold=threshold, min_silence_duration=0.05, min_speech_duration=0.06, window_size=WINDOW),
            sample_rate=RATE, num_threads=1), buffer_size_in_seconds=10)

    def __call__(self, x: np.ndarray) -> bool:
        self._v.accept_waveform(x)
        while not self._v.empty():
            self._v.pop()
        return bool(self._v.is_speech_detected())


class VoiceCheck:
    """The enrolled voice print (core/voice_gate.py), asked about one whole sentence."""

    def __init__(self):
        from core import voice_gate as vg
        self.print = vg.VoicePrint.load()
        self._vg, self._ext = vg, None
        if self.print is not None:
            import sherpa_onnx as so
            self._ext = so.SpeakerEmbeddingExtractor(so.SpeakerEmbeddingExtractorConfig(model=str(vg.SPEAKER_MODEL), num_threads=2))

    @property
    def enrolled(self) -> bool:
        return self._ext is not None

    def likeness(self, x: np.ndarray) -> float | None:
        if self._ext is None or len(x) < OWN_VOICE_S * RATE:
            return None
        n = int(self._vg.EMBED_S * RATE)
        x = x[-n:] if len(x) >= n else np.tile(x, n // len(x) + 1)[:n]
        st = self._ext.create_stream()
        st.accept_waveform(RATE, x)
        st.input_finished()
        return float(self.print.similarity(np.asarray(self._ext.compute(st), np.float32)))


def parakeet(pcm: np.ndarray) -> tuple[str, float]:
    r = native.part("ears").ask("hear", pcm.tobytes(), timeout=10.0)
    return str(r.get("text") or "").strip(), float(r.get("confidence") or 0.0)


UNSURE = 0.55


def transcribe(pcm: np.ndarray, hear=parakeet) -> tuple[str, float]:
    """Parakeet; when it is unsure, Whisper, which also knows Arabic, Turkish and 90 others."""
    text, sure = hear(pcm)
    if sure >= UNSURE or len(pcm) < RATE // 2:
        return text, sure
    try:
        other, conf, lang = whisper(pcm)
    except Exception as exc:
        print(f"[Ears] whisper: {exc}")
        return text, sure
    return (other, conf) if other and (lang != "en" or conf > sure) else (text, sure)


_whisper = None
_whisper_lock = threading.Lock()


def whisper(pcm: np.ndarray) -> tuple[str, float, str]:
    """(text, how sure, language). The multilingual base model, loaded the first time it is needed."""
    global _whisper
    with _whisper_lock:
        if _whisper is None:
            from faster_whisper import WhisperModel
            _whisper = WhisperModel("base", device="cpu", compute_type="int8")
        segs, info = _whisper.transcribe(pcm.astype(np.float32) / 32768, beam_size=1, condition_on_previous_text=False)
        segs = list(segs)
    sure = float(np.mean([np.exp(s.avg_logprob) for s in segs])) if segs else 0.0
    return " ".join(s.text.strip() for s in segs).strip(), sure, info.language


def free_whisper() -> None:
    global _whisper
    with _whisper_lock:
        _whisper = None


class Ears:
    def __init__(self, on_final: Callable[[Heard], None], on_partial: Callable[[str], None] = lambda t: None,
                 on_start: Callable[[], None] = lambda: None, hear=transcribe, quick=parakeet, vad=None, turn=None, check=None,
                 clock=time.monotonic):
        self.on_final, self.on_partial, self.on_start = on_final, on_partial, on_start
        self._hear, self._quick, self._clock = hear, quick, clock
        self._vad, self._turn, self._check = vad, turn, check
        self._q: queue.Queue = queue.Queue(maxsize=400)
        self._rest = np.zeros(0, np.int16)
        self._clear()
        self._pre = np.zeros(0, np.int16)
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()

    def _clear(self) -> None:
        self._in = False
        self._said: list[np.ndarray] = []
        self._n = self._voiced = self._quiet = 0
        self._last_voice = 0.0
        self._partial_at = 0
        self._tried = False                          # this pause has been judged already
        self._kept: tuple[str, float] | None = None

    # ── lifetime ───────────────────────────────────────────────────────────
    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, daemon=True, name="ears")
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def feed(self, pcm: bytes) -> None:
        try:
            self._q.put_nowait((np.frombuffer(pcm, np.int16), self._clock()))
        except queue.Full:
            pass                                     # a stalled Mac drops sound, never memory

    def drop(self) -> None:
        """Forget what is being said now (the microphone was muted)."""
        self._q.put((None, 0.0))

    def _run(self) -> None:
        if self._vad is None:
            self._vad = Vad()
        if self._turn is None:
            try:
                from core.voice import turn
                self._turn = turn.Turn().finished if turn.fetch() else None
            except Exception as exc:
                print(f"[Ears] no end-of-turn model ({exc}); using silence")
        if self._check is None:
            try:
                self._check = VoiceCheck()
            except Exception as exc:
                print(f"[Ears] no voice check ({exc})")
        while not self._stop.is_set():
            try:
                x, at = self._q.get(timeout=0.2)
            except queue.Empty:
                continue
            if x is None:
                self._clear()
                continue
            try:
                self.step(x, at)
            except native.Unavailable as exc:
                print(f"[Ears] {exc}")
                self._clear()
            except Exception as exc:
                print(f"[Ears] {type(exc).__name__}: {exc}")
                self._clear()

    # ── one block ──────────────────────────────────────────────────────────
    def step(self, x: np.ndarray, at: float) -> None:
        buf = np.concatenate([self._rest, x])
        n = len(buf) // WINDOW * WINDOW
        self._rest = buf[n:]
        for i in range(0, n, WINDOW):
            self._window(buf[i:i + WINDOW], at)

    def _window(self, w: np.ndarray, at: float) -> None:
        voice = self._vad(w.astype(np.float32) / 32768)
        if not self._in:
            if not voice:
                self._pre = np.concatenate([self._pre, w])[-int(PRE_ROLL_S * RATE):]
                return
            self._clear()
            self._in = True
            self._said, self._n = [self._pre], len(self._pre)
            self._pre = np.zeros(0, np.int16)
            self.on_start()
        self._said.append(w)
        self._n += WINDOW
        if voice:
            self._voiced += WINDOW
            self._quiet, self._last_voice, self._tried, self._kept = 0, at, False, None
            if self._n - self._partial_at >= PARTIAL_EVERY_S * RATE and self._q.qsize() < 12:
                self._partial_at = self._n
                text, _ = self._quick(np.concatenate(self._said))
                if text:
                    self.on_partial(text)
            if self._n > LONGEST_S * RATE:
                self._finish()
            return
        self._quiet += WINDOW
        whole = self._kept is not None and not unfinished(self._kept[0]) and (
            re.search(r"[.?!]\W*$", self._kept[0]) or is_command(self._kept[0]) or is_enough(self._kept[0]))
        # The ending did not sound final, but the words are a whole sentence: half a second is enough.
        short = self._kept is not None and fragment(self._kept[0])
        if self._quiet >= (FRAGMENT_S if short else SECOND_LOOK_S if whole else LONGEST_QUIET_S) * RATE:
            self._finish()
        elif self._quiet >= QUIET_S * RATE and not self._tried:
            self._tried = True
            audio = np.concatenate(self._said)
            self._kept = self._hear(audio)
            if self._kept[0]:
                self.on_partial(self._kept[0])
            if unfinished(self._kept[0]) or fragment(self._kept[0]):
                return
            if is_command(self._kept[0]):            # nothing more to wait for
                self._finish()
                return
            if more_likely(self._kept[0]):
                return
            if self._turn is not None and self._turn(audio.astype(np.float32) / 32768) < 0.5:
                return
            self._finish()

    def _finish(self) -> None:
        audio = np.concatenate(self._said)
        voiced, kept, ended = self._voiced, self._kept, self._last_voice
        self._clear()
        self._pre = audio[-int(PRE_ROLL_S * RATE) // 2:]
        if voiced < SHORTEST_S * RATE:
            return                                   # a click or a cough
        text, sure = kept or self._hear(audio)
        if not re.search(r"\w", text):
            return
        mine = self._check.likeness(audio.astype(np.float32) / 32768) if self._check is not None else None
        self.on_final(Heard(text, sure, ended, self._clock(), len(audio) / RATE, mine, audio))
