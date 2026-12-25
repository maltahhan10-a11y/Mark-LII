"""Puts the pieces together: settings, the bot, the queue, the worker, staying awake, the Siri endpoint."""
from __future__ import annotations

import asyncio
import re
import subprocess
import sys
import tempfile
import threading
import time
import wave
from pathlib import Path

from core.remote import power, settings
from core.remote.orders import OPEN, Queue, Worker
from core.remote.settings import scrub

LOG = Path.home() / "Library" / "Logs" / "Jarvis.log"
if sys.platform == "win32":
    from core.win import log_path
    LOG = Path(log_path())


class Desk:
    """`host` is core.voice.host.Host: how any part of JARVIS runs a tool."""

    def __init__(self, host, log=print, queue: Queue | None = None):
        self.host, self.log = host, lambda text: log(scrub(text))
        self.queue = queue
        self.awake = power.awake(self._tell, self.log)
        self.worker = self.bot = self.siri = None
        self.problem = ""                                     # why it is on but not working, in words
        self.on_change = lambda: None                         # the hub redraws
        self._calls: set[str] = set()
        self.told: set[int] = set()                           # orders whose answer Siri has already spoken
        self._scratch: tempfile.TemporaryDirectory | None = None
        self._lock = threading.RLock()

    # ── on and off ─────────────────────────────────────────────────────────
    @property
    def running(self) -> bool:
        return self.worker is not None

    def start(self) -> None:
        if settings.load()["on"]:
            threading.Thread(target=self.open, daemon=True, name="phone-orders").start()      # the Keychain may ask him something

    def turn(self, on: bool) -> None:
        """The switch in the hub."""
        settings.save(on=on)
        if on:
            self.start()
        else:
            threading.Thread(target=self.shut, daemon=True).start()

    def open(self) -> None:
        from core.remote.telegram import Api, Bot
        with self._lock:
            if self.running:
                return
            token = settings.secret(settings.BOT_SERVICE)
            if not token:
                self.problem = "There is no bot token in the Keychain yet."
                self.changed()
                return
            self.problem = ""
            s = settings.load()
            self.queue = self.queue or Queue()
            self.bot = Bot(Api(token), self)
            self.worker = Worker(self.queue, self.bot, self.run_tool, self.host.declarations, self.see, self.stop_tools, self.log)
            self.worker.paused = s["locked"]
            left = self.queue.broken_off()
            threading.Thread(target=self.bot.run, daemon=True, name="telegram").start()
            self.awake.start(s["awake"])
            self.worker.start()
            if s["siri"]:
                from core.remote.siri import Siri
                self.siri = Siri(self, s["siri_port"]); self.siri.start()
        self.log("[Remote] taking orders from the phone")
        if left:
            self.bot.ask_resume(left)
        self.changed()

    def shut(self) -> None:
        with self._lock:
            for part in (self.siri, self.bot, self.worker):
                if part is not None:
                    part.stop()
            self.awake.stop()
            self.worker = self.bot = self.siri = None
            if self._scratch is not None:
                self._scratch.cleanup(); self._scratch = None
        self.changed()

    stop = shut

    def changed(self) -> None:
        try:
            self.on_change()
        except Exception as exc:
            self.log(f"[Remote] {exc}")

    def lock(self) -> None:
        settings.save(locked=True)
        if self.worker is not None:
            self.worker.paused = True
            if self.worker.run is not None:
                self.worker.run.stop()
        self.changed()

    def unlock(self) -> None:
        """Only the hub calls this: somebody is at the Mac."""
        settings.save(locked=False)
        if self.worker is not None:
            self.worker.paused = False
            self.queue.more.set()
            self._tell("Unlocked at the Mac. I'm taking orders again.")
        self.changed()

    def pair(self, user_id: int) -> None:
        """The hub's "That's me"."""
        settings.save(user_id=int(user_id))
        if self.bot is not None:
            self.bot.stranger = None
            from core.remote.telegram import HELP
            self.bot.say("This is the only account I listen to now.\n\n" + HELP)
        self.changed()

    def _tell(self, text: str) -> None:
        if self.bot is not None:
            self.bot.say(text)
        self.log(f"[Remote] {text}")

    # ── what the worker uses ───────────────────────────────────────────────
    def run_tool(self, name: str, args: dict) -> str:
        """As Host.run_tool, and remembers the call so /cancel stops this one and nobody else's."""
        from core.voice.host import _Call
        live, call = self.host.live, _Call(name, args)
        self._calls.add(call.id)

        async def go():
            live.ui.task_started(name, dict(args), call_id=call.id)
            return await live._run_stoppable(call, call.id)
        try:
            r = asyncio.run_coroutine_threadsafe(go(), live._loop).result()
            return str((r.response or {}).get("result", ""))
        finally:
            self._calls.discard(call.id)

    def wait_for(self, n: int, seconds: float) -> str:
        """What to say about an order to somebody who is still listening: its answer if that comes in time, else where it will."""
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            o = self.queue.get(n)
            if o is None or o.status == "cancelled":
                return "That was cancelled."
            if o.status == "waiting_approval":
                return "I need a yes from you first. Look in Telegram."
            if o.status not in OPEN:
                self.told.add(n)
                return spoken_list(o.result_text) or "Done."
            time.sleep(.1)
        return "I'm on it. The answer comes on Telegram."

    def stop_tools(self) -> None:
        for c in list(self._calls):
            self.host.live.stop_task(c)

    def see(self, question: str) -> str:
        f = self.screenshot()
        if f is None:
            return "Can't take a picture of the screen: JARVIS may need the Screen Recording permission."
        try:
            return self.host.see(f.read_bytes(), "image/jpeg", question)
        finally:
            f.unlink(missing_ok=True)

    def screenshot(self) -> Path | None:
        f = self.scratch() / f"screen-{time.time_ns()}.jpg"
        if sys.platform == "win32":
            from core.win import capture
            try:
                capture.image().save(f, "JPEG", quality=85)
                return f
            except OSError as exc:
                self.log(f"[Remote] no picture of the screen: {exc}")
                return None
        r = subprocess.run(["/usr/sbin/screencapture", "-x", "-t", "jpg", str(f)], capture_output=True, timeout=20)
        return f if r.returncode == 0 and f.exists() and f.stat().st_size > 1000 else None

    def scratch(self) -> Path:
        if self._scratch is None:
            self._scratch = tempfile.TemporaryDirectory(prefix="jarvis-phone-")
        return Path(self._scratch.name)

    # ── ears and voice ─────────────────────────────────────────────────────
    def hear(self, sound: Path) -> tuple[str, float]:
        """The same ears as at the desk: Parakeet, and Whisper when that is unsure or not there."""
        import numpy as np

        from core import native
        from core.remote.telegram import to_pcm
        from core.voice import ears
        pcm = np.frombuffer(to_pcm(sound), np.int16)
        if len(pcm) < ears.RATE // 4:
            return "", 0.0
        try:
            return ears.transcribe(pcm)
        except native.Unavailable:
            text, sure, _lang = ears.whisper(pcm)
            return text, sure

    def spoken(self, text: str) -> Path | None:
        """The report read aloud by JARVIS's own voice, as a Telegram voice note."""
        from core import native, voice_style, voices
        from core.remote.telegram import to_ogg
        wav = self.scratch() / f"say-{time.time_ns()}.wav"
        try:
            me, (name, rate) = voices.get(), voices.local()
            pcm = b"".join(b for _h, b in native.part("voice").stream("say", text=text[:900], voice=name, speed=rate))
            pcm = voice_style.apply(pcm, me, maker="own" if name == me.id else "kokoro")
            with wave.open(str(wav), "wb") as w:
                w.setnchannels(1); w.setsampwidth(2); w.setframerate(24_000); w.writeframes(pcm)
            ogg = wav.with_suffix(".ogg")
            return ogg if pcm and to_ogg(wav, ogg) else None
        except Exception as exc:
            self.log(f"[Remote] no voice note: {exc}")
            return None
        finally:
            wav.unlink(missing_ok=True)

    # ── the commands' answers ──────────────────────────────────────────────
    def status(self) -> str:
        now, waiting = self.worker.now if self.worker else None, self.queue.count("queued") if self.queue else 0
        lines = [f"Working on #{now.id}: {now.text[:100]}" if now else "Nothing is running.",
                 f"{waiting} waiting." if waiting else "The queue is empty.", self.awake.line()]
        if power.screen_locked():
            lines.append("The Mac is locked, so I can't use the screen.")
        elif power.lid_closed():
            lines.append("The lid is shut, so I can't use the screen.")
        if self.awake.problem:
            lines.append(self.awake.problem)
        return "\n".join(lines)

    @staticmethod
    def logs(n: int = 50) -> str:
        try:
            with LOG.open("rb") as f:
                f.seek(0, 2); f.seek(max(0, f.tell() - 60_000))
                return scrub("\n".join(f.read().decode("utf-8", "replace").splitlines()[-n:]))
        except OSError:
            return ""

    def open_orders(self) -> int:
        return self.queue.count(*OPEN) if self.queue else 0


