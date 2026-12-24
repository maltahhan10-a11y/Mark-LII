"""The Telegram bot: JARVIS asks Telegram for messages, so nothing on the Mac is open to the internet.

Only a private chat with the one saved account is answered. Anybody else gets silence and a log line.
Plain HTTPS with the httpx that is already here; no bot library to install.
"""
from __future__ import annotations

import itertools
import logging
import re
import subprocess
import threading
import time
from pathlib import Path

import httpx

from config import for_this_machine
from core.commands import compound
from core.remote import power, settings
from core.remote.orders import ASK_S, Order, Phone, listed
from core.remote.settings import INBOX, scrub

logging.getLogger("httpx").setLevel(logging.WARNING)           # it prints whole addresses, and the token is in them
logging.getLogger("httpcore").setLevel(logging.WARNING)

BIGGEST_IN, BIGGEST_OUT, LONGEST = 20_000_000, 50_000_000, 3800
EDIT_S = 1.3                                                   # Telegram allows about one message a second in a chat
HELP = """Send me an order in your own words, typed or as a voice note. Put as many in one message as you like: “open Safari, Notes and Mail, close Finder and Preview, and what's the weather”. I do them all and send one report. Photos and files go to the Jarvis Inbox folder.

/menu  buttons for everyday things
/again  do the last order once more
/status  what is running, battery, heat
/list  the last 10 tasks
/cancel 12  stop or drop task 12
/awake on, /awake off  stay awake with the lid shut
/screenshot  a picture of the screen (lid open)
/voice on, /voice off  finish reports as a voice note
/logs  the last 50 log lines
/lock  no more orders until you unlock me at the Mac"""
# /menu: a word for the button, and the order it stands for
QUICK = {"battery": ("Battery", "how's my battery"), "apps": ("Open apps", "what apps are open"), "agenda": ("Today", "what's on my calendar"), "mail": ("New mail", "any new emails"),
         "play": ("Play", "play music"), "pause": ("Pause", "pause the music"), "next": ("Next song", "next song"),
         "up": ("Louder", "turn it up"), "down": ("Quieter", "turn it down"), "mute": ("Mute", "mute"),
         "weather": ("Weather", "what's the weather"), "lock": ("Lock the Mac", "lock my mac")}
COMMANDS = [("menu", "Buttons for everyday things"), ("again", "Do the last order once more"), ("status", "What is running, battery, heat"), ("list", "The last 10 tasks"), ("cancel", "Stop or drop a task: /cancel 12"),
            ("awake", "Stay awake with the lid shut: on or off"), ("screenshot", "A picture of the screen"), ("voice", "Spoken reports: on or off"),
            ("logs", "The last 50 log lines"), ("lock", "No more orders until you unlock at the Mac")]


class TelegramError(RuntimeError):
    def __init__(self, code: int, text: str, wait: float = 0):
        super().__init__(f"Telegram: {code} {text}")
        self.code, self.wait = code, wait


class Api:
    """The few calls the bot needs. An error never carries the address, because the token is part of it."""

    def __init__(self, token: str, transport=None):
        self._token = token
        self._http = httpx.Client(timeout=httpx.Timeout(20, read=65), transport=transport)

    def __call__(self, method: str, files=None, **data):
        for attempt in range(3):
            try:
                r = self._http.post(f"https://api.telegram.org/bot{self._token}/{method}", **({"data": data, "files": files} if files else {"json": data}))
                d = r.json()
            except (httpx.HTTPError, ValueError, RuntimeError, OSError) as exc:      # RuntimeError: closed under it, on the way out
                raise TelegramError(0, type(exc).__name__) from None
            if d.get("ok"):
                return d["result"]
            wait = float((d.get("parameters") or {}).get("retry_after") or 0)
            if r.status_code == 429 and attempt < 2 and wait <= 30:
                time.sleep(wait or 1)
                continue
            raise TelegramError(int(d.get("error_code") or r.status_code), str(d.get("description") or "")[:200], wait)

    def download(self, file_id: str, to: Path) -> Path:
        info = self("getFile", file_id=file_id)
        if int(info.get("file_size") or 0) > BIGGEST_IN:
            raise TelegramError(413, "the file is over 20 MB")
        got = 0
        try:
            with self._http.stream("GET", f"https://api.telegram.org/file/bot{self._token}/{info['file_path']}") as r, to.open("xb") as f:
                if r.status_code != 200:
                    raise TelegramError(r.status_code, "the file could not be fetched")
                for part in r.iter_bytes():
                    got += len(part)
                    if got > BIGGEST_IN:
                        raise TelegramError(413, "the file is over 20 MB")
                    f.write(part)
        except BaseException as exc:
            to.unlink(missing_ok=True)
            if isinstance(exc, httpx.HTTPError):
                raise TelegramError(0, type(exc).__name__) from None
            raise
        return to

    def close(self) -> None:
        self._http.close()


