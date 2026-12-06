"""Only your voice reaches the assistant.

"Noise cancellation" is the wrong tool for the problem people actually have.
A denoiser strips hiss and fans; it does nothing about the television, the
person on the phone in the next room, or a housemate answering a question
that was aimed at you. Those are voices, and a denoiser keeps voices.

What works is a *voice print*. You speak for a quarter of a minute once; a
speaker-embedding model turns that into a vector that is stable across what
you say, how tired you are, and what microphone you are on. From then on the
microphone is a gate: a voice-activity detector finds speech, the embedding
model asks "is this the enrolled speaker?", and only audio that passes is
sent. Everything else -- other people, the TV, the room itself -- is replaced
by silence of the same length, so the assistant's own turn detector sees a
quiet room rather than a gap in the timeline.

Three properties are load bearing:

* **Correction, not just filtering.** The first verdict needs about half a
  second of speech. Rather than leak that half-second (the assistant would
  start answering a stranger) the gate holds it, decides, and then releases
  the whole thing as one burst. Your first sentence arrives ~0.5 s late and
  is otherwise untouched; a stranger's first sentence never arrives.
* **Continuous re-checking.** Once open, the gate keeps asking every third of
  a second, and once closed it keeps asking too -- so you can cut in over
  somebody else, and somebody else cannot ride in behind you.
* **Fail open.** No print enrolled, models missing, sherpa not installed: the
  gate passes audio through untouched and says so once. A microphone that
  silently stops working is worse than one that hears everybody.

The models are Silero VAD and WeSpeaker's CAM++ (VoxCeleb), both ONNX and
run through sherpa-onnx on the CPU: ~4 ms per second of audio for the VAD
and ~12 ms per verdict on an Apple M-series, well inside a 64 ms mic block.
"""
from __future__ import annotations

import json
import math
import queue
import threading
import time
import urllib.request
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import numpy as np

BASE_DIR = Path(__file__).resolve().parent.parent
CONFIG_DIR = BASE_DIR / "config"
MODEL_DIR = CONFIG_DIR / "models" / "voice"
VAD_MODEL = MODEL_DIR / "silero_vad.onnx"
SPEAKER_MODEL = MODEL_DIR / "speaker_campp.onnx"
PRINT_FILE = CONFIG_DIR / "voice_print.npz"

MODEL_URLS = {
    VAD_MODEL: "https://github.com/k2-fsa/sherpa-onnx/releases/download/"
               "asr-models/silero_vad.onnx",
    SPEAKER_MODEL: "https://github.com/k2-fsa/sherpa-onnx/releases/download/"
                   "speaker-recongition-models/wespeaker_en_voxceleb_CAM%2B%2B.onnx",
}

SAMPLE_RATE = 16_000
_VAD_WINDOW = 512                      # samples per Silero step

# ── timing, all in milliseconds ─────────────────────────────────────────────
LOOKBACK_MS = 300      # audio kept from before the VAD noticed speech started
MIN_SPEECH_MS = 500    # speech needed before the first verdict is attempted
SURE_SPEECH_MS = 1000  # an ambiguous first verdict keeps holding until this
HOLD_MAX_MS = 1200     # ...but never hold longer than this before deciding
BLIP_MS = 250          # less speech than this is a cough or a click, not a word
SHORT_END_MS = 200     # silence that ends a short reply ("yes", "stop") so it is judged now
# Once the gate has opened for you, you are in a conversation: for TRUST_S
# after your last accepted speech (or after JARVIS last spoke to you), a new
# sentence passes straight through -- no hold -- and is re-checked on the fly
# like any open gate, so somebody else still gets cut off within ~0.7 s.
# This is what makes follow-ups ("and tomorrow?", "stop", "yes") instant.
TRUST_S = 30.0
CHECK_EVERY_MS = 350   # how often an open or rejecting gate re-verifies
HANGOVER_MS = 600      # silence after your speech before the gate closes
WINDOW_S = 2.0         # how much recent speech each verdict looks at

# The embedding model is length-sensitive: the same voice in a 1 s clip and a
# 3 s clip lands in different places (measured: cosine 0.38 between them).
# Every embedding -- enrolment and verdict alike -- is therefore taken over
# exactly EMBED_S seconds, with shorter speech tiled to fill the window.
EMBED_S = 2.0
ENROLL_SPEECH_S = 15   # seconds of *speech* (not wall clock) an enrolment needs
ENROLL_TIMEOUT_S = 75


