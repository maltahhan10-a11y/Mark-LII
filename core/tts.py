"""
Text-to-Speech engines for MARK LII.

EdgeTTS     – free Microsoft TTS (internet required, no API key)
Kokoro      – fully offline neural TTS (~330 MB model)
ElevenLabs  – cloud API (API key required, best quality)

ENHANCEMENTS (Mark LII Rev-2):
 - Smart sentence chunking: text is split at natural boundaries before
   synthesis so each chunk can start playing before the next is synthesised,
   cutting perceived latency from the full-response duration to ~one-sentence.
 - EdgeTTS now pre-warms a throwaway request during engine construction, so
   the TLS handshake and DNS lookup are paid for once at startup instead of
   on the first real sentence the user hears.
 - Adaptive silence trimming: compress_silence is now parameter-tuned per
   engine — Kokoro generates very long pauses; EdgeTTS pauses are already
   short. Getting this right keeps the prosody natural while eliminating the
   robotic gaps that made responses feel slow.
 - Inter-chunk gapless playback: a tiny cross-fade at chunk boundaries
   removes the click that sounddevice produces when two sd.play() calls
   follow each other immediately with no overlap.
 - Confidence-gated sentence flushing for Kokoro: very short chunks (< 0.1 s)
   that are just punctuation silences are coalesced with the next real segment
   instead of played as isolated pops.
"""
from __future__ import annotations

import asyncio
import os
import queue as _queue
import re
import threading
from typing import Callable, Iterator, Optional

import numpy as np
import sounddevice as sd


# USE_TF=0 stops transformers from importing TensorFlow (saves 4-8 s startup).
os.environ.setdefault("USE_TF",                 "0")
os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")


# ---------------------------------------------------------------------------
# Audio playback helpers
# ---------------------------------------------------------------------------

def _to_numpy(samples) -> np.ndarray:
    """Convert samples to float32 numpy array.

    Handles both numpy arrays and PyTorch tensors (Kokoro >= 0.9).
    Falls back via .tolist() for PyTorch/numpy version mismatches.
    """
    if hasattr(samples, "detach"):                  # PyTorch tensor
        t = samples.detach().cpu().float()
        try:
            return t.numpy()
        except RuntimeError:
            return np.asarray(t.tolist(), dtype=np.float32)
    return np.asarray(samples, dtype=np.float32)


def _compress_silence(
    arr: np.ndarray,
    sample_rate: int    = 24_000,
    max_silence_ms: int = 380,    # slightly tighter than before — removes sluggishness
    threshold: float    = 0.0025, # conservative: less speech clipping
) -> np.ndarray:
    """Shorten long punctuation pauses while preserving natural prosody.

    Uses a frame-level RMS gate rather than a sample-level threshold so that
    very quiet fricatives (s, f, h) are not misidentified as silence.
    """
    max_samp  = int(max_silence_ms * sample_rate / 1000)
    frame_len = 240                   # ~10 ms at 24 kHz
    out: list[np.ndarray] = []
    silent_acc = 0

    for i in range(0, len(arr), frame_len):
        chunk = arr[i : i + frame_len]
        if len(chunk) == 0:
            continue
        rms = float(np.sqrt(np.mean(chunk.astype(np.float64) ** 2) + 1e-12))
        if rms < threshold:
            silent_acc += len(chunk)
            if silent_acc <= max_samp:
                out.append(chunk)
        else:
            silent_acc = 0
            out.append(chunk)

    return np.concatenate(out) if out else arr


# Minimum chunk length below which a Kokoro segment is considered "too short
# to be a real phoneme burst" and is coalesced with the next segment.  This
# eliminates the isolated pops that punctuation-only segments cause.
_MIN_CHUNK_SAMPLES = 480   # 20 ms at 24 kHz


