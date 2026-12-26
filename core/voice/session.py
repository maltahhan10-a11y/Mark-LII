"""A whole conversation on this Mac, behind the interface of a Gemini Live session.

main.py talks to a Live session through four calls (send_realtime_input,
send_client_content, send_tool_response, receive) and everything in it hangs off
those: the tools, the HUD, the phone app, interrupting, the journal. This class
answers the same four calls, with Parakeet for ears, core/commands for the
thinking and Kokoro for the voice, so either can sit behind the same JARVIS.

He hears everything and acts only on what is meant for him: his name anywhere in
the sentence, an answer he is waiting for, or a request within eight seconds of
the last one; and, when a voice is enrolled, only the owner's.
"""
from __future__ import annotations

import asyncio
import queue
import re
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace as NS

from rapidfuzz import fuzz

from config import for_this_machine
from core import about, crew, native, voices
from core.commands import answer, context, direct, log, picker, registry, router, words
from core.commands.addressed import Window, for_jarvis, named, strip_name
from core.voice import ears as ears_mod
from core.voice import phrases

RATE = 24_000
ACK_AFTER_S = 1.2                                    # a job still running then gets a word, so there is no dead air
TICK_EVERY_S = 2.0                                   # and a soft sound this often while it works
ECHO = 80                                            # this alike to what he is saying: it is his own voice
ARABIC = re.compile(r"[\u0600-\u06ff]")


def available() -> tuple[bool, str]:
    if not native.supported():
        return False, "needs an Apple silicon Mac or 64-bit Windows"
    if not native.built():
        return False, "still downloading" if sys.platform == "win32" else "the speech helper is not built"
    return True, ""


def _reply(**kw):
    """Shaped like a LiveServerMessage, with only what main.py reads."""
    sc = kw.pop("server_content", None)
    if sc is not None:
        sc = NS(interrupted=False, output_transcription=None, input_transcription=None, turn_complete=False, **{})
    base = {"data": None, "server_content": sc, "tool_call": None, "session_resumption_update": None}
    return NS(**{**base, **kw})


def _content(**kw):
    r = _reply(server_content=True)
    for k, v in kw.items():
        setattr(r.server_content, k, NS(text=v) if k.endswith("transcription") else v)
    return r


class Voice:
    """Sentences to sound, in order, stoppable in the middle of one."""

    def __init__(self, emit, voice: str, speed: float):
        self._emit, self.voice, self.speed = emit, voice, speed
        self.who = ""                                # one of the other two, while the answer is theirs (core/crew.py)
        self.turn = 0                                # raised by stop(): anything older is thrown away
        self.recent = ""                             # what he said last, to know his own echo

    def stop(self) -> None:
        self.turn += 1

    def say(self, text: str, turn: int) -> bool:
        """Blocks until the sentence has been handed over. False when it was cut off."""
        text = for_this_machine(re.sub(r"[*_#`]|https?://\S+", "", str(text or ""))).strip()
        if not text or turn != self.turn:
            return turn == self.turn
        self.recent = (self.recent + " " + text)[-500:]
        name = self.who or self.voice
        theirs = (lambda pcm: crew.said(pcm, self.who)) if self.who else (lambda pcm: pcm)
        kept = phrases.kept(text, name, self.speed)
        words = _content(output_transcription=text)          # the words go up as the sound of them starts
        if kept:
            self._emit(_reply(data=theirs(kept)))
            self._emit(words)
        elif ARABIC.search(text):
            self._emit(_reply(data=_mac_voice(text)))
            self._emit(words)
        else:
            for _head, pcm in (parts := native.part("voice").stream("say", text=text, voice=name, speed=self.speed)):
                if turn != self.turn:
                    parts.close()
                    return False
                if pcm:
                    self._emit(_reply(data=theirs(pcm)))
                    if words is not None:
                        self._emit(words)
                        words = None
            if words is not None and turn == self.turn:      # nothing to be heard: still show it
                self._emit(words)
        return turn == self.turn