def _cos(a: np.ndarray, b: np.ndarray) -> float:
    na, nb = float(np.linalg.norm(a)), float(np.linalg.norm(b))
    if na < 1e-9 or nb < 1e-9:
        return 0.0
    return float(np.dot(a, b) / (na * nb))


# ── the print on disk ───────────────────────────────────────────────────────

@dataclass
class VoicePrint:
    name: str
    embeddings: np.ndarray          # (n, dim) one per enrolment chunk
    mean: np.ndarray                # (dim,)
    open_threshold: float           # similarity needed to open the gate
    close_threshold: float          # ...and below which it closes again
    created: str = ""
    self_similarity: float = 0.0    # how consistent the enrolment chunks were

    def similarity(self, emb: np.ndarray) -> float:
        """How much `emb` sounds like the enrolled speaker.

        Mostly the distance to the centroid, but the nearest enrolment chunk
        gets a vote too: a print recorded across several tones of voice is a
        cloud, not a point, and a verdict taken at its edge is still inside.
        """
        centre = _cos(emb, self.mean)
        if len(self.embeddings):
            nearest = max(_cos(emb, e) for e in self.embeddings)
            return 0.7 * centre + 0.3 * nearest
        return centre

    def save(self, path: Path | None = None) -> Path:
        path = path or PRINT_FILE
        path.parent.mkdir(parents=True, exist_ok=True)
        np.savez_compressed(
            path, embeddings=self.embeddings.astype(np.float32),
            mean=self.mean.astype(np.float32),
            meta=np.array(json.dumps({
                "name": self.name, "open": self.open_threshold,
                "close": self.close_threshold, "created": self.created,
                "self_similarity": self.self_similarity,
            })),
        )
        return path

    @classmethod
    def load(cls, path: Path | None = None) -> "VoicePrint | None":
        path = path or PRINT_FILE
        if not path.exists():
            return None
        try:
            blob = np.load(path, allow_pickle=True)
            meta = json.loads(str(blob["meta"]))
            return cls(
                name=meta.get("name", "you"), embeddings=blob["embeddings"],
                mean=blob["mean"], open_threshold=float(meta["open"]),
                close_threshold=float(meta["close"]),
                created=meta.get("created", ""),
                self_similarity=float(meta.get("self_similarity", 0.0)),
            )
        except Exception as exc:
            print(f"[VoiceLock] Could not read voice print: {exc}")
            return None


def build_print(name: str, chunks: list[np.ndarray],
                open_threshold: float | None = None) -> VoicePrint:
    """Fit thresholds to how consistent the enrolment itself was.

    A voice that embeds the same way in every chunk earns a tight threshold;
    one that wanders (a cold, a sigh, a laugh in the middle) gets more room.
    Either way the open threshold sits well above what a different speaker
    scores against this model, which on VoxCeleb is typically 0.1-0.35.
    """
    embs = np.stack(chunks).astype(np.float32)
    mean = embs.mean(axis=0)
    self_sims = [_cos(e, mean) for e in embs]
    self_sim = float(np.percentile(self_sims, 15)) if len(self_sims) > 1 else 0.8
    if open_threshold is None:
        open_threshold = min(0.68, max(0.42, self_sim - 0.12))
    close_threshold = max(0.30, open_threshold - 0.13)
    return VoicePrint(
        name=name, embeddings=embs, mean=mean,
        open_threshold=float(open_threshold), close_threshold=float(close_threshold),
        created=time.strftime("%Y-%m-%d %H:%M"), self_similarity=self_sim,
    )


# ── models ──────────────────────────────────────────────────────────────────

def models_present() -> bool:
    return all(p.exists() and p.stat().st_size > 0 for p in MODEL_URLS)


def ensure_models(log: Callable[[str], None] | None = print) -> bool:
    """Fetch the two ONNX models once (~30 MB). False if it cannot be done."""
    for path, url in MODEL_URLS.items():
        if path.exists() and path.stat().st_size > 0:
            continue
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            if log:
                log(f"[VoiceLock] Downloading {path.name} ...")
            tmp = path.with_suffix(".partial")
            urllib.request.urlretrieve(url, tmp)  # noqa: S310 - fixed https URLs
            tmp.replace(path)
        except Exception as exc:
            if log:
                log(f"[VoiceLock] Could not fetch {path.name}: {exc}")
            return False
    return True