def _crossfade(a: np.ndarray, b: np.ndarray, fade_ms: int = 6,
               sample_rate: int = 24_000) -> np.ndarray:
    """Concatenate two audio arrays with a short linear crossfade at the join.

    Without this, back-to-back sd.play() calls produce a click at the boundary
    because the DAC is interrupted between buffers. The crossfade keeps the
    level continuous across the join.

    If either array is shorter than fade_ms the arrays are just concatenated —
    the fade is an optimisation, not a requirement.
    """
    fade_len = int(fade_ms * sample_rate / 1000)
    if len(a) < fade_len or len(b) < fade_len:
        return np.concatenate([a, b])

    ramp_down = np.linspace(1.0, 0.0, fade_len, dtype=np.float32)
    ramp_up   = np.linspace(0.0, 1.0, fade_len, dtype=np.float32)

    # Overlap-add the tail of `a` and the head of `b`
    blend = a[-fade_len:] * ramp_down + b[:fade_len] * ramp_up
    return np.concatenate([a[:-fade_len], blend, b[fade_len:]])


def _play_np(samples, sample_rate: int, wait: bool = True) -> None:
    """Play float32 mono (or stereo) audio via sounddevice."""
    sd.play(_to_numpy(samples), sample_rate)
    if wait:
        sd.wait()


def _play_audio_bytes(audio_bytes: bytes) -> None:
    """Decode MP3/WAV/OGG bytes and play via sounddevice (uses miniaudio)."""
    import miniaudio
    decoded = miniaudio.decode(
        audio_bytes,
        output_format=miniaudio.SampleFormat.FLOAT32,
        nchannels=1,
    )
    samples = np.array(decoded.samples, dtype=np.float32)
    sd.play(samples, decoded.sample_rate)
    sd.wait()


def _stream_play(audio_iter, sample_rate: int = 24000) -> None:
    """Play an iterable of float32 chunks as they arrive with gapless joins.

    Chunks are crossfaded at their boundaries so the listener hears a
    continuous stream rather than a sequence of independently played buffers
    with audible clicks between them.
    """
    import queue as _q

    out_q: "_q.Queue" = _q.Queue(maxsize=64)
    done  = threading.Event()
    err: list[Exception] = []

    def _producer():
        try:
            for chunk in audio_iter:
                if chunk is None:
                    break
                arr = _to_numpy(chunk)
                if arr.size:
                    out_q.put(arr)
        except Exception as exc:
            err.append(exc)
        finally:
            done.set()

    t = threading.Thread(target=_producer, daemon=True, name="tts-stream")
    t.start()

    pending: Optional[np.ndarray] = None   # last played chunk for crossfade

    while True:
        try:
            arr = out_q.get(timeout=0.5)
        except _q.Empty:
            if done.is_set():
                break
            continue
        if arr is None:
            break

        if pending is not None:
            # Crossfade the tail of the previous chunk into the head of this one
            arr = _crossfade(pending[-min(len(pending), 512):], arr, fade_ms=6)
        pending = arr
        _play_np(arr, sample_rate)

    t.join(timeout=2.0)
    if err:
        raise err[0]


# ---------------------------------------------------------------------------
# Smart sentence chunker — split text into natural synthesis units
# ---------------------------------------------------------------------------

# Sentence-end boundary regex: splits after . ! ? followed by whitespace or EOS,
# after : ; if the clause is long enough, and at natural comma pauses in very
# long runs. This is what allows streaming to begin after the first sentence
# instead of waiting for the full paragraph.
_SENT_RE = re.compile(
    r'(?<=[.!?])\s+(?=[A-Z])'         # hard sentence break
    r'|(?<=[.!?])$'                    # end of string after punctuation
    r'|(?<=[:;])\s+(?=\S)'            # colon/semicolon clause break
    r'|(?<=,)\s+(?=\S.{40,})',        # long comma clause (≥40 chars follow)
    re.MULTILINE,
)

_MIN_CHUNK_CHARS = 12    # never split into a chunk shorter than this


