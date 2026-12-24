"""JARVIS's native services: ears, voice, brain and hands, each a process of its own.

`native/jarvis-native` is one small Swift program with four jobs:

  ears    Parakeet speech-to-text on the Neural Engine
  voice   Kokoro text-to-speech through Core ML
  brain   Apple's on-device model, whose answers always fit the schema asked for
  hands   AppleScript, compiled once and kept, instead of a new osascript each time

Each listens on a private Unix socket (owner only). launchd keeps them warm from
login when installed (core/services.py); otherwise the first call starts the
process and it leaves when JARVIS does. One crash never takes JARVIS down: the
next call starts the part again, with a growing pause so a broken part cannot
restart in a tight loop.

On Windows the same calls are answered by core/win/parts.py.
"""
from __future__ import annotations

import json
import os
import shutil
import socket
import struct
import subprocess
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PACKAGE = ROOT / "native" / "jarvis-native"
SUPPORT = Path.home() / "Library" / "Application Support" / "Jarvis"
BINARY = SUPPORT / "bin" / "jarvis-native"
RUN = SUPPORT / "run"
LOGS = Path.home() / "Library" / "Logs" / "Jarvis"
JOBS = ("ears", "voice", "brain", "hands")
BACKOFF_S = (0, 2, 5, 15, 60)                   # pause before the n-th start in a row


class Unavailable(RuntimeError):
    """The part is not built, will not start, or stopped answering."""


def supported() -> bool:
    if sys.platform == "win32":
        return sys.maxsize > 2 ** 32
    return sys.platform == "darwin" and os.uname().machine == "arm64"


def built() -> bool:
    if sys.platform == "win32":
        from core.win import parts
        return all(parts.ready(job) for job in ("ears", "voice", "brain"))
    return BINARY.exists()


def build(log=print) -> bool:
    """Compile the helper and put it where launchd can find it. Minutes the first time, seconds after."""
    if sys.platform == "win32":
        from core.win import parts
        return parts.fetch(log=log)
    if not supported() or not shutil.which("swift"):
        log("The speech helper needs an Apple silicon Mac with Xcode's command line tools.")
        return False
    r = subprocess.run(["swift", "build", "-c", "release"], cwd=PACKAGE, capture_output=True, text=True)
    out = PACKAGE / ".build" / "release" / "jarvis-native"
    if r.returncode or not out.exists():
        log("Building the speech helper failed: " + (r.stderr or r.stdout)[-400:])
        return False
    BINARY.parent.mkdir(parents=True, exist_ok=True)
    for bundle in out.parent.glob("*.bundle"):
        shutil.copytree(bundle, BINARY.parent / bundle.name, dirs_exist_ok=True)
    tmp = BINARY.with_suffix(".new")
    shutil.copy2(out, tmp)
    tmp.replace(BINARY)                           # a running copy keeps its old file
    return True


def socket_path(job: str) -> Path:
    return RUN / f"{job}.sock"


def _send(sock: socket.socket, head: dict, body: bytes = b"") -> None:
    if body:
        head = {**head, "bytes": len(body)}
    raw = json.dumps(head).encode()
    sock.sendall(struct.pack("<I", len(raw)) + raw + body)


def _exactly(sock: socket.socket, n: int) -> bytes:
    out = bytearray()
    while len(out) < n:
        got = sock.recv(min(1 << 16, n - len(out)))
        if not got:
            raise ConnectionError("the part closed the connection")
        out += got
    return bytes(out)


def _receive(sock: socket.socket) -> tuple[dict, bytes]:
    head = json.loads(_exactly(sock, struct.unpack("<I", _exactly(sock, 4))[0]))
    return head, _exactly(sock, int(head.get("bytes") or 0))


