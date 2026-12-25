"""Ears, voice and brain on a Windows PC, answering the calls core/native.py's Swift helper does on a Mac.

  ears    Parakeet speech-to-text through sherpa-onnx, on the processor
  voice   Pocket TTS (Kyutai) speaking as the three voices designed for JARVIS (assets/voices/*-ref.pcm),
          or Kokoro, the same as on the Mac, until that is here; both through sherpa-onnx
  brain   Gemma 4 E2B in llama.cpp's own server, on the graphics card (Vulkan: NVIDIA, AMD or
          Intel), whose answers always fit the schema asked for

Everything is free, runs here and is downloaded once, checked against a known
fingerprint. The server listens on this computer only, wants a key made for this
run, and ends with JARVIS. "hands" is AppleScript, so it has no twin here:
core/fast and core/win call Windows directly.
"""
from __future__ import annotations

import contextlib
import functools
import hashlib
import json
import os
import queue
import re
import secrets
import shutil
import subprocess
import threading
import time
from pathlib import Path

import numpy as np

from core.win import IS_WIN

_SHERPA = "https://github.com/k2-fsa/sherpa-onnx/releases/download"
LLAMA = "b13680"
EARS, VOICE, SERVER = "sherpa-onnx-nemo-parakeet-tdt-0.6b-v2-int8", "kokoro-multi-lang-v1_0", f"llama-{LLAMA}"
OWN = "sherpa-onnx-pocket-tts-int8-2026-01-26"
MODEL = "gemma-4-E2B_q4_0-it.gguf"
# name -> (address, SHA-256, about how many MB). Apache-2.0, CC-BY-4.0 (Parakeet, Pocket TTS) and MIT (llama.cpp).
FILES = {
    "ears": (f"{_SHERPA}/asr-models/{EARS}.tar.bz2", "a9f4d77966a4e739464084347424dbaf284f905534cf9864b76bdeb684de4bcc", 482),
    "voice": (f"{_SHERPA}/tts-models/{VOICE}.tar.bz2", "60703707bc05ccd48d60e1eb723f38b07d6e474795a0b6a588d7220400e0f7a4", 350),
    "own": (f"{_SHERPA}/tts-models/{OWN}.tar.bz2", "f4da7c7bd465f7b91e89191487fe90504396a51d6f0bcf94d0787633e2657293", 98),
    "server": (f"https://github.com/ggml-org/llama.cpp/releases/download/{LLAMA}/llama-{LLAMA}-bin-win-vulkan-x64.zip",
               "0e855df67a036ebfe473a6bbaec2b3a898534bcc32eb3bb3ce6fd0c638d39ee3", 31),
    "model": (f"https://huggingface.co/google/gemma-4-E2B-it-qat-q4_0-gguf/resolve/main/{MODEL}",
              "fa401b55b07ee70a54c6dae3903c783a6e65064312529ea57175cb5f8dec6634", 3350),
}
RATE = 24_000
SPEAKERS = {"af_river": 8, "am_onyx": 17, "bm_george": 26}       # the three core/voices.py uses
_THREADS = max(2, min(6, (os.cpu_count() or 4) // 2))


def root() -> Path:
    return Path(os.environ.get("LOCALAPPDATA") or Path.home() / ".local" / "share") / "Jarvis" / "parts"


def _home(name: str) -> Path:
    return {"ears": root() / EARS, "voice": root() / VOICE, "own": root() / OWN, "server": root() / SERVER, "model": root() / MODEL}[name]


def have(name: str) -> bool:
    return _home(name).exists()


def ready(job: str) -> bool:
    return all(have(n) for n in {"ears": ("ears",), "voice": ("voice",), "brain": ("server", "model")}[job])


# ── fetching ───────────────────────────────────────────────────────────────
def _download(url: str, sha: str, to: Path, progress) -> None:
    """Resumes where it stopped; a file that is not the one expected is thrown away."""
    import httpx
    part = to.with_name(to.name + ".partial")
    with httpx.Client(follow_redirects=True, timeout=httpx.Timeout(30, read=60)) as c:
        at = part.stat().st_size if part.exists() else 0
        with c.stream("GET", url, headers={"Range": f"bytes={at}-"} if at else {}) as r:
            if r.status_code == 416:                 # all of it is here already
                total = at
            else:
                r.raise_for_status()
                if r.status_code != 206:
                    at = 0
                total = at + int(r.headers.get("content-length") or 0)
                with open(part, "ab" if at else "wb") as f:
                    for block in r.iter_bytes(1 << 20):
                        f.write(block)
                        at += len(block)
                        progress(at, total)
    if total and part.stat().st_size < total:
        raise OSError("the download stopped early")
    if sha:
        h = hashlib.sha256()
        with open(part, "rb") as f:
            while block := f.read(1 << 22):
                h.update(block)
        if h.hexdigest() != sha:
            part.unlink()
            raise OSError("the download was not the file expected")
    part.replace(to)


def _unpack(archive: Path, name: str) -> None:
    """Into a side folder first, so a half-unpacked part never looks finished."""
    side = root() / f"{name}.unpacking"
    shutil.rmtree(side, ignore_errors=True)
    side.mkdir(parents=True)
    if archive.suffix == ".zip":
        import zipfile
        with zipfile.ZipFile(archive) as z:
            z.extractall(side)                       # zipfile drops absolute paths and ".." itself
    else:
        import tarfile
        with tarfile.open(archive) as t:
            t.extractall(side, filter="data")
    inner = side / _home(name).name
    os.replace(inner if inner.exists() else side, _home(name))
    shutil.rmtree(side, ignore_errors=True)
    archive.unlink(missing_ok=True)


_fetching = threading.Lock()


def fetch(names=("ears", "voice", "server", "model", "own"), log=print) -> bool:
    """Download what is missing. True when all of it is here."""
    with _fetching:
        root().mkdir(parents=True, exist_ok=True)
        for name in names:
            if have(name):
                continue
            url, sha, mb = FILES[name]
            told = [0.0]

            def progress(at: int, total: int, name=name, told=told) -> None:
                if time.monotonic() - told[0] > 20:
                    told[0] = time.monotonic()
                    print(f"[Parts] {name}: {at / 1e6:.0f} of {total / 1e6:.0f} MB", flush=True)
            to = root() / url.rsplit("/", 1)[1]
            for attempt in (0, 1, 2):
                try:
                    _download(url, sha, to, progress)
                    if name != "model":
                        _unpack(to, name)
                    break
                except Exception as exc:
                    print(f"[Parts] {name}: {type(exc).__name__}: {exc}")
                    if attempt == 2:
                        log(f"SYS: I couldn't download my local {name} ({exc}). I'll try again next time I start.")
                        return False
                    time.sleep(5 * (attempt + 1))
    return True


# ── the parts ──────────────────────────────────────────────────────────────
class _Part:
    """The interface of core.native.Part, in this process."""

    def __init__(self, job: str, options: dict | None = None):
        self.job, self.options, self.error = job, options or {}, ""
        self._lock = threading.RLock()
        self._it = None

    @property
    def running(self) -> bool:
        return self._it is not None

    def _open(self):
        raise NotImplementedError

    def start(self, wait_s: float = 45.0) -> None:
        from core.native import Unavailable
        with self._lock:
            if self._it is not None:
                return
            if not ready(self.job):
                raise Unavailable(f"my local {self.job} is not downloaded yet")
            try:
                self._it = self._open()
                self.error = ""
            except Unavailable:
                raise
            except Exception as exc:
                self.error = f"{self.job} would not start ({type(exc).__name__}: {exc})"
                raise Unavailable(self.error) from exc

    def stop(self) -> None:
        with self._lock:
            self._it = None

    def fetch(self, op: str, timeout: float = 20.0, **head):
        from core.native import Unavailable
        raise Unavailable(f"{self.job} cannot {op} on Windows")

    def health(self) -> dict:
        return {"ok": True} if self.running else {"ok": False, "error": self.error or "not running"}


class Ears(_Part):
    def _open(self):
        import sherpa_onnx as so
        d = _home("ears")
        rec = so.OfflineRecognizer.from_transducer(
            encoder=str(d / "encoder.int8.onnx"), decoder=str(d / "decoder.int8.onnx"), joiner=str(d / "joiner.int8.onnx"),
            tokens=str(d / "tokens.txt"), model_type="nemo_transducer", num_threads=_THREADS)
        s = rec.create_stream()                      # the first run lays out memory: not while somebody waits
        s.accept_waveform(16_000, np.zeros(16_000, np.float32))
        rec.decode_stream(s)
        return rec

    def ask(self, op: str, body: bytes = b"", timeout: float = 20.0, **head) -> dict:
        self.start()
        if op != "hear":
            return {"ok": True}                      # "words": names are put right afterwards, in core/commands/words.py
        pcm = np.frombuffer(body, np.int16)
        if len(pcm) < 1600:
            return {"text": "", "confidence": 0.0}
        with self._lock:
            s = self._it.create_stream()
            s.accept_waveform(16_000, pcm.astype(np.float32) / 32768)
            self._it.decode_stream(s)
            r = s.result
        sure = getattr(r, "ys_log_probs", None) or []
        return {"text": r.text.strip(), "confidence": float(np.exp(np.mean(sure))) if len(sure) else 0.9}


# The first clause of a long sentence is spoken while the rest is still being made.
_CLAUSE = re.compile(r"(?<=[,;:])\s+")
_STOP = re.compile(r"[.!?](?=\s)")


def clauses(text: str, least: int = 24, first: int = 9) -> list[str]:
    """`text` cut once, after its first comma that leaves a sensible piece on both sides."""
    for m in _CLAUSE.finditer(text):
        after = _STOP.split(text[m.end():], maxsplit=1)[0]            # "…, sir. Then more": "sir" stays with what it ends
        if m.start() >= first and len(after) >= least:
            return [text[:m.start()], text[m.end():]]
        if m.start() >= 4 * least:
            break
    return [text]


# Signs the designed voices stumble on, written out for them. Plain numbers, times and money they read well.
_SIGNS = [(re.compile(p), w) for p, w in ((r"\s*°\s*C\b", " degrees Celsius"), (r"\s*°\s*F\b", " degrees Fahrenheit"), (r"\s*°", " degrees"),
          (r"(?<=\d)\s*TB\b", " terabytes"), (r"(?<=\d)\s*GB\b", " gigabytes"), (r"(?<=\d)\s*MB\b", " megabytes"), (r"(?<=\d)\s*GHz\b", " gigahertz"),
          (r"(?<=\d)\s*km/h\b", " kilometres an hour"), (r"(?<=\d)\s*mph\b", " miles an hour"), (r"(?<=\d)\s*ms\b", " milliseconds"))]


def in_words(text: str) -> str:
    for sign, words in _SIGNS:
        text = sign.sub(words, text)
    return text


SEEDS = (7, 100, 21)                                 # how the model's dice fall, and what to try when that goes wrong
_FRAME = 1920                                        # samples in one of its steps, 80 ms


def _frames(text: str) -> int:
    """More steps than `text` can need, spoken slowly, and few enough that a slip is short."""
    return max(20, int((1.2 + .115 * len(text)) * RATE / _FRAME))


_SENTENCE = re.compile(r"(?<=[.!?])" + "".join(rf"(?<!\b{t}\.)" for t in ("Mr", "Mrs", "Ms", "Dr", "St", "Prof", "vs")) + r"\s+(?=[\"'“(]?[A-Z0-9])")


def sentences(text: str, least: int = 8) -> list[str]:
    """One at a time; a very short one goes with its neighbour, because alone the model may skip it."""
    out: list[str] = []
    for s in _SENTENCE.split(text.strip()):
        if out and (len(s) < least or len(out[-1]) < least):
            out[-1] += " " + s
        elif s:
            out.append(s)
    return out


@functools.lru_cache(maxsize=3)
def _reference(path: str) -> np.ndarray:
    return np.frombuffer(Path(path).read_bytes(), np.int16).astype(np.float32) / 32768


class Voice(_Part):
    _kind = "gb"                                     # what is open: Kokoro with one English dictionary, or "own"

    @staticmethod
    def _kind_of(voice: str) -> str:
        from core import voices
        voice = voice or voices.local()[0]
        return "own" if voice in voices.ALL else "us" if voice.startswith("a") else "gb"

    def _open_own(self):
        import sherpa_onnx as so
        d = _home("own")
        tts = so.OfflineTts(so.OfflineTtsConfig(model=so.OfflineTtsModelConfig(pocket=so.OfflineTtsPocketModelConfig(
            lm_flow=str(d / "lm_flow.int8.onnx"), lm_main=str(d / "lm_main.int8.onnx"), encoder=str(d / "encoder.onnx"),
            decoder=str(d / "decoder.int8.onnx"), text_conditioner=str(d / "text_conditioner.onnx"), vocab_json=str(d / "vocab.json"),
            token_scores_json=str(d / "token_scores.json"), voice_embedding_cache_capacity=3), num_threads=2), max_num_sentences=1))
        from core import voices
        tts.generate("Ready.", self._as(voices.get().id, "Ready."))       # listens to the reference once, now and not on the first answer
        return tts

    @staticmethod
    def _as(who: str, text: str = "", go: int = 0):
        """How to say `text` as `who`: the designed voice to follow, little left to chance, and no longer than it can take."""
        import sherpa_onnx as so
        from core import voices
        g = so.GenerationConfig()
        g.reference_audio = _reference(str(voices.SAMPLES / f"{who}-ref.pcm"))
        g.reference_sample_rate, g.num_steps = RATE, 5
        g.extra = {"temperature": "0.3", "seed": str(SEEDS[go]), "max_frames": str(_frames(text))}
        return g

    def _own(self, text: str, who: str, halt) -> np.ndarray:
        """One sentence. Now and then the model loses its place and talks on; that is thrown away and said again."""
        best = None
        for go in range(len(SEEDS)):
            if halt.is_set() or self._it is None:
                break
            x = np.asarray(self._it.generate(text, self._as(who, text, go)).samples, np.float32)
            if best is None or x.size < best.size:
                best = x
            if x.size < .93 * _frames(text) * _FRAME:
                break
        return np.zeros(0, np.float32) if best is None else best

    def _open(self):
        if self._kind == "own":
            return self._open_own()
        import sherpa_onnx as so
        d = _home("voice")
        c = so.OfflineTtsConfig(model=so.OfflineTtsModelConfig(kokoro=so.OfflineTtsKokoroModelConfig(
            model=str(d / "model.onnx"), voices=str(d / "voices.bin"), tokens=str(d / "tokens.txt"),
            data_dir=str(d / "espeak-ng-data"), lexicon=str(d / f"lexicon-{self._kind}-en.txt")), num_threads=_THREADS), max_num_sentences=1)
        tts = so.OfflineTts(c)
        tts.generate("Ready.", sid=SPEAKERS["bm_george"], speed=1.0)
        return tts

    def ask(self, op: str, body: bytes = b"", timeout: float = 20.0, **head) -> dict:
        self.start()
        return {"ok": True}

    def start(self, wait_s: float = 45.0, voice: str = "") -> None:
        """One is loaded at a time, so a voice that needs the other model or dictionary opens that instead."""
        kind = self._kind_of(voice)
        with self._lock:
            if kind != self._kind:
                self._it, self._kind = None, kind
            super().start(wait_s)

    def stream(self, op: str, timeout: float = 20.0, text: str = "", voice: str = "", speed: float = 1.0, **_kw):
        """(head, 24 kHz int16) as it is made. Closing the generator stops the work."""
        from core.native import Unavailable
        self.start(voice=voice)
        out: queue.Queue = queue.Queue()
        halt = threading.Event()
        sid = SPEAKERS.get(voice, SPEAKERS["bm_george"])

        def got(samples, _progress) -> int:
            out.put((np.clip(np.asarray(samples, np.float32), -1, 1) * 32767).astype(np.int16).tobytes())
            return 0 if halt.is_set() else 1

        def make() -> None:
            try:
                with self._lock:
                    own = self._kind == "own"
                    for piece in [c for s in (sentences(in_words(text)) if own else [text]) for c in clauses(s)]:
                        if not halt.is_set() and self._it is not None:
                            if own:
                                got(self._own(piece, voice, halt), 1.0)
                            else:
                                self._it.generate(piece, sid=sid, speed=float(speed), callback=got)
                out.put(None)
            except Exception as exc:
                out.put(exc)
        threading.Thread(target=make, daemon=True, name="kokoro").start()
        try:
            while (x := out.get(timeout=max(timeout, 30.0))) is not None:
                if isinstance(x, Exception):
                    raise Unavailable(f"voice: {x}")
                yield {}, x
        except queue.Empty as exc:
            raise Unavailable("voice stopped mid-answer") from exc
        finally:
            halt.set()


def _plain(schema):
    """Without the keys only Apple's model reads. The order of `properties` is the order written."""
    if isinstance(schema, dict):
        d = {k: _plain(v) for k, v in schema.items() if k not in ("order", "title")} if "properties" in schema or "anyOf" in schema \
            else {k: _plain(v) for k, v in schema.items()}
        if order := schema.get("order"):
            if isinstance(order, list) and isinstance(d.get("properties"), dict):
                d["properties"] = {k: _plain(schema["properties"][k]) for k in [*order, *(k for k in schema["properties"] if k not in order)]
                                   if k in schema["properties"]}
        return d
    return [_plain(x) for x in schema] if isinstance(schema, list) else schema


class Brain(_Part):
    """llama-server as a child process. Two slots, so the command instructions and the answering
    instructions each stay read between questions."""
    CONTEXT = 12_288
    BACKOFF_S = (0, 5, 30, 120, 600)

    def __init__(self, job: str, options: dict | None = None):
        super().__init__(job, options)
        self._proc = self._job = None
        self._url, self._starts, self._last = "", 0, -1e9
        self._answering = 0

    @property
    def running(self) -> bool:
        return self._it is not None and self._proc is not None and self._proc.poll() is None

    @property
    def busy(self) -> bool:
        return self._answering > 0

    def trim(self) -> None:
        """Hand back what it is not using. Windows reads it from the file again if it is needed."""
        if IS_WIN and self.running:
            import ctypes
            ctypes.WinDLL("kernel32").K32EmptyWorkingSet(ctypes.c_void_p(int(self._proc._handle)))

    @contextlib.contextmanager
    def _at_work(self):
        self._answering += 1
        try:
            yield
        finally:
            self._answering -= 1

    def _exe(self) -> Path:
        return next(_home("server").rglob("llama-server.exe" if IS_WIN else "llama-server"))

    @staticmethod
    def pick_card(listed: str) -> list[str]:
        """One graphics card, the strongest. Left alone the server spreads the model over all of them,
        and the slow one built into the processor then sets the pace."""
        cards = re.findall(r"^\s*(\w+\d+): (.+?) \((\d+) MiB", listed, re.M)
        if not cards:
            return []
        own = re.compile(r"nvidia|geforce|rtx|radeon rx|arc\b", re.I)
        return ["-dev", max(cards, key=lambda c: (bool(own.search(c[1])), int(c[2])))[0]]

    def _card(self, exe: Path) -> list[str]:
        try:
            r = subprocess.run([str(exe), "--list-devices"], cwd=exe.parent, capture_output=True, text=True, timeout=20,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            return self.pick_card(r.stdout + r.stderr)
        except (OSError, subprocess.SubprocessError):
            return []

    def _open(self):
        import socket

        import httpx

        from core.native import Unavailable
        left = self._last + self.BACKOFF_S[min(self._starts, len(self.BACKOFF_S) - 1)] - time.monotonic()
        if left > 0:
            raise Unavailable(f"brain stopped; trying again in {left:.0f} s")
        self._starts, self._last = self._starts + 1, time.monotonic()
        with contextlib.closing(socket.socket()) as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        key = secrets.token_urlsafe(24)
        exe = self._exe()
        card = self._card(exe)
        log = open(root() / "brain.log", "wb")
        # The key goes by environment: a command line can be read by every program of this user.
        self._proc = subprocess.Popen(
            [str(exe), "-m", str(_home("model")), "--host", "127.0.0.1", "--port", str(port), "-c", str(self.CONTEXT), "-np", "2",
             "-ngl", "99", "--reasoning", "off", "--no-slots", "--offline",
             "--lazy-mode", "on",                    # about 2 GB of word tables: read from the file as needed, not kept in memory
             *card],
            cwd=exe.parent, stdin=subprocess.DEVNULL, stdout=log, stderr=log, env={**os.environ, "LLAMA_API_KEY": key},
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        log.close()
        if IS_WIN:
            from core.geo import _tie_to_us
            self._job = _tie_to_us(self._proc)
        self._url = f"http://127.0.0.1:{port}"
        http = httpx.Client(base_url=self._url, headers={"Authorization": f"Bearer {key}"}, trust_env=False,
                            timeout=httpx.Timeout(20, connect=2))
        end = time.monotonic() + 90
        while time.monotonic() < end:
            if self._proc.poll() is not None:
                raise Unavailable(f"the command model would not start (see {root() / 'brain.log'})")
            try:
                if http.get("/health").status_code == 200:
                    self._starts = 0
                    return http
            except httpx.HTTPError:
                pass
            time.sleep(0.1)
        self._proc.kill()
        raise Unavailable("the command model is still loading")

    def start(self, wait_s: float = 45.0) -> None:
        with self._lock:
            if self._it is not None and not self.running:
                self._it = None
            super().start(wait_s)

    def stop(self) -> None:
        with self._lock:
            super().stop()
            if self._proc is not None and self._proc.poll() is None:
                self._proc.terminate()
            self._proc = None

    @staticmethod
    def _body(instructions: str, prompt: str, max_tokens: int, **more) -> dict:
        return {"messages": [{"role": "system", "content": instructions}, {"role": "user", "content": prompt}],
                "max_tokens": max_tokens, "temperature": 0, "cache_prompt": True, **more}

    def ask(self, op: str, body: bytes = b"", timeout: float = 20.0, instructions: str = "", prompt: str = "", schema=None,
            max_tokens: int = 200, **_kw) -> dict:
        import httpx

        from core.native import Unavailable
        self.start()
        if op == "health":
            return {"ok": True}
        t = time.perf_counter()
        b = self._body(instructions, prompt or "Ready?", 1 if op == "warm" else max_tokens)
        if schema is not None:
            b["response_format"] = {"type": "json_schema", "json_schema": {"name": "answer", "schema": _plain(schema)}}
        try:
            with self._at_work():
                try:
                    r = self._it.post("/v1/chat/completions", json=b, timeout=60 if op == "warm" else timeout)
                except (httpx.NetworkError, httpx.RemoteProtocolError):      # it was stopped under us: once more, with a new one
                    self.start()
                    r = self._it.post("/v1/chat/completions", json=b, timeout=60 if op == "warm" else timeout)
            r.raise_for_status()
            text = r.json()["choices"][0]["message"].get("content") or ""
        except (httpx.HTTPError, ValueError, KeyError, IndexError) as exc:
            raise Unavailable(f"brain did not answer ({type(exc).__name__})") from exc
        return {"json": text, "text": text, "ms": (time.perf_counter() - t) * 1000}

    @contextlib.contextmanager
    def _asked(self, body: dict, timeout: float):
        import httpx
        ask = lambda: self._it.send(self._it.build_request("POST", "/v1/chat/completions", json=body, timeout=timeout), stream=True)  # noqa: E731
        try:
            r = ask()
        except (httpx.NetworkError, httpx.RemoteProtocolError):              # it was stopped under us: once more, with a new one
            self.start()
            r = ask()
        try:
            yield r
        finally:
            r.close()

    def stream(self, op: str, timeout: float = 20.0, instructions: str = "", prompt: str = "", max_tokens: int = 200, **_kw):
        """({"text": everything so far}, b"") as it is written."""
        import httpx

        from core.native import Unavailable
        self.start()
        text = ""
        try:
            with self._at_work(), self._asked(self._body(instructions, prompt, max_tokens, stream=True), timeout) as r:
                r.raise_for_status()
                for line in r.iter_lines():
                    if not line.startswith("data: ") or line == "data: [DONE]":
                        continue
                    more = (json.loads(line[6:]).get("choices") or [{}])[0].get("delta", {}).get("content")
                    if more:
                        text += more
                        yield {"text": text}, b""
        except (httpx.HTTPError, ValueError) as exc:
            raise Unavailable(f"brain stopped mid-answer ({type(exc).__name__})") from exc


class Hands(_Part):
    def start(self, wait_s: float = 45.0) -> None:
        from core.native import Unavailable
        raise Unavailable("AppleScript runs only on a Mac")

    def ask(self, op: str, **_kw) -> dict:
        self.start()


def make(job: str) -> _Part:
    return {"ears": Ears, "voice": Voice, "brain": Brain, "hands": Hands}[job](job)