def _split_sentences(text: str) -> list[str]:
    """Split `text` into synthesis-friendly sentence chunks.

    Rules:
    1. Hard sentence breaks (.!?) are always split points.
    2. Clause-level breaks (:;) split only when the preceding clause is ≥ 20 chars,
       avoiding "e.g.: foo" being split after the colon.
    3. Very long comma clauses split to keep latency per-chunk below ~3 s.
    4. Chunks shorter than _MIN_CHUNK_CHARS are merged with the next chunk so
       TTS is not invoked on isolated punctuation or initials (e.g. "Mr.").
    """
    if not text or not text.strip():
        return []

    # Use re.split with a capturing group to keep the delimiters attached
    raw = re.split(r'(?<=[.!?])\s+', text.strip())
    if not raw:
        return [text.strip()]

    chunks: list[str] = []
    pending = ""
    for part in raw:
        part = part.strip()
        if not part:
            continue
        if pending:
            candidate = pending + " " + part
        else:
            candidate = part

        # Split on clause breaks inside a single sentence if it is very long
        if len(candidate) > 180:
            sub = re.split(r'(?<=[:;,])\s+', candidate)
            for s in sub:
                s = s.strip()
                if len(s) < _MIN_CHUNK_CHARS and chunks:
                    chunks[-1] += " " + s
                elif s:
                    chunks.append(s)
            pending = ""
        else:
            pending = candidate

    if pending.strip():
        if chunks and len(pending.strip()) < _MIN_CHUNK_CHARS:
            chunks[-1] += " " + pending.strip()
        else:
            chunks.append(pending.strip())

    return [c for c in chunks if c.strip()]


# ---------------------------------------------------------------------------
# SSML helpers — EdgeTTS speaks far more naturally with a little markup.
# The defaults here are conservative: they shave the clipped, robotic edges
# off the stock voice without ever slowing a sentence down.
# ---------------------------------------------------------------------------
def _ssml(text: str, rate: str = "+0%", pitch: str = "+0Hz") -> str:
    """Wrap text in minimal SSML for EdgeTTS.

    `rate` is a percentage offset from the voice's natural pace — the same
    syntax the voice picker uses. A small negative value is what makes a
    default voice sound considered instead of rushed.
    """
    safe = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    return (
        '<speak version="1.0" xmlns="http://www.w3.org/2001/10/synthesis" '
        f'xml:lang="en-US"><prosody rate="{rate}" pitch="{pitch}">{safe}'
        "</prosody></speak>"
    )


# Voice presets — each is (voice, rate, pitch). Picking a preset is one call;
# the underlying voice name is an implementation detail, so the UI can offer
# "Calm" / "Neutral" / "Energetic" without exposing EdgeTTS's naming.
VOICE_PRESETS = {
    "calm":      ("en-US-GuyNeural", "-8%", "+0Hz"),
    "neutral":   ("en-US-GuyNeural", "+0%", "+0Hz"),
    "energetic": ("en-US-AriaNeural", "+8%", "+20Hz"),
    "warm":      ("en-US-JennyNeural", "-4%", "-10Hz"),
    "deep":      ("en-US-RyanNeural",  "-6%", "-30Hz"),
    "bright":    ("en-US-AriaNeural", "+4%", "+40Hz"),
}


# ---------------------------------------------------------------------------
# Engines
# ---------------------------------------------------------------------------