class Part:
    """One service, asked from any thread. Calls run one at a time, in order."""

    def __init__(self, job: str, options: tuple[str, ...] = ()):
        self.job, self.options = job, options
        self._lock = threading.RLock()
        self._sock: socket.socket | None = None
        self._proc: subprocess.Popen | None = None
        self._starts = 0
        self._last_start = -1e9
        self.error = ""

    # ── process ────────────────────────────────────────────────────────────
    def _connect(self, timeout: float = 1.0) -> socket.socket | None:
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(timeout)
        try:
            s.connect(str(socket_path(self.job)))
            return s
        except OSError:
            s.close()
            return None

    @property
    def running(self) -> bool:
        """Is somebody answering on the socket?"""
        if self._sock is not None:
            return True
        s = self._connect(0.3)
        if s is None:
            return False
        s.close()
        return True

    def start(self, wait_s: float = 45.0) -> None:
        """Connect, starting the process if nobody is there. Raises Unavailable."""
        with self._lock:
            if self._sock is not None:
                return
            self._sock = self._connect()
            if self._sock is not None:
                self.error = ""
                return
            if not built():
                raise Unavailable("the speech helper is not built (python -m core.services build)")
            alive = self._proc is not None and self._proc.poll() is None
            if not alive:
                pause = BACKOFF_S[min(self._starts, len(BACKOFF_S) - 1)]
                left = self._last_start + pause - time.monotonic()
                if left > 0:
                    raise Unavailable(f"{self.job} stopped; trying again in {left:.0f} s")
                RUN.mkdir(parents=True, exist_ok=True)
                RUN.chmod(0o700)
                LOGS.mkdir(parents=True, exist_ok=True)
                with open(LOGS / f"{self.job}.log", "ab") as log:
                    self._proc = subprocess.Popen(
                        [str(BINARY), self.job, "--socket", str(socket_path(self.job)),
                         "--parent", str(os.getpid()), *self.options],
                        stdout=log, stderr=log, stdin=subprocess.DEVNULL)
                self._starts += 1
                self._last_start = time.monotonic()
            end = time.monotonic() + wait_s
            while time.monotonic() < end:
                self._sock = self._connect()
                if self._sock is not None:
                    self._starts, self.error = 0, ""
                    return
                if self._proc.poll() is not None:
                    self.error = f"{self.job} would not start (see {LOGS / (self.job + '.log')})"
                    raise Unavailable(self.error)
                time.sleep(0.05)
            self.error = f"{self.job} is still loading"
            raise Unavailable(self.error)

    def stop(self) -> None:
        with self._lock:
            self._drop()
            if self._proc is not None and self._proc.poll() is None:
                self._proc.terminate()
            self._proc = None

    def _drop(self) -> None:
        if self._sock is not None:
            self._sock.close()
            self._sock = None

    # ── calls ──────────────────────────────────────────────────────────────
    def ask(self, op: str, body: bytes = b"", timeout: float = 20.0, **head) -> dict:
        """One question, one answer. A dead part is started again once."""
        with self._lock:
            for attempt in (0, 1):
                self.start()
                try:
                    self._sock.settimeout(timeout)
                    _send(self._sock, {"op": op, **head}, body)
                    reply, _ = _receive(self._sock)
                    break
                except (OSError, ConnectionError, struct.error, ValueError) as exc:
                    self._drop()
                    if attempt or isinstance(exc, TimeoutError):
                        raise Unavailable(f"{self.job} did not answer ({exc or 'timed out'})") from exc
        if reply.get("error"):
            raise Unavailable(f"{self.job}: {reply['error']}")
        return reply

    def fetch(self, op: str, timeout: float = 20.0, **head) -> tuple[dict, bytes]:
        """Like ask(), for answers that carry a payload."""
        with self._lock:
            self.start()
            try:
                self._sock.settimeout(timeout)
                _send(self._sock, {"op": op, **head})
                return _receive(self._sock)
            except (OSError, ConnectionError, struct.error, ValueError) as exc:
                self._drop()
                if isinstance(exc, TimeoutError) and self._proc is not None:
                    self._proc.kill()             # a script stuck on a dialog: never wait for it again
                raise Unavailable(f"{self.job} did not answer ({exc or 'timed out'})") from exc

    def stream(self, op: str, timeout: float = 20.0, **head):
        """Answers as they come: (head, payload) until done. Closing the generator hangs up,
        which is how the part learns it was interrupted."""
        with self._lock:
            self.start()
            finished = False
            try:
                self._sock.settimeout(timeout)
                _send(self._sock, {"op": op, **head})
                while True:
                    reply, body = _receive(self._sock)
                    if reply.get("error"):
                        finished = True
                        raise Unavailable(f"{self.job}: {reply['error']}")
                    if reply.get("done"):
                        finished = True
                        if reply.get("text") is not None or body:
                            yield reply, body
                        return
                    yield reply, body
            except (OSError, ConnectionError, struct.error, ValueError) as exc:
                raise Unavailable(f"{self.job} stopped mid-answer ({exc or 'timed out'})") from exc
            finally:
                if not finished:
                    self._drop()

    def health(self) -> dict:
        """What the part says about itself, without starting it."""
        if not self.running:
            return {"ok": False, "error": self.error or "not running"}
        try:
            return self.ask("health", timeout=3.0)
        except Unavailable as exc:
            return {"ok": False, "error": str(exc)}


_parts: dict[str, Part] = {}
_parts_lock = threading.Lock()


def part(job: str) -> Part:
    from core import models
    with _parts_lock:
        if job not in _parts and sys.platform == "win32":
            from core.win import parts
            _parts[job] = parts.make(job)
        if job not in _parts:
            cfg = models.config()
            options = {"ears": ("--model", str(cfg.get("ears_model") or "ultra")),
                       "voice": ("--voice", str(cfg.get("local_voice") or "bm_george"))}.get(job, ())
            _parts[job] = Part(job, options)
        return _parts[job]


def stop_all() -> None:
    for p in list(_parts.values()):
        p.stop()