def safe_name(name: str, fallback: str) -> str:
    """A file name from outside: no folders, no hidden files, nothing odd."""
    n = re.sub(r"[^\w .()\-]", "_", str(name or "").replace("\\", "/").split("/")[-1]).strip(" .")
    return (n or fallback)[-120:]


def free_spot(folder: Path, name: str) -> Path:
    p = folder / name
    for i in itertools.count(2):
        if not p.exists():
            return p
        p = folder / f"{Path(name).stem} {i}{Path(name).suffix}"


class _Question:
    def __init__(self, text_wanted: bool):
        self.text_wanted, self.answer, self.done, self.until = text_wanted, None, threading.Event(), time.time() + ASK_S


class Bot(Phone):
    def __init__(self, api: Api, desk):
        self.api, self.desk = api, desk
        self._quit = threading.Event()
        self._last_edit: dict[int, float] = {}
        self._questions: dict[str, _Question] = {}
        self._ids = itertools.count(int(time.time()))
        self._fresh_files: tuple[float, list[str]] = (0.0, [])
        self.state = "starting"                                # for the hub: starting | on | the problem in words
        self.stranger: tuple[int, str] | None = None           # (id, name) of whoever wrote while nobody is paired

    # ── sending ────────────────────────────────────────────────────────────
    @property
    def chat(self) -> int:
        return int(settings.load()["user_id"])

    def say(self, text: str, buttons=None, quiet: bool = False) -> int | None:
        if not self.chat:
            return None
        data = {"chat_id": self.chat, "text": scrub(for_this_machine(text))[:LONGEST] or "…", "disable_notification": quiet, "link_preview_options": {"is_disabled": True}}
        if buttons:                                            # up to three in a row
            data["reply_markup"] = {"inline_keyboard": [[{"text": for_this_machine(t), "callback_data": d} for t, d in buttons[i:i + 3]] for i in range(0, len(buttons), 3)]}
        try:
            return self.api("sendMessage", **data)["message_id"]
        except TelegramError as exc:
            self.desk.log(f"[Telegram] not sent: {exc}")
            return None

    def _edit(self, message: int | None, text: str) -> None:
        if message:
            try:
                self.api("editMessageText", chat_id=self.chat, message_id=message, text=scrub(for_this_machine(text))[:LONGEST])
            except TelegramError as exc:
                if "not modified" not in str(exc):
                    self.desk.log(f"[Telegram] edit: {exc}")

    def send_file(self, path: Path, caption: str = "", kind: str = "document") -> bool:
        if not self.chat or not path.is_file() or path.stat().st_size > BIGGEST_OUT:
            return False
        method = {"document": "sendDocument", "photo": "sendPhoto", "voice": "sendVoice"}[kind]
        try:
            with path.open("rb") as f:
                self.api(method, files={kind: (path.name, f)}, chat_id=str(self.chat), caption=scrub(for_this_machine(caption))[:1000])
            return True
        except TelegramError as exc:
            self.desk.log(f"[Telegram] {kind} not sent: {exc}")
            return False

    # ── what the worker needs (orders.Phone) ───────────────────────────────
    def accepted(self, o: Order) -> None:
        n = len(compound.split(o.text))
        m = self.say(f"Got it, task #{o.id}" + (f": {n} things to do." if n > 1 else "."), [("Cancel", f"drop:{o.id}")], quiet=True)
        self.desk.queue.set(o.id, progress_message_id=m)

    def progress(self, o: Order, text: str) -> None:
        now = time.monotonic()
        if now - self._last_edit.get(o.id, 0) < EDIT_S:        # the next step will say more anyway
            return
        self._last_edit = {o.id: now}
        o = self.desk.queue.get(o.id) or o                     # the message id may have come after the order started
        self._edit(o.progress_message_id, f"Task #{o.id}\n{text}")

    def parts(self, o: Order, parts: list) -> None:
        """An order with several requests, as a list that ticks itself off. The last state always gets through: the report."""
        now = time.monotonic()
        if now - self._last_edit.get(o.id, 0) < EDIT_S and any(p.state != "asking" for p in parts):
            return
        self._last_edit = {o.id: now}
        o = self.desk.queue.get(o.id) or o
        done = sum(p.state in ("done", "left", "failed") for p in parts)
        self._edit(o.progress_message_id, f"Task #{o.id}, {done} of {len(parts)}\n{listed(parts)}")

    def _wait(self, o: Order, question: str, cancel: threading.Event, text_wanted: bool) -> _Question:
        key, q = str(next(self._ids)), _Question(text_wanted)
        self._questions[key] = q
        sent = self.say(f"Task #{o.id}: {question}" + ("\n\nAnswer with a message." if text_wanted else ""),
                        [("Cancel", f"no:{key}")] if text_wanted else [("Approve", f"yes:{key}"), ("Cancel", f"no:{key}")])
        try:
            while sent and not q.done.wait(.3):
                if cancel.is_set() or self._quit.is_set() or time.time() > q.until:
                    self._edit(sent, f"Task #{o.id}: {question}\n\nThat question has run out. Nothing was done.")
                    return q
        finally:
            self._questions.pop(key, None)
        if sent:
            self._edit(sent, f"Task #{o.id}: {question}\n\n" + ("Approved." if q.answer is True else f"You said: {q.answer}" if q.answer else "Cancelled."))
        return q

    def approve(self, o: Order, question: str, cancel: threading.Event) -> bool:
        return self._wait(o, question, cancel, False).answer is True

    def ask(self, o: Order, question: str, cancel: threading.Event) -> str | None:
        a = self._wait(o, question, cancel, True).answer
        return a if isinstance(a, str) else None

    def report(self, o: Order, text: str, ok: bool, files=()) -> None:
        self._edit(o.progress_message_id, f"Task #{o.id}: {o.status}.")
        head = f"Done #{o.id}: " if ok else f"#{o.id} {'stopped' if o.status == 'cancelled' else o.status}: "
        if "\n" in text:
            head = head.rstrip(" ") + "\n"
        left = len(o.unfinished.splitlines())
        again = [(f"Retry the {left} that didn't work" if left > 1 else "Retry that one", f"rest:{o.id}")] if o.status == "partly done" and left else [("Retry", f"again:{o.id}")]
        self.say(head + text, None if ok else again, quiet=o.id in self.desk.told)      # Siri has said it aloud already: no second ping
        if len(text) > LONGEST:
            f = free_spot(self.desk.scratch(), f"task {o.id}.txt"); f.write_text(scrub(text), encoding="utf-8")
            self.send_file(f, "The whole answer"); f.unlink(missing_ok=True)
        for f in files:
            self.send_file(f, kind="photo" if f.suffix.lower() in (".png", ".jpg", ".jpeg") and f.stat().st_size < 9_000_000 else "document")
        if settings.load()["voice"]:
            spoken = self.desk.spoken(head + text)
            if spoken:
                self.send_file(spoken, kind="voice"); spoken.unlink(missing_ok=True)

    def ask_resume(self, orders: list[Order]) -> None:
        for o in orders[-5:]:
            self.say(f"I was restarted in the middle of task #{o.id}: “{o.text[:200]}”. Part of it may be done already. Start it again?",
                     [("Start again", f"again:{o.id}"), ("Leave it", f"drop:{o.id}")])

    # ── receiving ──────────────────────────────────────────────────────────
    def run(self) -> None:
        pause = 2.0
        while not self._quit.is_set():
            try:
                if self.state != "on":
                    me = self.api("getMe")
                    self.api("setMyCommands", commands=[{"command": c, "description": for_this_machine(d)} for c, d in COMMANDS])
                    self.state = "on"
                    self.desk.log(f"[Telegram] @{me.get('username')} is listening")
                got = self.api("getUpdates", offset=settings.load()["update_id"] + 1, timeout=50, allowed_updates=["message", "callback_query"])
                pause = 2.0
            except TelegramError as exc:
                if exc.code in (401, 404):
                    self.state = "Telegram does not accept the token in the Keychain."
                    self.desk.log(f"[Telegram] {self.state}")
                    return
                self.state = "Another program is using this bot." if exc.code == 409 else "Can't reach Telegram. Trying again."
                self._quit.wait(max(pause, exc.wait)); pause = min(60.0, pause * 2)
                continue
            for u in got:
                settings.save(update_id=int(u["update_id"]))     # first: a message that breaks something is not read twice
                try:
                    self.take(u)
                except Exception as exc:
                    self.desk.log(f"[Telegram] {type(exc).__name__}: {scrub(exc)}")
                    self.say("That message tripped me up. Nothing was done with it.")

    def stop(self) -> None:
        self._quit.set()
        self.api.close()                                       # or Telegram thinks two of us are asking for a minute

    def take(self, u: dict) -> None:
        msg, press = u.get("message"), u.get("callback_query")
        who = (press or msg or {}).get("from") or {}
        chat = ((press or {}).get("message") or msg or {}).get("chat") or {}
        mine = self.chat
        if not mine:
            if msg and chat.get("type") == "private" and who.get("id") and not who.get("is_bot"):
                name = " ".join(str(who.get(k) or "") for k in ("first_name", "last_name")).strip()[:60]
                self.stranger = (int(who["id"]), name or "somebody")
                self.desk.log(f"[Telegram] first message came from id {who['id']}; confirm it in the hub")
                self.desk.changed()
            return
        if who.get("id") != mine or chat.get("id") != mine or chat.get("type") != "private":
            self.desk.log(f"[Telegram] ignored a message from id {who.get('id')}")
            return
        if press:
            return self._pressed(press)
        sent = float(msg.get("date") or 0)
        text = str(msg.get("text") or msg.get("caption") or "").strip()
        if text.startswith("/") and "text" in msg:
            return self._command(text)
        if settings.load()["locked"]:
            self.say("I'm locked. Unlock me on the Phone page of the hub, at the Mac.")
            return
        if sent and time.time() - sent > 12 * 3600:
            self.say(f"This is from {time.strftime('%A %H:%M', time.localtime(sent))}, so I haven't done it: “{text[:200] or 'a file or voice note'}”. Send it again if you still want it.")
            return
        if v := msg.get("voice") or msg.get("audio"):
            return self._voice(v)
        files = self._keep(msg)
        if files is not None and not text:
            self._fresh_files = (time.time(), (self._fresh_files[1] if time.time() - self._fresh_files[0] < 600 else []) + files)
            if files:
                self.say(f"Saved to Jarvis Inbox: {', '.join(Path(f).name for f in files)}. What should I do with {'it' if len(files) == 1 else 'them'}?", quiet=True)
            return
        if text:
            self._said(text, files or [])

    def _said(self, text: str, files=()) -> None:
        for q in list(self._questions.values()):               # he asked something, and this is the answer
            if q.text_wanted and not q.done.is_set():
                q.answer = text; q.done.set()
                return
        if not files and time.time() - self._fresh_files[0] < 600:
            files = self._fresh_files[1]
        self._fresh_files = (0.0, [])
        self.accepted(self.desk.queue.add("telegram", text, files))

    def _keep(self, msg: dict) -> list[str] | None:
        """Photos and files into the Inbox. None: there were none. []: it did not work, and it said so."""
        photo, doc = msg.get("photo"), msg.get("document") or msg.get("video")
        if not photo and not doc:
            return None
        item = photo[-1] if photo else doc
        if int(item.get("file_size") or 0) > BIGGEST_IN:
            self.say("Telegram only lets me fetch files up to 20 MB. Send a smaller one, or AirDrop it.")
            return []
        INBOX.mkdir(exist_ok=True)
        stamp = time.strftime("%Y-%m-%d %H.%M.%S")
        to = free_spot(INBOX, safe_name(item.get("file_name", ""), f"photo {stamp}.jpg" if photo else f"file {stamp}"))
        try:
            return [str(self.api.download(item["file_id"], to))]
        except TelegramError as exc:
            self.say(f"That file didn't arrive: {exc}. Send it again?")
            return []

    def _voice(self, v: dict) -> None:
        if int(v.get("duration") or 0) > 300:
            self.say("That's over five minutes. Give me the order in a shorter one.")
            return
        ogg = free_spot(self.desk.scratch(), f"voice-{time.time_ns()}.ogg")
        try:
            text, sure = self.desk.hear(self.api.download(v["file_id"], ogg))
        except Exception as exc:
            self.desk.log(f"[Telegram] voice: {type(exc).__name__}: {scrub(exc)}")
            self.say("I couldn't listen to that one. Try again, or type it.")
            return
        finally:
            ogg.unlink(missing_ok=True)
        if not text:
            self.say("I couldn't make out any words.")
        elif sure < .5:
            key = str(next(self._ids)); self._unsure = (key, text)
            self.say(f"I'm not sure I got that: “{text}”. Go ahead with it?", [("Yes", f"heard:{key}"), ("No", f"no:{key}")])
        else:
            self.say(f"I heard: “{text}”", quiet=True)
            self._said(text)

    _unsure = ("", "")

    def _pressed(self, press: dict) -> None:
        kind, _, what = str(press.get("data") or "").partition(":")
        note = ""
        if settings.load()["locked"] and kind not in ("no", "drop"):
            note = "Locked. Unlock at the Mac."
        elif kind in ("yes", "no"):
            q = self._questions.get(what)
            if q is not None and time.time() <= q.until:
                q.answer = kind == "yes"; q.done.set()
            elif kind == "yes":
                note = "That question has run out."
        elif kind == "heard" and what == self._unsure[0]:
            text, self._unsure = self._unsure[1], ("", "")
            self._said(text)
        elif kind in ("again", "rest") and what.isdigit():
            old = self.desk.queue.get(int(what))
            if old:
                self.accepted(self.desk.queue.add("telegram", old.unfinished if kind == "rest" and old.unfinished else old.text, old.attachments))
        elif kind == "do" and what in QUICK:
            self.accepted(self.desk.queue.add("telegram", QUICK[what][1]))
        elif kind == "shot":
            self._command("/screenshot")
        elif kind == "drop" and what.isdigit():
            note = self.desk.worker.cancel(int(what))
        try:
            self.api("answerCallbackQuery", callback_query_id=press["id"], text=for_this_machine(note)[:190])
        except TelegramError:
            pass                                               # it only stops the button from spinning

    def _command(self, text: str) -> None:
        name, _, rest = text[1:].partition(" ")
        name, rest = name.split("@")[0].lower(), rest.strip().lower()
        d = self.desk
        if name == "lock":
            d.lock()
            self.say("Locked. I take no orders until you unlock me on the Phone page of the hub, at the Mac.")
        elif settings.load()["locked"]:
            self.say("I'm locked. Unlock me on the Phone page of the hub, at the Mac.")
        elif name == "status":
            self.say(d.status())
        elif name == "menu":
            self.say("What shall I do?", [*((word, f"do:{k}") for k, (word, _order) in QUICK.items()), ("Screenshot", "shot:")])
        elif name == "again":
            last = next((o for o in d.queue.recent(20) if o.source in ("telegram", "siri")), None)
            if last is None:
                self.say("There is no order to repeat yet.")
            else:
                self.accepted(d.queue.add("telegram", last.text, last.attachments))
        elif name == "list":
            rows = d.queue.recent(10)
            self.say("\n".join(f"#{o.id} {o.status.replace('_', ' ')}: {o.text[:60]}" + (f"\n    {o.result_text[:90]}" if o.result_text else "") for o in rows) or "Nothing yet.")
        elif name == "cancel":
            n = re.sub(r"\D", "", rest)
            self.say(d.worker.cancel(int(n)) if n else (d.worker.cancel(d.worker.now.id) if d.worker.now else "Nothing is running. /cancel 12 drops task 12."))
        elif name in ("awake", "voice"):
            if rest not in ("on", "off"):
                self.say(f"/{name} on or /{name} off")
            elif name == "voice":
                settings.save(voice=rest == "on")
                self.say("Reports come as a voice note too." if rest == "on" else "Reports are text only.")
            else:
                settings.save(awake=rest == "on")
                self.say(d.awake.set(rest == "on"))
        elif name == "screenshot":
            if power.lid_closed() or power.screen_locked():
                self.say("The lid is shut or the Mac is locked, so there is no screen to show.")
            else:
                f = d.screenshot()
                if not (f and self.send_file(f, "The screen now", "photo")):
                    self.say("I couldn't take a picture of the screen. JARVIS may need the Screen Recording permission.")
                if f:
                    f.unlink(missing_ok=True)
        elif name == "logs":
            self.say(d.logs(50)[-LONGEST:] or "The log is empty.")
        else:
            self.say(HELP)