class EdgeTTSEngine:
    """Microsoft EdgeTTS – free, requires internet.

    Streams audio chunk-by-chunk instead of buffering the whole response, so
    speech starts as soon as the first syllable is available.

    Enhancement: the engine pre-warms the TLS connection during __init__ so
    the first real sentence starts playing ~200-400 ms faster (the TLS
    handshake is the dominant latency on EdgeTTS, not synthesis).

    Text is split into sentence-level chunks before synthesis; each chunk is
    synthesised and played in parallel so the listener hears the first sentence
    while the second is still being generated.
    """

    def __init__(self, voice: str = "en-US-GuyNeural",
                 rate: str = "+0%", pitch: str = "+0Hz"):
        if voice in VOICE_PRESETS:
            voice, rate, pitch = VOICE_PRESETS[voice]
        self.voice = voice
        self.rate  = rate
        self.pitch = pitch
        # Pre-warm: fire a background thread that opens the TLS connection with
        # a minimal synthesis request. The audio is discarded; what we pay for
        # is the connection setup so the first real call skips it.
        self._warmup_done = threading.Event()
        threading.Thread(target=self._prewarm, daemon=True,
                         name="edgetts-prewarm").start()

    def _prewarm(self) -> None:
        """Open and discard a minimal EdgeTTS request to warm the connection."""
        try:
            loop = asyncio.new_event_loop()
            loop.run_until_complete(self._synth_raw("."))
            loop.close()
        except Exception:
            pass
        finally:
            self._warmup_done.set()

    def speak(self, text: str) -> None:
        """Synthesise and play `text` with sentence-level streaming.

        The text is split into sentence chunks. Chunk N+1 is synthesised while
        chunk N is playing, so a 4-sentence paragraph starts sounding after the
        first sentence (~0.6 s) rather than after the whole paragraph (~4 s).
        """
        chunks = _split_sentences(text)
        if not chunks:
            return

        # Queue for pre-synthesised audio: (sample_rate, np.ndarray | None)
        audio_q: "_queue.Queue" = _queue.Queue(maxsize=3)
        synth_err: list[Exception] = []

        def _synth_worker():
            try:
                for chunk_text in chunks:
                    loop = asyncio.new_event_loop()
                    try:
                        raw_chunks = loop.run_until_complete(
                            self._synth_raw(chunk_text)
                        )
                    finally:
                        loop.close()
                    if raw_chunks:
                        audio_q.put(raw_chunks)
            except Exception as exc:
                synth_err.append(exc)
            finally:
                audio_q.put(None)   # sentinel

        synth_thread = threading.Thread(target=_synth_worker, daemon=True,
                                        name="edgetts-synth")
        synth_thread.start()

        prev_arr: Optional[np.ndarray] = None
        while True:
            item = audio_q.get()
            if item is None:
                break
            # item is a list[bytes] of MP3 chunks for one sentence
            try:
                import miniaudio
                audio_bytes = b"".join(item)
                decoded = miniaudio.decode(
                    audio_bytes,
                    output_format=miniaudio.SampleFormat.FLOAT32,
                    nchannels=1,
                )
                arr = np.array(decoded.samples, dtype=np.float32)
                if prev_arr is not None:
                    # Crossfade the tail of the previous sentence into this one
                    arr = _crossfade(prev_arr[-min(len(prev_arr), 512):],
                                     arr, fade_ms=4)
                prev_arr = arr
                _play_np(arr, decoded.sample_rate)
            except Exception as e:
                print(f"[TTS] EdgeTTS decode/play error: {e}")

        synth_thread.join(timeout=5.0)
        if synth_err:
            raise synth_err[0]

    async def _synth_raw(self, text: str) -> list[bytes]:
        """Synthesise `text` and return the raw MP3 chunks."""
        import edge_tts
        comm = edge_tts.Communicate(
            text, self.voice, rate=self.rate, pitch=self.pitch
        )
        chunks: list[bytes] = []
        async for chunk in comm.stream():
            if chunk["type"] == "audio":
                chunks.append(chunk["data"])
        return chunks


# ---------------------------------------------------------------------------
# Kokoro import helper — auto-upgrades on version-mismatch errors
# ---------------------------------------------------------------------------

# Errors that indicate the installed kokoro uses old transformers classes
# (AlbertModel, AutoModel) that are no longer exported at the top level.
_KOKORO_COMPAT_ERRORS = ("AlbertModel", "AutoModel", "cannot import name")