def _load_engines():
    """(vad, extractor) or raise. Kept separate so the failure is one line."""
    import sherpa_onnx as so

    vad = so.VoiceActivityDetector(
        so.VadModelConfig(
            silero_vad=so.SileroVadModelConfig(
                model=str(VAD_MODEL), threshold=0.5,
                # Short, so the gate notices speech quickly; the gate has its
                # own, longer notion of when a turn is over.
                min_silence_duration=0.25, min_speech_duration=0.12,
                window_size=_VAD_WINDOW,
            ),
            sample_rate=SAMPLE_RATE, num_threads=1,
        ),
        buffer_size_in_seconds=30,
    )
    ext = so.SpeakerEmbeddingExtractor(
        so.SpeakerEmbeddingExtractorConfig(model=str(SPEAKER_MODEL), num_threads=2)
    )
    return vad, ext


# ── the gate ────────────────────────────────────────────────────────────────

CLOSED, PENDING, OPEN, REJECT = "closed", "pending", "open", "reject"


class VoiceGate:
    """Sits between the microphone callback and whatever sends audio on.

    `feed()` is called from the audio thread with int16 PCM and returns at
    once; a worker thread runs the detector and the embedding model and hands
    the gated audio -- real bytes, or an equal length of silence -- to
    `on_output` in order. Nothing is ever reordered or dropped, only muted.
    """

    def __init__(
        self,
        on_output: Callable[[bytes], None],
        speaking_fn: Callable[[], bool] | None = None,
        sample_rate: int = SAMPLE_RATE,
        enabled: bool = True,
        log: Callable[[str], None] | None = None,
    ):
        self._out = on_output
        self._speaking = speaking_fn or (lambda: False)
        self._log = log or (lambda m: print(f"[VoiceLock] {m}"))
        self.sample_rate = sample_rate
        if sample_rate != SAMPLE_RATE:
            raise ValueError("the voice models are 16 kHz; resample first")

        self.enabled = enabled
        self.print: VoicePrint | None = VoicePrint.load()
        self._vad = None
        self._ext = None
        self._ready = False
        self._init_error = ""
        self._init_engines()

        self.state = CLOSED
        self.last_similarity = 0.0
        self.stats = {"opened": 0, "rejected": 0, "passed_s": 0.0, "muted_s": 0.0}

        ms = lambda v: int(v * sample_rate / 1000)     # noqa: E731
        self._lookback_n = ms(LOOKBACK_MS)
        self._min_speech_n = ms(MIN_SPEECH_MS)
        self._hold_max_n = ms(HOLD_MAX_MS)
        self._check_every_n = ms(CHECK_EVERY_MS)
        self._hangover_n = ms(HANGOVER_MS)
        self._window_n = int(WINDOW_S * sample_rate)
        self._sure_speech_n = ms(SURE_SPEECH_MS)
        self._blip_n = ms(BLIP_MS)
        self._short_end_n = ms(SHORT_END_MS)
        self._trust_until = 0.0     # monotonic; see TRUST_S
        self.clock = time.monotonic
        self._embed_n = int(EMBED_S * sample_rate)

        self._raw_tail: deque[np.ndarray] = deque()      # last LOOKBACK_MS of raw
        self._raw_tail_n = 0
        self._vad_rem = np.zeros(0, dtype=np.float32)    # partial VAD window
        self._speech = np.zeros(0, dtype=np.float32)     # recent speech audio
        self._held: list[np.ndarray] = []
        self._held_n = 0
        self._speech_n = 0          # speech samples seen in this episode
        self._since_check = 0
        self._silence_n = 0
        self._misses = 0

        self._enroll: dict | None = None
        self._q: queue.Queue = queue.Queue()
        self._stop = threading.Event()
        self._thread = threading.Thread(
            target=self._run, name="voice-gate", daemon=True
        )
        self._thread.start()

    # -- setup

    def _init_engines(self) -> None:
        if not models_present():
            # Somebody has enrolled on this machine, so the models are wanted;
            # fetch them now rather than run a session with the lock silently
            # off. Without a print there is nothing to lock to, so nothing is
            # downloaded until the first enrolment asks for it.
            if self.print is None or not ensure_models(self._log):
                self._init_error = "voice models not downloaded"
                return
        try:
            self._vad, self._ext = _load_engines()
            self._ready = True
        except Exception as exc:
            self._init_error = f"sherpa-onnx unavailable: {exc}"

    @property
    def ready(self) -> bool:
        return self._ready

    @property
    def active(self) -> bool:
        """Is audio actually being gated right now?"""
        return self.enabled and self._ready and self.print is not None

    def why_inactive(self) -> str:
        if not self.enabled:
            return "switched off"
        if not self._ready:
            return self._init_error or "models not loaded"
        if self.print is None:
            return "no voice enrolled"
        return ""

    def status(self) -> str:
        if self.active:
            p = self.print
            return (f"locked to {p.name} (enrolled {p.created}, open at "
                    f"{p.open_threshold:.2f}); state {self.state}, "
                    f"last match {self.last_similarity:.2f}; "
                    f"{self.stats['opened']} opened, {self.stats['rejected']} rejected")
        return f"passing everything through: {self.why_inactive()}"

    def close(self) -> None:
        self._stop.set()

    # -- audio thread side

    def feed(self, pcm: bytes) -> None:
        self._q.put(pcm)

    # -- worker

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                pcm = self._q.get(timeout=0.2)
            except queue.Empty:
                continue
            try:
                self._step(pcm)
            except Exception as exc:
                # A bug in the gate must never cost the user their microphone.
                self._log(f"gate error, passing audio through: {exc}")
                self._emit(pcm)

    def _emit(self, pcm: bytes) -> None:
        try:
            self._out(pcm)
        except Exception:
            pass

    def _silence(self, n_samples: int) -> bytes:
        return bytes(n_samples * 2)

    def _step(self, pcm: bytes) -> None:
        block = np.frombuffer(pcm, dtype=np.int16)
        n = len(block)
        if n == 0:
            return

        if not self.active and self._enroll is None:
            self._emit(pcm)
            return

        f = block.astype(np.float32) / 32768.0
        speech = self._vad_step(f)

        # Keep the raw tail so speech the VAD was slow to notice is not lost.
        self._raw_tail.append(f)
        self._raw_tail_n += n
        while self._raw_tail_n - len(self._raw_tail[0]) >= self._lookback_n:
            self._raw_tail_n -= len(self._raw_tail.popleft())

        if self._enroll is not None:
            self._enroll_step(f, speech, n)
            self._emit(self._silence(n))
            return

        if speech:
            self._speech = np.concatenate([self._speech, f])[-self._window_n * 2:]

        if self.state == CLOSED:
            if speech and self._trusted():
                # Mid-conversation with you: no hold. Release the lookback and
                # this block now and let the running checks police it.
                self.state = OPEN
                self._misses = 0
                self._since_check = 0
                self._silence_n = 0
                self._speech = f.copy()
                self.stats["opened"] += 1
                self.stats["trusted"] = self.stats.get("trusted", 0) + 1
                burst = np.concatenate(list(self._raw_tail))
                self._emit(self._to_pcm(burst))
                self.stats["passed_s"] += len(burst) / self.sample_rate
                return
            if speech:
                self.state = PENDING
                # Onset: start the held buffer with the lookback, which is
                # the first syllable the detector had not yet caught.
                self._held = list(self._raw_tail)
                self._held_n = self._raw_tail_n
                self._speech_n = n
                self._speech = f.copy()
                self._silence_n = 0
                self._emit(self._silence(n))
                return
            self._emit(self._silence(n))
            self.stats["muted_s"] += n / self.sample_rate
            return

        if self.state == PENDING:
            self._held.append(f)
            self._held_n += n
            if speech:
                self._speech_n += n
                self._silence_n = 0
            else:
                self._silence_n += n
            enough = self._speech_n >= self._min_speech_n
            # A short reply that has finished is judged now rather than
            # thrown away: "yes", "no" and "stop" are a few hundred ms.
            ended = not speech and self._speech_n >= self._blip_n \
                and self._silence_n >= self._short_end_n
            expired = self._held_n >= self._hold_max_n
            if not (enough or ended or expired):
                self._emit(self._silence(n))
                return
            if self._speech_n < self._blip_n:
                # A cough, a door, a blip: too little speech to judge, and
                # nothing the assistant should have heard anyway.
                self._reset(CLOSED)
                self._emit(self._silence(n))
                return
            sim = self._verify()
            ambiguous = self.print.close_threshold <= sim < self.print.open_threshold
            if ambiguous and self._speech_n < self._sure_speech_n and not expired and not ended:
                # Not clearly you, not clearly someone else. Another half
                # second of speech makes the embedding far more reliable,
                # and holding is cheaper than either mistake.
                self._emit(self._silence(n))
                return
            if sim >= self.print.open_threshold:
                self.state = OPEN
                self._misses = 0
                self._since_check = 0
                self._trust()
                self.stats["opened"] += 1
                # Release everything held as one burst: your first half
                # second, late but whole.
                burst = np.concatenate(self._held)
                self._emit(self._to_pcm(burst))
                self.stats["passed_s"] += len(burst) / self.sample_rate
            else:
                self.state = REJECT
                self._since_check = 0
                self._misses = 0
                self.stats["rejected"] += 1
                self.stats["muted_s"] += self._held_n / self.sample_rate
                self._emit(self._silence(n))
            self._held, self._held_n = [], 0
            return

        if self.state == OPEN:
            self._emit(pcm)
            self.stats["passed_s"] += n / self.sample_rate
            if speech:
                self._silence_n = 0
                self._since_check += n
                if self._since_check >= self._check_every_n:
                    self._since_check = 0
                    sim = self._verify()
                    if sim < self.print.close_threshold:
                        self._misses += 1
                        if self._misses >= 2:
                            # Two checks in a row: somebody else has the
                            # floor. Stop passing; keep listening for you --
                            # and end the conversation's trust.
                            self.state = REJECT
                            self._since_check = 0
                            self._misses = 0
                            self._trust_until = 0.0
                            self._speech = self._speech[-self._window_n // 2:]
                    else:
                        self._misses = 0
                        self._trust()
            else:
                self._silence_n += n
                if self._silence_n >= self._hangover_n:
                    self._reset(CLOSED)
            return

        if self.state == REJECT:
            self._emit(self._silence(n))
            self.stats["muted_s"] += n / self.sample_rate
            if speech:
                self._silence_n = 0
                self._since_check += n
                if self._since_check >= self._check_every_n:
                    self._since_check = 0
                    # Judge on recent speech only, so the stranger's voice
                    # earlier in the window cannot outvote yours now -- and
                    # demand two passes in a row, because a short window is
                    # the noisiest verdict the model gives and reopening for
                    # a stranger is the worse mistake.
                    sim = self._verify(recent_n=int(1.5 * self.sample_rate))
                    if sim >= self.print.open_threshold:
                        self._misses += 1          # here: consecutive passes
                        if self._misses >= 2:
                            self.state = OPEN
                            self._misses = 0
                            self._trust()
                            self.stats["opened"] += 1
                    else:
                        self._misses = 0
            else:
                self._silence_n += n
                if self._silence_n >= self._hangover_n:
                    self._reset(CLOSED)
            return

    def _trust(self) -> None:
        self._trust_until = self.clock() + TRUST_S

    def _trusted(self) -> bool:
        return self.clock() < self._trust_until

    def assistant_speaking(self, started: bool) -> None:
        """JARVIS began / finished a reply. An answer to you keeps the
        conversation open: if you were trusted when it started, the window
        runs on from when it ends, however long the answer was."""
        now = self.clock()
        if started:
            self._trusted_at_reply = now < self._trust_until
        elif getattr(self, "_trusted_at_reply", False):
            self._trust_until = max(self._trust_until, now + TRUST_S)
            self._trusted_at_reply = False

    def _reset(self, state: str) -> None:
        self.state = state
        self._held, self._held_n = [], 0
        self._speech = np.zeros(0, dtype=np.float32)
        self._speech_n = 0
        self._silence_n = 0
        self._since_check = 0
        self._misses = 0

    def _vad_step(self, f: np.ndarray) -> bool:
        buf = np.concatenate([self._vad_rem, f])
        i = 0
        while i + _VAD_WINDOW <= len(buf):
            self._vad.accept_waveform(buf[i:i + _VAD_WINDOW])
            i += _VAD_WINDOW
        self._vad_rem = buf[i:]
        # The detector also queues finished segments; they are not used here
        # but must be drained or the buffer fills.
        while not self._vad.empty():
            self._vad.pop()
        return bool(self._vad.is_speech_detected())

    def _embed(self, audio: np.ndarray) -> np.ndarray:
        audio = self._fixed_len(audio)
        st = self._ext.create_stream()
        st.accept_waveform(self.sample_rate, audio)
        st.input_finished()
        return np.asarray(self._ext.compute(st), dtype=np.float32)

    def _verify(self, recent_n: int | None = None) -> float:
        audio = self._speech[-(recent_n or self._window_n):]
        if len(audio) < self.sample_rate // 4:
            return 0.0
        sim = self.print.similarity(self._embed(audio))
        self.last_similarity = sim
        return sim

    def _fixed_len(self, audio: np.ndarray) -> np.ndarray:
        """Exactly EMBED_S seconds: the tail of longer audio, shorter tiled."""
        n = self._embed_n
        if len(audio) >= n:
            return audio[-n:]
        if len(audio) == 0:
            return np.zeros(n, dtype=np.float32)
        return np.tile(audio, int(math.ceil(n / len(audio))))[:n]

    @staticmethod
    def _to_pcm(f: np.ndarray) -> bytes:
        return (np.clip(f, -1.0, 1.0) * 32767.0).astype(np.int16).tobytes()

    # -- enrolment

    def enroll(self, name: str = "you", speech_seconds: float = ENROLL_SPEECH_S,
               beep: bool = True, timeout: float = ENROLL_TIMEOUT_S) -> dict:
        """Record the enrolled speaker from the live microphone.

        Blocks until `speech_seconds` of actual speech have been heard, then
        fits the print and arms the gate with it. While it runs, the audio
        that would have gone to the assistant is silence: the person is
        talking to the recorder, not to Jarvis.

        With `beep`, waits for the assistant to finish talking, beeps, records,
        beeps again -- so the spoken instruction "say a few sentences after
        the tone" is literally what happens.
        """
        if not self._ready:
            if not ensure_models(self._log):
                return {"ok": False, "error": self._init_error or "models missing"}
            self._init_engines()
            if not self._ready:
                return {"ok": False, "error": self._init_error}

        deadline = time.monotonic() + timeout
        while self._speaking() and time.monotonic() < deadline:
            time.sleep(0.05)

        # Armed before the beep, so anyone who starts talking over it is
        # recorded rather than sent on to the assistant.
        done = threading.Event()
        self._enroll = {
            "buf": [], "n": 0, "need": int(speech_seconds * self.sample_rate),
            "done": done, "started": time.monotonic(),
        }
        self._log(f"enrolling {name}: speak naturally for ~{int(speech_seconds)}s")
        if beep:
            _beep(880, 0.15)
        done.wait(timeout)
        job, self._enroll = self._enroll, None

        if beep:
            _beep(660, 0.12)
        audio = np.concatenate(job["buf"]) if job["buf"] else np.zeros(0, np.float32)
        have = len(audio) / self.sample_rate
        if have < 4.0:
            return {"ok": False, "error": f"only heard {have:.1f}s of speech; "
                                          "try again somewhere quieter"}

        # 2 s chunks, 1 s apart: enough per chunk for a stable embedding,
        # enough chunks to measure how consistent the speaker is.
        step, size = self.sample_rate, 2 * self.sample_rate
        chunks = [self._embed(audio[i:i + size])
                  for i in range(0, max(1, len(audio) - size + 1), step)]
        vp = build_print(name, chunks)
        vp.save()
        self.print = vp
        self._reset(CLOSED)
        self._log(f"enrolled {name}: {have:.0f}s of speech, {len(chunks)} chunks, "
                  f"self-similarity {vp.self_similarity:.2f}, "
                  f"open at {vp.open_threshold:.2f}")
        return {
            "ok": True, "name": name, "seconds": round(have, 1),
            "chunks": len(chunks), "self_similarity": round(vp.self_similarity, 3),
            "open_threshold": round(vp.open_threshold, 3),
            "path": str(PRINT_FILE),
        }

    def _enroll_step(self, f: np.ndarray, speech: bool, n: int) -> None:
        job = self._enroll
        if job is None:
            return
        if speech:
            job["buf"].append(f)
            job["n"] += n
        if job["n"] >= job["need"]:
            job["done"].set()

    def forget(self) -> None:
        self.print = None
        try:
            PRINT_FILE.unlink()
        except FileNotFoundError:
            pass
        self._reset(CLOSED)


def _beep(freq: float, seconds: float) -> None:
    """A short tone on the default output. Best effort."""
    try:
        import sounddevice as sd
        t = np.arange(int(SAMPLE_RATE * seconds)) / SAMPLE_RATE
        env = np.minimum(1.0, np.minimum(t, seconds - t) / 0.02)
        tone = (0.25 * np.sin(2 * math.pi * freq * t) * env).astype(np.float32)
        sd.play(tone, SAMPLE_RATE, blocking=True)
    except Exception:
        pass