_PATH = re.compile(r"(?:/Users/[^\n\"'“”<>|*?]+?|\b[A-Za-z]:\\[^\n\"'“”<>|*?:]+?|~/[^\n\"'“”<>|*?]+?)\.(?:pdf|docx|pptx|xlsx|md|txt|csv|png|jpe?g|heic|svg|stl|step|zip|mp3|m4a|mp4|mov|html)\b", re.I)
_SHARE = ("Desktop", "Documents", "Downloads", "Pictures", "Movies", "Music", "Jarvis Inbox", "Jarvis")
_WANTS = re.compile(r"\b(?:send|give|share|attach|show)\b.{0,40}\b(?:me|it|file|copy|pdf|photo|picture|document)\b", re.I)


def files_for(order_text: str, results: list[str], since: float) -> list[Path]:
    """Files to attach to a report: what this order made, or what it was told to send. Only from his own
    folders, never anything hidden."""
    asked, out = bool(_WANTS.search(order_text)), []
    home = Path.home().resolve()
    for r in results:
        for m in _PATH.finditer(r):
            p = Path(m.group(0)).expanduser()
            try:
                p = p.resolve(); rel = p.relative_to(home)
                rel = Path(*rel.parts[1:]) if rel.parts[0] == "OneDrive" else rel      # Windows often keeps Documents in there
                if rel.parts[0] in _SHARE and not any(x.startswith(".") for x in rel.parts) and p.is_file() and (asked or p.stat().st_mtime >= since) and p not in out:
                    out.append(p)
            except (OSError, ValueError, IndexError):
                pass
    return out[:3]


def spoken_list(text: str) -> str:
    """A report for the ear: without the ticks, and short enough to listen to."""
    lines = [re.sub(r"^[✓✗–▸?·]\s*", lambda m: "Not done: " if m[0].startswith("✗") else "Left: " if m[0].startswith("–") else "", l).strip() for l in text.splitlines() if l.strip()]
    out = " ".join(l if l[-1:] in ".!?" else l + "." for l in lines)
    return out if len(out) <= 600 else out[:600].rsplit(" ", 1)[0] + "... The rest is on Telegram."