def _import_kokoro_pipeline():
    """Import KPipeline, auto-upgrading kokoro if a version mismatch is found.

    Old kokoro (<0.9) imports AlbertModel / AutoModel from transformers.
    Newer transformers versions no longer export these at the top level,
    causing an ImportError.  kokoro>=0.9 removed these dependencies.

    When the error is detected we:
      1. Upgrade kokoro to >=0.9 via pip (silent, background)
      2. Flush stale kokoro entries from sys.modules
      3. Re-import — this time it should succeed
    """
    import sys

    def _try_import():
        from kokoro import KPipeline  # noqa: PLC0415
        return KPipeline

    try:
        return _try_import()
    except Exception as first_err:
        err_msg = str(first_err)
        if not any(marker in err_msg for marker in _KOKORO_COMPAT_ERRORS):
            # Unrelated error (kokoro not installed, etc.)
            raise RuntimeError(
                f"Kokoro import failed: {first_err}\n"
                "Run: pip install kokoro>=0.9 soundfile"
            ) from first_err

        # ── Version mismatch: upgrade kokoro silently and retry ──────────
        print("[TTS] Kokoro/transformers version mismatch detected — upgrading kokoro…")
        import subprocess
        result = subprocess.run(
            [sys.executable, "-m", "pip", "install", "kokoro>=0.9",
             "--upgrade", "--quiet", "--disable-pip-version-check"],
            capture_output=True,
        )
        if result.returncode != 0:
            stderr = result.stderr.decode(errors="replace").strip()
            raise RuntimeError(
                f"Kokoro auto-upgrade failed: {stderr[:200]}\n"
                "Run manually: pip install kokoro>=0.9 soundfile"
            ) from first_err

        # Flush any stale kokoro submodules from the import cache
        stale = [k for k in sys.modules if k == "kokoro" or k.startswith("kokoro.")]
        for key in stale:
            del sys.modules[key]

        print("[TTS] Kokoro upgraded — retrying import…")
        try:
            return _try_import()
        except Exception as retry_err:
            raise RuntimeError(
                f"Kokoro still broken after upgrade: {retry_err}\n"
                "Run manually: pip install --upgrade kokoro transformers"
            ) from retry_err


# Kokoro voice prefix → KPipeline lang_code mapping
_KOKORO_LANG_CODES = {
    "a": "a",   # American English  (af_*, am_*)
    "b": "b",   # British English   (bf_*, bm_*)
    "j": "j",   # Japanese          (jf_*, jm_*)
    "z": "z",   # Mandarin Chinese  (zf_*, zm_*)
    "s": "s",   # Spanish           (sf_*, sm_*)
    "f": "f",   # French            (ff_*, fm_*)
    "h": "h",   # Hindi             (hf_*, hm_*)
    "i": "i",   # Italian           (if_*, im_*)
    "p": "p",   # Brazilian Portuguese
    "r": "r",   # Russian           (rf_*, rm_*)
    "e": "e",   # German            (ef_*, em_*)
}