def _mac_voice(text: str) -> bytes:
    """Kokoro does not speak Arabic; macOS does, and so does Windows with its Arabic voice installed."""
    import os
    import subprocess
    import tempfile
    import wave
    fd, f = tempfile.mkstemp(suffix=".wav")
    os.close(fd)
    try:
        if sys.platform == "win32":
            from core.win import speech
            speech.to_wav(text, f)
        else:
            subprocess.run(["say", "-v", "Majed", "-o", f, f"--data-format=LEI16@{RATE}", text],
                           timeout=20, check=True, capture_output=True)
        with wave.open(f) as w:
            return w.readframes(w.getnframes())
    except (OSError, subprocess.SubprocessError, wave.Error) as exc:
        print(f"[Voice] {exc}")
        return b""
    finally:
        if os.path.exists(f):
            os.unlink(f)


class LocalSession:
    """`host` gives: run_tool(tool, args) -> text (blocking), declarations(), see(image, mime, question) -> text,
    partial(text), progress(text, state), and speaking() -> bool. Use as an async context manager."""

    def __init__(self, host, config: dict | None = None):
        cfg = config or {}
        self.host = host
        self.command_only = bool(cfg.get("command_only", True))
        self.owner_only = bool(cfg.get("voice_lock_enabled", True))
        self.sounds = bool(cfg.get("reply_sounds", True))
        self.window = Window(seconds=float(cfg.get("follow_up_seconds") or 8.0))
        self._out: asyncio.Queue | None = None
        self._loop = None
        me = voices.use(cfg["voice_name"]) if cfg.get("voice_name") else voices.get()
        name, rate = voices.local()
        self._maker = "own" if name == me.id else "kokoro"
        self.voice = Voice(self._emit, name, rate)             # the speed setting is applied once, at the speaker
        self.ears = ears_mod.Ears(self._heard, self._partial, hear=self._hear)
        self.router = router.Router(self._tool, host.declarations, self._progress, self._speak_now)
        self._work: queue.Queue = queue.Queue()
        self._aside = ThreadPoolExecutor(max_workers=1, thread_name_prefix="jarvis-aside")
        self._early: tuple[str, float] | None = None       # a command already acted on from a partial, and when
        self._snap: context.Snapshot | None = None
        self._stage: dict[str, float] = {}
        self._zero = 0.0                             # when the user stopped talking
        self._closed = False
        self._busy = False
        self._last_row: dict | None = None
        self.said_offline = False

    # ── the Live session interface ─────────────────────────────────────────
    async def __aenter__(self):
        self._loop, self._out = asyncio.get_running_loop(), asyncio.Queue()
        voices.speaking_as(self._maker)
        await asyncio.to_thread(self._warm)
        self.ears.start()
        threading.Thread(target=self._worker, daemon=True, name="jarvis-brain").start()
        return self

    async def __aexit__(self, *exc):
        self._closed = True
        voices.speaking_as("online")
        self.router.cancel.set()
        self.voice.stop()
        self.ears.stop()
        self._work.put(None)
        self._aside.shutdown(wait=False, cancel_futures=True)
        return False

    async def send_realtime_input(self, media=None, audio=None, **_kw):
        sound = audio if audio is not None else media
        data = sound.get("data") if isinstance(sound, dict) else getattr(sound, "data", None)
        if data:
            self.ears.feed(data)

    async def send_client_content(self, turns=None, turn_complete=True, **_kw):
        """Text from the app itself: a timer that rang, a warning, a picture to look at."""
        parts = (turns or {}).get("parts") or []
        text = "\n".join(p["text"] for p in parts if p.get("text"))
        picture = next((p["inline_data"] for p in parts if p.get("inline_data")), None)
        self._work.put(("picture", picture, text) if picture else ("prompt", text))

    async def send_tool_response(self, **_kw):
        return None                                  # tools run inside the router and answer there

    async def receive(self):
        while True:
            r = await self._out.get()
            yield r
            if r.server_content is not None and r.server_content.turn_complete:
                return

    def user_text(self, text: str) -> None:
        """Typed, or said into the phone app: always meant for him."""
        self._zero, self._stage = time.monotonic(), {}
        self._work.put(("said", text, None))

    # ── ears ───────────────────────────────────────────────────────────────
    def _warm(self) -> None:
        about.ensure()
        native.part("ears").start(150)
        try:
            native.part("ears").ask("words", words=words.vocabulary(), weight=1.0)
        except Exception as exc:
            print(f"[Local] custom words: {exc}")
        threading.Thread(target=self._warm_rest, daemon=True, name="voice-warm").start()

    def _warm_rest(self) -> None:
        def one(what, go):
            try:
                go()
            except Exception as exc:
                print(f"[Local] {what}: {exc}")
        # Side by side: the model takes longest to load, and the first question should not wait for the voice as well.
        for what, go in (("voice", lambda: (native.part("voice").start(240), phrases.make(self.voice.voice, self.voice.speed))),
                         ("commands", lambda: direct.match("open notes")),        # reads the lists of programs and notes
                         ("brain", lambda: (picker.backend().warm(), answer.warm()))):
            threading.Thread(target=one, args=(what, go), daemon=True, name=f"warm-{what}").start()

    def _hear(self, pcm):
        return ears_mod.transcribe(pcm)

    def _is_echo(self, text: str) -> bool:
        said = self.voice.recent.lower()
        return bool(said) and fuzz.partial_ratio(text.lower().strip(" .,!?"), said) >= ECHO

    def _partial(self, text: str) -> None:
        self.host.partial(text)
        if self.host.speaking():
            self._maybe_interrupt(text)
            return
        if self._snap is None:                       # look at the screen while the sentence is still being said
            self._snap = context.Snapshot()
            self._aside.submit(self._look, text)
        if self._early is None and not self._busy and (named(text) or self.window.is_open) and not self.owner_only_blocks() \
                and not ears_mod.unfinished(text) and direct.complete(text):
            # Same command heard twice running: act now, while the sentence is still ending.
            if getattr(self, "_early_seen", "") == direct.tidy(text).lower():
                self._early = (direct.tidy(text).lower(), time.monotonic())
                self._zero, self._stage = time.monotonic(), {"heard": 0.0}
                self._work.put(("said", text, None))
            self._early_seen = direct.tidy(text).lower()

    def owner_only_blocks(self) -> bool:
        """With a voice enrolled, nothing is done before the whole sentence has been checked against it."""
        c = self.ears._check
        return bool(self.owner_only and c is not None and getattr(c, "enrolled", False))

    def _look(self, text: str) -> None:
        self._snap = context.take(text)

    def _maybe_interrupt(self, text: str) -> None:
        if self._is_echo(text):
            return
        if len(re.findall(r"\w+", text)) >= 2 or router.STOP.match(strip_name(text)):
            self.interrupt()

    def interrupt(self) -> None:
        self.voice.stop()
        self._emit(_content(interrupted=True))

    def _heard(self, h: ears_mod.Heard) -> None:
        early, self._early, self._early_seen = self._early, None, ""
        snap, self._snap = self._snap, None
        if self._is_echo(h.text) and (self.host.speaking() or h.ended - self._quiet_since() < 1.0):
            return
        if early and direct.tidy(h.text).lower().startswith(early[0]) and time.monotonic() - early[1] < 4:
            if direct.tidy(h.text).lower() == early[0]:
                return                               # done already
        c = self.ears._check
        if self.owner_only and h.mine is not None and c is not None and h.mine < c.print.close_threshold:
            log.write({"heard": "(another voice)", "by": "ignored", "mine": round(h.mine, 2)})
            return
        text = words.fix(h.text)
        if self.command_only and not for_jarvis(text, self.window, self.router.waiting):
            self.host.partial("")
            return
        self._zero = h.ended
        self._stage = {"heard": h.ready - h.ended}
        self._work.put(("said", text, snap))

    def _quiet_since(self) -> float:
        return getattr(self, "_spoke_until", -1e9)

    # ── doing ──────────────────────────────────────────────────────────────
    def _mark(self, stage: str) -> None:
        self._stage.setdefault(stage, time.monotonic() - self._zero)

    def _tool(self, tool: str, args: dict) -> str:
        self._mark("understood")
        out = self.host.run_tool(tool, args)
        self._mark("acted")
        return out

    def _progress(self, text: str, state: str = "running") -> None:
        self._mark("understood")
        self.host.progress(text, state)

    def _emit(self, r) -> None:
        if self._loop is None or self._closed:
            return
        if r.data:
            self._mark("spoke")
        self._loop.call_soon_threadsafe(self._out.put_nowait, r)

    def _speak_now(self, text: str) -> None:
        """A question in the middle of a job."""
        self.voice.say(text, self.voice.turn)
        self.window.open()

    def _worker(self) -> None:
        while True:
            job = self._work.get()
            if job is None:
                return
            # The answer to a question a running job is waiting on must not queue behind that job.
            if job[0] == "said" and self._busy:
                self._aside.submit(self._job, job)
                continue
            self._busy = True
            t = threading.Thread(target=self._run_job, args=(job,), daemon=True, name="jarvis-job")
            t.start()

    def _run_job(self, job) -> None:
        try:
            self._job(job)
        finally:
            self._busy = False

    def _job(self, job) -> None:
        self.voice.turn += 1                         # a new request silences what is left of the last answer
        turn = self.voice.turn
        try:
            if job[0] == "said":
                self._said(job[1], job[2], turn)
            elif job[0] == "picture":
                self._speak(self.host.see(job[1]["data"], job[1]["mime_type"], job[2]), turn)
            else:
                self._prompt(job[1], turn)
        except native.Unavailable as exc:
            print(f"[Local] {exc}")
            self._emit(_content(output_transcription="(one of my parts is restarting)"))
        except Exception as exc:
            print(f"[Local] {type(exc).__name__}: {exc}")
            self._sound("fail")
        finally:
            self._emit(_content(turn_complete=True))

    def _prompt(self, text: str, turn: int) -> None:
        """Something the app wants said. Instructions go through the model, plain sentences do not."""
        if re.match(r"^\s*\[|(?i:\b(?:say|tell|greet|inform|announce|congratulate)\b)", text) or len(text) > 240:
            self._speak(answer.stream(f"Do this, and say only the words themselves: {text}"), turn)
        else:
            self._speak(text, turn)

    def _said(self, text: str, snap, turn: int) -> None:
        self._emit(_content(input_transcription=text))
        corrected = log.is_correction(strip_name(text))
        done = threading.Event()
        keep_company = threading.Thread(target=self._company, args=(done, turn), daemon=True)
        keep_company.start()
        try:
            out = self.router.handle(text, snap if snap is not None and snap.app else None)
        finally:
            done.set()
        self._mark("understood")
        spoken = ""
        if out.say is not None:
            self.voice.who = self._whose(out)
            try:
                spoken = self._speak(out.say, turn)
            finally:
                self.voice.who = ""
        elif out.sound:
            self._sound(out.sound)
        if not isinstance(out.say, str):
            self.router.said_back(spoken)
        self.window.open()
        self.host.progress("", "done" if out.ok else "failed")
        row = {"heard": text, "skill": out.skill, "by": out.by, "ok": out.ok, "ms": {k: round(v * 1000) for k, v in self._stage.items()}}
        if corrected and self._last_row is not None:
            row["corrected_last"] = True
            log.write({**self._last_row, "corrected": True})
        self._last_row = row
        log.write(row)
        print(f"[Local] {row['by']}/{row['skill']} " + " ".join(f"{k} {v}" for k, v in row["ms"].items()))

    def _whose(self, out) -> str:
        """EDITH answers about the machine and ULTRON about exact work, where their voices can be made."""
        if self._maker != "own" or not crew.CREW.on or not out.skill:
            return ""
        s = registry.get(out.skill)
        who = crew.TOOLS.get(s.tool, "") if s is not None else ""
        return "" if who == self.voice.voice else who

    def _company(self, done: threading.Event, turn: int) -> None:
        if done.wait(ACK_AFTER_S) or turn != self.voice.turn:
            return
        # A word only when something is being done; a question that takes a moment gets the sound.
        if not self.host.speaking() and not self.router.waiting:
            self.voice.say("On it.", turn) if "understood" in self._stage else self._sound("thinking")
        while not done.wait(TICK_EVERY_S) and turn == self.voice.turn:
            if not self.router.waiting and not self.host.speaking():
                self._sound("thinking")

    def _sound(self, name: str) -> None:
        if self.sounds and (pcm := phrases.sound(name)):
            self._emit(_reply(data=pcm))

    def _speak(self, what, turn: int) -> str:
        said = []
        for s in ([what] if isinstance(what, str) else what):
            if not self.voice.say(s, turn):
                break
            said.append(s)
        self._spoke_until = time.monotonic() + sum(len(s) for s in said) / 15
        return " ".join(said)