def _av_audio(source: Path, rate: int):
    """Mono 16-bit blocks of a sound file, through PyAV: it comes with faster-whisper, so a PC needs no ffmpeg."""
    import av
    with av.open(str(source)) as f:
        to = av.AudioResampler(format="s16", layout="mono", rate=rate)
        for frame in f.decode(audio=0):
            yield from to.resample(frame)
        yield from to.resample(None)


def _av_ogg(wav: Path, ogg: Path) -> bool:
    import av
    with av.open(str(ogg), "w", format="ogg") as out:
        s = out.add_stream("libopus", rate=48_000, layout="mono")
        s.bit_rate = 32_000
        for frame in _av_audio(wav, 48_000):
            frame.pts = None
            out.mux(s.encode(frame))
        out.mux(s.encode(None))
    return ogg.stat().st_size > 0


def to_ogg(wav: Path, ogg: Path) -> bool:
    if not ffmpeg():
        return _av_ogg(wav, ogg)
    r = subprocess.run([ffmpeg(), "-y", "-loglevel", "error", "-i", str(wav), "-c:a", "libopus", "-b:a", "32k", str(ogg)], capture_output=True, timeout=120)
    return r.returncode == 0


def to_pcm(sound: Path) -> bytes:
    """16 kHz mono, the way the ears want it."""
    if not ffmpeg():
        return b"".join(f.to_ndarray().tobytes() for f in _av_audio(sound, 16_000))
    r = subprocess.run([ffmpeg(), "-loglevel", "error", "-i", str(sound), "-ar", "16000", "-ac", "1", "-f", "s16le", "-"], capture_output=True, timeout=120)
    if r.returncode:
        raise RuntimeError("ffmpeg could not read the voice note")
    return r.stdout


def ffmpeg() -> str:
    """"" where there is none."""
    from core import opener
    return opener.program("ffmpeg", mac=("/opt/homebrew/bin/ffmpeg", "/usr/local/bin/ffmpeg"))