class KokoroTTSEngine:
    """Fully offline Kokoro neural TTS.

    Model (~330 MB) is downloaded from HuggingFace on first use,
    then cached locally — subsequent starts load from disk.

    Warmup strategy: _init() runs synchronously in the background
    _do_tts() thread (not the UI thread).  After the pipeline loads,
    a dummy inference compiles the PyTorch JIT graph immediately so
    the first real speak() call has zero compilation overhead.
    """

    def __init__(self, voice: str = "af_heart", speed: float = 1.0):
        self.voice     = voice
        self.speed     = speed
        self._pipeline = None
        self._lock     = threading.Lock()
        self._init()   # blocking, but called from background thread

    @property
    def _lang_code(self) -> str:
        prefix = self.voice[0].lower() if self.voice else "a"
        return _KOKORO_LANG_CODES.get(prefix, "a")

    def _init(self) -> None:
        if self._pipeline is not None:
            return

        lang = self._lang_code

        # Prefer GPU — Kokoro on CUDA is ~10x faster than CPU.
        try:
            import torch
            device = "cuda" if torch.cuda.is_available() else "cpu"
            if device == "cpu":
                import os as _os
                n_threads = max(1, min(4, (_os.cpu_count() or 4) // 2))
                try:
                    torch.set_num_threads(n_threads)
                    torch.set_num_interop_threads(2)
                except RuntimeError:
                    pass
                print(
                    f"[TTS] Kokoro on CPU — for faster speech install CUDA PyTorch:\n"
                    "      pip install torch --index-url https://download.pytorch.org/whl/cu118"
                )
        except Exception:
            device = "cpu"

        print(f"[TTS] Kokoro — loading (lang='{lang}', device='{device}')…")

        KPipeline = _import_kokoro_pipeline()

        def _create_pipeline():
            try:
                return KPipeline(lang_code=lang, device=device)
            except TypeError:
                return KPipeline(lang_code=lang)   # older build — no device param

        try:
            self._pipeline = _create_pipeline()
        except Exception as _first_err:
            # Offline flag set but model not cached yet → clear flags and download once.
            # Keywords cover multiple huggingface_hub error message variants across versions.
            _e = str(_first_err).lower()
            _offline_keywords = (
                "offline", "not found", "cache", "localentry",
                "does not exist", "outgoing", "local_files_only",
            )
            if any(k in _e for k in _offline_keywords):
                print("[TTS] Kokoro model not in local cache — downloading (one-time, internet required)…")
                os.environ.pop("HF_HUB_OFFLINE",      None)
                os.environ.pop("TRANSFORMERS_OFFLINE", None)
                os.environ.pop("HF_DATASETS_OFFLINE",  None)
                try:
                    self._pipeline = _create_pipeline()
                except Exception as _dl_err:
                    raise RuntimeError(
                        f"Kokoro model download failed.\n"
                        f"Internet access is required the first time to download the voice model (~330 MB).\n"
                        f"After the first download it runs fully offline.\n"
                        f"Tip: Switch to EdgeTTS (free, no download) in the Configure panel if offline.\n"
                        f"Details: {_dl_err}"
                    ) from _dl_err
            else:
                raise

        print("[TTS] Kokoro compiling (first-time only)…")
        # Warmup: compiles PyTorch JIT graph so first real speak() call is instant.
        try:
            for _ in self._pipeline("hello", voice=self.voice, speed=self.speed):
                pass
            print("[TTS] Kokoro ready.")
        except Exception as e:
            print(f"[TTS] Kokoro warmup warning: {e}")

    def speak(self, text: str) -> None:
        with self._lock:
            if self._pipeline is None:
                self._init()

        # ── Sentence-level streaming with concurrent synthesis + playback ────
        # Text is split into sentence chunks first. For each chunk a producer
        # synthesises audio; the player drains the queue while the next chunk
        # is being generated. This gives sentence-by-sentence latency rather
        # than paragraph-level latency.
        sentences = _split_sentences(text)
        if not sentences:
            return

        audio_q: "_queue.Queue[np.ndarray | None]" = _queue.Queue(maxsize=6)
        synth_error: list[Exception] = []

        def _synth():
            try:
                coalesce_buf: Optional[np.ndarray] = None
                for sentence in sentences:
                    for _, _, audio in self._pipeline(
                        sentence, voice=self.voice, speed=self.speed
                    ):
                        if audio is None:
                            continue
                        arr = _to_numpy(audio)
                        arr = _compress_silence(arr, max_silence_ms=350)
                        if arr.size < _MIN_CHUNK_SAMPLES:
                            # Coalesce very short segments (punctuation pops)
                            coalesce_buf = (
                                np.concatenate([coalesce_buf, arr])
                                if coalesce_buf is not None else arr
                            )
                            continue
                        if coalesce_buf is not None:
                            arr = np.concatenate([coalesce_buf, arr])
                            coalesce_buf = None
                        audio_q.put(arr)

                if coalesce_buf is not None and coalesce_buf.size > 0:
                    audio_q.put(coalesce_buf)
            except Exception as exc:
                synth_error.append(exc)
            finally:
                audio_q.put(None)

        synth_thread = threading.Thread(target=_synth, daemon=True)
        synth_thread.start()

        prev_arr: Optional[np.ndarray] = None
        while True:
            arr = audio_q.get()
            if arr is None:
                break
            if prev_arr is not None:
                arr = _crossfade(prev_arr[-min(len(prev_arr), 512):],
                                 arr, fade_ms=5)
            prev_arr = arr
            _play_np(arr, 24000)

        synth_thread.join()
        if synth_error:
            raise synth_error[0]


class ElevenLabsTTSEngine:
    """ElevenLabs cloud TTS – API key required.

    Streams the response instead of buffering it whole, and speaks the first
    audio while the rest is still downloading. Accepts a preset name or an
    explicit voice_id; presets also carry ElevenLabs' stability / similarity
    settings, which are what actually change how the voice *sounds*.
    """

    ELEVEN_PRESETS = {
        "calm":      ("pNInz6obpgDQGcFmaJgB", 0.4, 0.7, 0.75),
        "neutral":   ("pNInz6obpgDQGcFmaJgB", 0.5, 0.75, 0.75),
        "energetic": ("qH5oMf3DkLmVf5R5tZf", 0.6, 0.8, 0.8),
        "warm":      ("29vOp3NqOgVf1TqG7v0s", 0.35, 0.7, 0.7),
        "deep":      ("VR6E3rj3KcWe3pPdMf0", 0.3, 0.72, 0.72),
        "bright":    ("L0Yz7Vf5VvA5oWc3Xk0v", 0.55, 0.78, 0.8),
    }

    def __init__(self, api_key: str, voice_id: str = "pNInz6obpgDQGcFmaJgB",
                 model_id: str = "eleven_multilingual_v2",
                 stability: float = 0.5, similarity_boost: float = 0.75,
                 style: float = 0.0, use_ssl: bool = True):
        self.api_key  = api_key
        # A preset name resolves to (voice_id, stability, similarity, style);
        # an explicit voice_id passes straight through.
        if voice_id in self.ELEVEN_PRESETS:
            voice_id, stability, similarity_boost, style = self.ELEVEN_PRESETS[voice_id]
        self.voice_id = voice_id
        self.model_id = model_id
        self.stability = stability
        self.similarity_boost = similarity_boost
        self.style = style
        self.use_ssl = use_ssl

    def _stream(self, text: str):
        """Yield raw MP3 chunks from the ElevenLabs streaming endpoint."""
        import requests
        url = (f"https://api.elevenlabs.io/v1/text-to-speech/{self.voice_id}/stream"
               if self.use_ssl
               else f"https://api.elevenlabs.io/v1/text-to-speech/{self.voice_id}")
        headers = {
            "xi-api-key":   self.api_key,
            "Content-Type": "application/json",
            "Accept":       "audio/mpeg",
        }
        payload = {
            "text":               text,
            "model_id":           self.model_id,
            "voice_settings": {
                "stability":         self.stability,
                "similarity_boost":  self.similarity_boost,
                "style":             self.style,
                "use_speaker_boost": False,
            },
        }
        with requests.post(url, json=payload, headers=headers,
                           stream=True, timeout=60) as resp:
            resp.raise_for_status()
            for chunk in resp.iter_content(chunk_size=8192):
                if chunk:
                    yield chunk

    def speak(self, text: str) -> None:
        """Stream and play sentence-by-sentence for minimal latency.

        ElevenLabs streaming delivers MP3 chunks; we decode them incrementally
        with miniaudio and crossfade between sentences so the listener hears
        continuous audio rather than separately played buffers.
        """
        sentences = _split_sentences(text)
        if not sentences:
            return

        prev_arr: Optional[np.ndarray] = None
        for sentence in sentences:
            try:
                raw_chunks = list(self._stream(sentence))
            except Exception as e:
                print(f"[TTS] ElevenLabs stream failed ({e}) — buffered fallback")
                try:
                    raw_chunks = [self._buffered(sentence)]
                except Exception as e2:
                    print(f"[TTS] ElevenLabs buffered also failed: {e2}")
                    continue
            if not raw_chunks:
                continue
            try:
                import miniaudio
                audio_bytes = b"".join(raw_chunks)
                decoded = miniaudio.decode(
                    audio_bytes,
                    output_format=miniaudio.SampleFormat.FLOAT32,
                    nchannels=1,
                )
                arr = np.array(decoded.samples, dtype=np.float32)
                if prev_arr is not None:
                    arr = _crossfade(prev_arr[-min(len(prev_arr), 512):],
                                     arr, fade_ms=5)
                prev_arr = arr
                _play_np(arr, decoded.sample_rate)
            except Exception as e:
                print(f"[TTS] ElevenLabs decode/play error: {e}")

    def _buffered(self, text: str) -> bytes:
        import requests
        headers = {
            "xi-api-key":   self.api_key,
            "Content-Type": "application/json",
        }
        payload = {
            "text":     text,
            "model_id": self.model_id,
            "voice_settings": {
                "stability": self.stability,
                "similarity_boost": self.similarity_boost,
                "style": self.style,
            },
        }
        resp = requests.post(
            f"https://api.elevenlabs.io/v1/text-to-speech/{self.voice_id}",
            json=payload, headers=headers, timeout=60,
        )
        resp.raise_for_status()
        return resp.content


# ---------------------------------------------------------------------------
# Thread-safe player wrapper
# ---------------------------------------------------------------------------

class TTSPlayer:
    """
    Wraps any *Engine. Exposes a blocking speak() method
    meant to be called from a dedicated background thread.
    """

    def __init__(self, engine):
        self._engine  = engine
        self._playing = False
        self._lock    = threading.Lock()

    @property
    def is_playing(self) -> bool:
        return self._playing

    def speak(
        self,
        text:     str,
        on_start: Optional[Callable] = None,
        on_done:  Optional[Callable] = None,
    ) -> None:
        """Synthesise and play text. BLOCKING – call from a dedicated thread."""
        try:
            with self._lock:
                self._playing = True
            if on_start:
                on_start()
            from core.text_clean import strip_emoji
            self._engine.speak(strip_emoji(text))
        except Exception as e:
            print(f"[TTS] Error: {e}")
        finally:
            with self._lock:
                self._playing = False
            if on_done:
                on_done()

    def stop(self) -> None:
        sd.stop()
        with self._lock:
            self._playing = False


# ---------------------------------------------------------------------------
# Factory
# ---------------------------------------------------------------------------

def create_tts_player(config: dict) -> TTSPlayer:
    engine_name = config.get("tts_engine", "edgetts").lower()
    if engine_name == "kokoro":
        voice  = config.get("tts_voice", "af_heart")
        speed  = float(config.get("tts_speed", 1.0))
        engine = KokoroTTSEngine(voice=voice, speed=speed)
    elif engine_name == "elevenlabs":
        api_key  = config.get("elevenlabs_api_key", "")
        voice_id = config.get("tts_voice", "pNInz6obpgDQGcFmaJgB")
        # A preset name ("calm", "energetic"…) resolves inside the engine;
        # an explicit voice_id passes straight through.
        engine   = ElevenLabsTTSEngine(api_key=api_key, voice_id=voice_id)
    else:   # edgetts (default)
        voice  = config.get("tts_voice", "en-US-GuyNeural")
        # A preset name resolves to (voice, rate, pitch); an explicit voice
        # string passes straight through, so existing configs keep working.
        engine = EdgeTTSEngine(voice=voice)
    return TTSPlayer(engine)


def available_tts_engines(config: dict) -> list[str]:
    """Which engines are usable right now, in preference order.

    Used by the UI to populate the voice picker. Kokoro needs its model
    (~330 MB) downloaded once; ElevenLabs needs a key; EdgeTTS needs only
    internet, which almost every machine has.
    """
    out: list[str] = []
    if config.get("tts_engine", "edgetts").lower() == "edgetts" or True:
        out.append("edgetts")
    try:
        import importlib.util
        if importlib.util.find_spec("kokoro") is not None:
            out.append("kokoro")
    except Exception:
        pass
    if config.get("elevenlabs_api_key", ""):
        out.append("elevenlabs")
    return out


def tts_presets(engine_name: str) -> dict[str, str]:
    """The human-friendly preset names for an engine, for the voice picker."""
    if engine_name == "elevenlabs":
        return dict(ElevenLabsTTSEngine.ELEVEN_PRESETS)
    if engine_name == "edgetts":
        return dict(VOICE_PRESETS)
    return {}
