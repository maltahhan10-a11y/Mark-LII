"""The guardian: who is at the machine, and what to do when it is not you.

Every start-up begins with a face scan. If the owner is in front of the
camera within the scan window, nothing happens and nobody notices. If they
are not -- the camera sees a stranger, or nobody at all -- the Mac is locked,
and the owner is told on their phone: an iMessage that says who (if anyone)
was seen, with a photo when there is one, asking whether to let them in.
"Allow" from the owner's number unlocks the machine; "deny", or no answer,
leaves it locked. The same message goes to the remote dashboard, so a phone
that already has the page open sees it at once.

The lock itself is the ordinary macOS screen lock (the session keeps
running, so Jarvis keeps listening to the *phone*), and the unlock is the
ordinary login: the display is woken and the account password typed in. The
password never lives in a config file -- it is read from the macOS Keychain,
where the owner puts it once:

    security add-generic-password -s MarkLII -a "$USER" -w

That is also what lets the owner, from their phone, say "unlock my Mac and
open the report" from the other side of the house: the dashboard is
authenticated, the owner's phone is the second factor, and the guardian types
the password so nobody has to.

While the machine is locked, the local microphone is ignored and every tool
except this one is refused; a stranger who sat down cannot talk their way
in, and the phone is the only way back.

On Windows the same rules hold with Windows' own parts. Face ID
(core/face_unlock.py) takes the place of Touch ID and opens Jarvis at start-up.
No program may type into the Windows lock screen, so the lock is a curtain of
our own (core/win/curtain.py) that a face or the phone can lift; closing it any
other way, or answering DENY, locks Windows itself. `guardian_lock: "windows"`
in the config uses the Windows lock from the start, and then only signing in
at the PC opens it. Telegram and the dashboard take the place of iMessage.
"""
from __future__ import annotations

import getpass
import json
import re
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from config import MACHINE

BASE_DIR = Path(__file__).resolve().parent.parent
CONFIG_PATH = BASE_DIR / "config" / "api_keys.json"
KEYCHAIN_SERVICE = "MarkLII"
_WIN = sys.platform == "win32"

SCAN_SECONDS = 20.0          # how long the start-up scan waits for the owner
SCAN_EVERY = 2.5             # seconds between looks
REPLY_TIMEOUT = 600.0        # how long a locked machine waits for the phone
REPLY_POLL = 4.0
FACE_RECHECK = 6.0           # while locked, how often the camera is checked for the owner
OWNER_SAMPLES = 30           # how many views of the owner's face are kept

_ALLOW = re.compile(r"\b(allow|yes|ok|okay|let (them|him|her) in|unlock|approve|go ahead)\b", re.I)
_DENY = re.compile(r"\b(deny|no|don'?t|block|keep it locked|lock|refuse)\b", re.I)


def _cfg() -> dict:
    try:
        return json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {}


def enabled() -> bool:
    return bool(_cfg().get("guardian_enabled", True))


def owner_name() -> str:
    c = _cfg()
    return (c.get("owner_name") or c.get("user_name") or "").strip()


def owner_faces() -> list[str]:
    """Names in faces.json that count as the owner.

    `owner_faces` in config, else the owner's name matched loosely against
    the enrolled names -- "Muhammad" on the face roll is "Mohammad Altahhan"
    in the config, and they must not be strangers to each other.
    """
    c = _cfg()
    explicit = c.get("owner_faces")
    if isinstance(explicit, list) and explicit:
        return [str(n) for n in explicit]
    try:
        from actions.face_id import _load_faces
        from actions.people import _norm, _phonetic
    except Exception:
        return [owner_name()] if owner_name() else []
    me = owner_name()
    if not me:
        return []
    me_first = _phonetic(me.split()[0])
    out = []
    for name in _load_faces():
        first = _phonetic(name.split()[0])
        if _norm(name) == _norm(me) or _norm(name) in _norm(me) or first == me_first:
            out.append(name)
    return out or [me]


def owner_phone() -> str:
    c = _cfg()
    ph = (c.get("owner_phone") or "").strip()
    if ph:
        return ph
    try:
        from actions.imessage import _load_contacts
        contacts = _load_contacts()
        for key in ("me", "myself", "my phone", "owner"):
            if contacts.get(key):
                return contacts[key]
    except Exception:
        pass
    return ""


# ── state ───────────────────────────────────────────────────────────────────

@dataclass
class State:
    locked: bool = False
    verified: bool = False           # the owner was seen this session
    last_seen: str = ""              # who the camera last saw
    reason: str = ""
    asked_at: float = 0.0            # when the owner was asked on the phone
    owner_score: float = 0.0         # best match against the owner on the last look
    checking: bool = False           # Face ID is still deciding whether to open (Windows)
    log: Callable[[str], None] = field(default=lambda m: print(f"[Guardian] {m}"))
    notify: Callable[[dict], None] | None = None   # dashboard push

    @property
    def held(self) -> bool:
        """Nobody has been let in yet: no microphone, no tools."""
        return self.locked or self.checking


state = State()
_lock = threading.Lock()


def _say(msg: str) -> None:
    try:
        state.log(msg)
    except Exception:
        pass


# ── looking ─────────────────────────────────────────────────────────────────

def _owner_score(engine, embedding) -> float:
    """How closely this face matches any stored view of the owner."""
    from core import face_unlock
    views = face_unlock.owner_views()
    return 0.0 if views is None else max(0.0, face_unlock.score(embedding, views))


def look() -> tuple[list[str], bytes | None]:
    """Who the camera sees right now: (names, annotated jpeg or None).

    Unknown people come back as 'stranger'; an empty list means nobody.
    `state.owner_score` is left holding the best match against the owner's
    stored views -- purely for the log, so "saw a stranger at 0.31" tells the
    owner their enrolment needs more views rather than leaving them guessing.
    """
    from actions import face_id as fid

    engine, err = fid._load()
    if err:
        raise RuntimeError(err)
    frames = fid._capture_many(2)
    if not frames:
        raise RuntimeError("camera unavailable")
    groups = fid._group_faces(engine, frames)
    names, rows = [], []
    state.owner_score = 0.0
    for group in groups[:6]:
        emb = fid._embed(engine, group["frame"], group["face"])
        who, _score = fid._identify(engine, emb)
        state.owner_score = max(state.owner_score, _owner_score(engine, emb))
        names.append(who or "stranger")
        rows.append((group["face"], {}, who))
    image = None
    try:
        image = fid._annotate(engine, frames[0], rows) if rows else None
    except Exception:
        pass
    return names, image


def owner_present(names: list[str]) -> bool:
    mine = {n.lower() for n in owner_faces()}
    return any(n.lower() in mine for n in names)


# ── locking and unlocking ───────────────────────────────────────────────────

def screen_is_locked() -> bool | None:
    """What the system says: True locked, False not, None if it cannot be asked."""
    if _WIN:
        from core.win import system
        return True if _curtain_up() else system.is_locked()
    if sys.platform != "darwin":
        return None
    try:
        import Quartz
        d = Quartz.CGSessionCopyCurrentDictionary() or {}
        return bool(d.get("CGSSessionScreenIsLocked", False))
    except Exception:
        pass
    try:
        out = subprocess.run(["ioreg", "-n", "Root", "-d1", "-a"],
                             capture_output=True, text=True, timeout=5).stdout
        if "CGSSessionScreenIsLocked" not in out:
            return False
        tail = out.split("CGSSessionScreenIsLocked", 1)[1][:80]
        return "<true/>" in tail
    except Exception:
        return None


_CGSESSION = ("/System/Library/CoreServices/Menu Extras/User.menu/Contents/"
              "Resources/CGSession")


def _try_lock() -> bool:
    """Lock the screen by whichever means this Mac honours, and verify."""
    if _WIN:
        return _lock_windows()
    attempts = (
        ["osascript", "-e",
         'tell application "System Events" to keystroke "q" using {command down, control down}'],
        [_CGSESSION, "-suspend"],
        ["pmset", "displaysleepnow"],
    )
    for cmd in attempts:
        try:
            subprocess.run(cmd, capture_output=True, timeout=10)
        except Exception:
            continue
        time.sleep(1.5)
        if screen_is_locked():
            return True
    return bool(screen_is_locked())


def lock_screen(reason: str = "") -> str:
    with _lock:
        state.locked = True
        state.reason = reason
    hard = _try_lock() if sys.platform == "darwin" or _WIN else False
    if hard:
        _say(f"locked ({reason or 'requested'})")
        _watch_for_keyboard_unlock()
    else:
        # The screen would not lock (no Accessibility permission, or the lock
        # setting is off). The guardian still holds: the microphone is dropped
        # and every tool refuses until the owner clears it from the phone.
        _say(f"could not lock the screen -- holding Jarvis instead ({reason or 'requested'}). "
             + ("" if _WIN else "Grant Accessibility permission, or turn on 'require password immediately'."))
    _push({"type": "guardian", "state": "locked", "reason": reason, "hard": hard})
    return "Locked." if hard else "I couldn't lock the screen, but I'm holding everything until you clear me."


def _watch_for_keyboard_unlock() -> None:
    """The owner typing their password at the Mac is as good as ALLOW."""
    def _run():
        if _WIN:
            _watch_windows_sign_in()
            return
        while True:
            time.sleep(3.0)
            with _lock:
                if not state.locked:
                    return
            if screen_is_locked() is False:
                with _lock:
                    state.locked = False
                    state.verified = True
                    state.reason = ""
                _say("unlocked at the keyboard")
                _push({"type": "guardian", "state": "unlocked", "by": "keyboard"})
                return
    threading.Thread(target=_run, daemon=True, name="guardian-watch").start()


# ── the lock on Windows ─────────────────────────────────────────────────────

_curtain = None                      # core.win.curtain.Curtain while it is drawn
_face_busy = threading.Lock()        # one Face ID attempt at a time
_failed_faces = 0
MAX_FAILED_FACES = 5                 # then the PC goes to the Windows lock screen


def _curtain_up() -> bool:
    c = _curtain
    return c is not None and c.up


def _curtain_say(text: str) -> None:
    if _curtain_up():
        _curtain.say(text)


def _lock_windows() -> bool:
    """Draw the curtain, or lock Windows itself when that is what the owner
    chose or the curtain would not come up."""
    global _curtain, _failed_faces
    if _curtain_up():
        return True
    _failed_faces = 0
    if str(_cfg().get("guardian_lock") or "curtain").lower() != "windows":
        try:
            from core.win.curtain import Curtain
            c = Curtain(on_face=_face_button, on_broken=_curtain_broken)
            if c.close_over("Look at the camera, or answer on your phone."):
                _curtain = c
                return True
        except Exception as exc:
            _say(f"the lock window did not open ({exc}); locking Windows instead")
    return _windows_lock_screen()


def _windows_lock_screen() -> bool:
    from core.win import system
    return bool(system.is_locked() or (system.lock_workstation()
                                       and system.wait_until(system.is_locked, 6.0)))


def _curtain_broken(why: str) -> None:
    global _curtain
    _curtain = None
    with _lock:
        if not state.locked:
            return
    _say(f"{why}; Windows is locked")
    _windows_lock_screen()


def escalate() -> None:
    """From the curtain to the real lock screen, which no phone can open."""
    global _curtain
    c = _curtain
    if _windows_lock_screen() and c is not None:
        _curtain = None
        c.lift()


def _face_button() -> None:
    """'Unlock with Face ID' was pressed on the curtain."""
    global _failed_faces
    from core import face_unlock
    if not _face_busy.acquire(blocking=False):
        return
    try:
        _curtain_say("Look at the camera.")
        got = face_unlock.authenticate(f"Unlock {MACHINE}", timeout=25.0, say=_curtain_say)
        if got.ok:
            unlock_screen("owner (Face ID)")
            return
        _failed_faces += 1
        _say(f"Face ID did not match: {got.detail}")
        if _failed_faces >= MAX_FAILED_FACES:
            escalate()
        elif got.method:
            _curtain_say("That didn't match. Try again, answer on your phone, or use Windows sign-in.")
        else:
            _curtain_say("Face ID isn't set up here. Answer on your phone, or use Windows sign-in.")
    finally:
        _face_busy.release()


def _watch_windows_sign_in() -> None:
    """Signing in to Windows is as good as ALLOW. It only counts after the real
    lock screen has been seen: a curtain that vanished is not a sign-in."""
    from core.win import system
    was_locked = False
    while True:
        time.sleep(1.0)
        with _lock:
            if not state.locked:
                return
        if _curtain_up():
            continue
        now = system.is_locked()
        if now:
            was_locked = True
        elif now is False and was_locked:
            _cleared("Windows sign-in")
            return


def _cleared(who: str) -> None:
    with _lock:
        state.locked = False
        state.verified = True
        state.reason = ""
    _say(f"unlocked by {who}")
    _push({"type": "guardian", "state": "unlocked", "by": who})


def _unlock_windows(who: str) -> str:
    global _curtain
    from core.win import system
    if system.is_locked():
        return ("Windows itself is locked, and Windows lets nobody unlock that from outside. "
                "Sign in at the PC with your face, fingerprint or PIN.")
    c, _curtain = _curtain, None
    _cleared(who)                    # before the curtain lifts, so its end is not read as a break-in
    if c is not None:
        c.lift()
    return "Unlocked."


def keychain_password() -> str:
    """The account password from the Keychain, or ''."""
    if sys.platform != "darwin":
        return ""
    try:
        out = subprocess.run(
            ["security", "find-generic-password", "-s", KEYCHAIN_SERVICE,
             "-a", getpass.getuser(), "-w"],
            capture_output=True, text=True, timeout=10,
        )
        return out.stdout.strip() if out.returncode == 0 else ""
    except Exception:
        return ""


def has_password() -> bool:
    return bool(keychain_password())


def unlock_screen(who: str = "owner") -> str:
    """Wake the display and type the password. Needs Accessibility permission."""
    if _WIN:
        return _unlock_windows(who)
    pw = keychain_password()
    if not pw:
        return ("No password is stored, so I can't unlock the Mac. Put it in the "
                "Keychain once with:  security add-generic-password -s MarkLII "
                f"-a \"{getpass.getuser()}\" -w")
    try:
        import pyautogui
    except ImportError:
        return "pyautogui isn't installed, so I can't type the password."

    subprocess.run(["caffeinate", "-u", "-t", "3"], capture_output=True, timeout=10)
    time.sleep(0.8)
    pyautogui.FAILSAFE = False
    pyautogui.press("escape")          # dismiss the clock / wake the field
    time.sleep(0.9)
    pyautogui.write(pw, interval=0.03)
    time.sleep(0.2)
    pyautogui.press("enter")
    time.sleep(1.5)
    if screen_is_locked():
        return ("I typed the password but the Mac is still locked -- the app may not "
                "have Accessibility permission, or the stored password is wrong.")
    with _lock:
        state.locked = False
        state.verified = True
        state.reason = ""
    _say(f"unlocked by {who}")
    _push({"type": "guardian", "state": "unlocked", "by": who})
    return "Unlocked."


# ── telling the owner ───────────────────────────────────────────────────────

def _push(msg: dict) -> None:
    if state.notify is not None:
        try:
            state.notify(msg)
        except Exception:
            pass


def notify_owner(text: str, image: bytes | None = None) -> bool:
    """Message the owner's phone. Returns whether a message was sent."""
    from core import telegram
    if telegram.configured():
        try:
            return telegram.send(text, image, ask="ALLOW" in text)
        except Exception as exc:
            _say(str(exc))
            return False
    if sys.platform != "darwin":
        _say("no way to message your phone yet -- say 'connect my Telegram'")
        return False
    phone = owner_phone()
    if not phone:
        _say("no owner phone configured (owner_phone in config, or contact 'me')")
        return False
    try:
        from actions.imessage import _send_imessage
        result = _send_imessage(phone, text)
        sent = "sent" in result.lower()
        # Messaging your own number lands a copy in the same chat.db as an
        # incoming message, and "Reply ALLOW or DENY" then read as the answer
        # to itself. Remember what we sent so it can never be our reply.
        with _lock:
            state.sent_texts = (getattr(state, "sent_texts", []) + [text.strip().lower()])[-8:]
    except Exception as exc:
        _say(f"iMessage failed: {exc}")
        sent = False
    if sent and image:
        try:
            path = BASE_DIR / "config" / "guardian_last.jpg"
            path.write_bytes(image)
            _send_file(phone, path)
        except Exception:
            pass
    return sent


def _send_file(to: str, path: Path) -> None:
    from actions.imessage import _escape, _resolve_contact, _run_applescript
    resolved = _escape(_resolve_contact(to))
    _run_applescript(f'''
        tell application "Messages"
            set targetService to 1st account whose service type = iMessage
            set targetBuddy to buddy "{resolved}" of targetService
            send POSIX file "{path}" to targetBuddy
        end tell
    ''')


def _owner_reply_since(t0: float) -> str | None:
    """The owner's most recent message newer than `t0`, if any."""
    from core import telegram
    if telegram.configured():
        try:
            return telegram.reply_since(t0)
        except Exception:
            return None
    phone = owner_phone()
    if not phone:
        return None
    try:
        from actions.imessage import _get_latest_from
        latest = _get_latest_from(phone)
    except Exception:
        return None
    m = re.search(r"\[(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)\]\s*(.*)", latest or "", re.S)
    if not m:
        return None
    stamp = time.mktime(time.strptime(m.group(1), "%Y-%m-%d %H:%M:%S"))
    if stamp < t0 - 2:
        return None
    reply = m.group(2).strip()
    with _lock:
        sent = getattr(state, "sent_texts", [])
    low = reply.lower()
    if any(low == s or (len(low) > 20 and low in s) for s in sent):
        return None                         # our own words, echoed back
    if _ALLOW.search(reply) and _DENY.search(reply):
        return None                         # not a decision, a question
    return reply


def wait_for_decision(timeout: float | None = None) -> str:
    """Block until the owner answers on the phone: 'allow', 'deny' or 'timeout'."""
    if timeout is None:
        timeout = float(_cfg().get("guardian_reply_timeout", REPLY_TIMEOUT))
    t0 = time.time()
    with _lock:
        state.asked_at = t0
    last_look = 0.0
    # The owner at the Mac can answer on the sensor; nobody else can.
    touch = {"ok": False}
    try:
        from core import touch_id
        if not _WIN and touch_id.available() and not screen_is_locked():
            def _t():
                touch["ok"] = touch_id.verify("unlock JARVIS", timeout=timeout)
            threading.Thread(target=_t, daemon=True, name="guardian-touchid").start()
    except Exception:
        pass
    while time.time() - t0 < timeout:
        if touch["ok"]:
            _say("owner confirmed with Touch ID")
            return "allow"
        # A decision can also come straight from the dashboard, or from the
        # owner typing their password at the Mac.
        with _lock:
            if not state.locked:
                return "allow"
        # ...or from the owner simply turning up: their face is the credential
        # that was missing, so seeing it is an ALLOW.
        if time.time() - last_look >= FACE_RECHECK:
            last_look = time.time()
            if _owner_in_view():
                _say("owner arrived at the camera")
                return "allow"
        reply = _owner_reply_since(t0)
        if reply:
            if _ALLOW.search(reply) and not _DENY.search(reply):
                return "allow"
            if _DENY.search(reply):
                return "deny"
        time.sleep(REPLY_POLL)
    return "timeout"


def _owner_in_view() -> bool:
    if _WIN and not _curtain_up():
        return False                 # Windows' own lock screen looks for the face itself
    try:
        names, _ = look()
    except Exception:
        return False
    if names:
        state.last_seen = ", ".join(names)
    if not owner_present(names):
        return False
    if not _WIN:
        return True
    # A look says it resembles the owner. Opening the PC takes the full check.
    from core import face_unlock
    if not _face_busy.acquire(blocking=False):
        return False
    try:
        got = face_unlock.authenticate(f"Unlock {MACHINE}", timeout=15.0, say=_curtain_say)
        if not got.ok:
            _curtain_say("Look at the camera, or answer on your phone.")
        return got.ok
    finally:
        _face_busy.release()


def _account_name() -> str:
    """The name on this computer's own account: 'Ada Lovelace', or 'ada'."""
    if _WIN:
        try:
            import ctypes
            buf, n = ctypes.create_unicode_buffer(256), ctypes.c_ulong(256)
            if ctypes.windll.secur32.GetUserNameExW(3, buf, ctypes.byref(n)) and buf.value.strip():       # 3: the display name
                return buf.value.strip()
        except Exception:
            pass
    import getpass
    try:
        return getpass.getuser().strip().title()
    except Exception:
        return "Owner"


def _remember_owner(name: str) -> None:
    import json
    try:                                    # read afresh: this file also holds the API key
        cfg = json.loads(CONFIG_PATH.read_text(encoding="utf-8")) if CONFIG_PATH.exists() else {}
    except Exception as exc:
        _say(f"settings could not be read, so the owner's name was not saved: {exc}")
        return
    cfg["owner_name"] = name
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = CONFIG_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(cfg, indent=4), encoding="utf-8")
    tmp.replace(CONFIG_PATH)


def learn_owner(seconds: float = 8.0, say: Callable[[str], None] | None = None, name: str = "") -> str:
    """Enrol the owner's face properly: many views, over a few seconds, at
    the angles a day at the desk actually produces. Four stills from one
    sitting is what makes a real owner read as a stranger in other light."""
    from actions import face_id as fid

    engine, err = fid._load()
    if err:
        return err
    # Whose computer this is has to be known once. A name given now only counts
    # while there is no owner: it can never rename, or replace, the one there is.
    known = (owner_faces() or [owner_name()])[0]
    label = known or " ".join(str(name or "").split())[:60] or _account_name()
    cues = ["Look at the camera.", "Turn your head a little to the left.",
            "And to the right.", "Tilt your chin up, then down.", "Lean back a bit."]
    from core import face_unlock
    if _WIN:
        refused = face_unlock.may_enrol()
        if refused:
            return refused
    people = fid._load_faces()
    samples = []
    t0 = time.time()
    i = 0
    # One camera session for the whole enrolment, not one per view.
    for frame in face_unlock.frames(time.monotonic() + seconds):
        if say and i < len(cues) and time.time() - t0 >= i * seconds / len(cues):
            threading.Thread(target=say, args=(cues[i],), daemon=True).start()
            i += 1
        faces = fid._detect(engine, frame)
        if faces:
            samples.append(fid._embed(engine, frame, faces[0]).flatten().tolist())
        time.sleep(0.25)
    if not samples:
        return "I never got a clear look at your face."
    people.setdefault(label, []).extend(samples)
    people[label] = people[label][-OWNER_SAMPLES:]
    fid._save_faces(people)
    if not known:
        _remember_owner(label)
    with _lock:
        state.verified = True
    return f"Learned {len(samples)} views of your face as {label} ({len(people[label])} stored)."


def _watch_for_owner_face() -> None:
    """After the phone has gone quiet: keep looking, and let the owner in
    the moment the camera sees them."""
    def _run():
        while True:
            time.sleep(FACE_RECHECK)
            with _lock:
                if not state.locked:
                    return
            if _owner_in_view():
                _say("owner arrived at the camera")
                unlock_screen("owner (camera)")
                return
    threading.Thread(target=_run, daemon=True, name="guardian-face").start()


# ── the start-up check ──────────────────────────────────────────────────────

def startup_check(player=None, scan_seconds: float | None = None) -> str:
    """Scan for the owner; lock and ask the phone if they are not there.

    Runs on its own thread from `start()`; returns a one-line outcome.
    """
    if not enabled():
        return "guardian disabled"
    if _WIN:
        try:
            opened = _open_with_face(player, scan_seconds)
        finally:
            state.checking = False
        return opened or _ask_the_owner(player)
    if not owner_faces():
        _say("no owner face enrolled -- say 'remember my face' first; not locking")
        return "no owner enrolled"

    seconds = scan_seconds if scan_seconds is not None else float(_cfg().get("guardian_scan_seconds", SCAN_SECONDS))
    _say(f"start-up scan for {owner_name() or 'the owner'} ({seconds:.0f}s)")
    deadline = time.time() + seconds
    seen: list[str] = []
    image = None
    looks = 0
    while time.time() < deadline:
        try:
            names, image = look()
            looks += 1
        except Exception as exc:
            _say(f"camera: {exc}")
            names = []
        if names:
            seen = names
            state.last_seen = ", ".join(names)
            _say(f"saw {', '.join(names)} (owner match {state.owner_score:.2f})")
        if owner_present(names):
            with _lock:
                state.verified = True
            _say(f"owner verified ({', '.join(names)})")
            _push({"type": "guardian", "state": "verified"})
            return "verified"
        time.sleep(SCAN_EVERY)

    if looks == 0:
        # No frame ever arrived. Locking on no evidence would lock the owner
        # out every time the camera is busy or unplugged, so this is logged
        # loudly and left alone.
        _say("camera never delivered a frame -- not locking")
        return "camera unavailable"

    who = ", ".join(seen) if seen else "nobody"
    if seen and state.owner_score >= 0.25:
        _say(f"note: that face scored {state.owner_score:.2f} against your stored views -- "
             "if it was you, say 'learn my face' for a better enrolment")
    lock_screen(f"owner not seen at start-up; saw {who}")
    return _ask(player, who, image if seen else None)


def _open_with_face(player=None, scan_seconds: float | None = None) -> str:
    """Face ID at start-up. An outcome, or '' once the PC has been locked."""
    from core import face_unlock
    how = face_unlock.method()
    if not how:
        _say("Face ID is not set up -- say 'learn my face' first; not locking")
        if player is not None and face_unlock.mode() != "off":
            try:
                player.notify("Face ID", "Not set up yet, so anyone can open Jarvis. Say \"set up Face ID\".",
                              key="faceid", timeout=20)
            except Exception:
                pass
        return "no owner enrolled"
    seconds = scan_seconds if scan_seconds is not None else float(_cfg().get("guardian_scan_seconds", SCAN_SECONDS))

    def show(text: str) -> None:
        _say(text)
        if player is not None:
            try:
                player.notify("Face ID", text, key="faceid", timeout=8)
            except Exception:
                pass
    show("Confirm with Windows Hello." if how == "hello" else "Look at the camera.")
    got = face_unlock.authenticate("Open Jarvis", timeout=seconds, unlocking=False, say=show)
    if not got.ok and got.detail == "camera unavailable":
        # No picture is no evidence about who is here. Windows Hello can still
        # ask; without it the owner is not locked out over an unplugged camera.
        from core.win import hello
        if not hello.available():
            _say("the camera never delivered a frame -- not locking")
            return "camera unavailable"
        got = face_unlock.Result(hello.verify("Open Jarvis", timeout=seconds), "hello", "not confirmed")
    if got.ok:
        with _lock:
            state.verified = True
        _say(f"owner verified ({got.method}{', ' + got.detail if got.detail else ''})")
        _push({"type": "guardian", "state": "verified"})
        return "verified"
    _say(f"Face ID: {got.detail}")
    lock_screen(f"Face ID did not see the owner ({got.detail})")
    return ""


def _ask_the_owner(player=None) -> str:
    image, names = None, []
    try:
        names, image = look()
    except Exception:
        pass
    state.last_seen = ", ".join(names) or "nobody"
    return _ask(player, state.last_seen, image if names else None)


def _ask(player, who: str, image: bytes | None) -> str:
    """The machine is locked: tell the owner and act on the answer."""
    if player is not None:
        try:
            player.write_log(f"SYS: Guardian locked the {MACHINE}, saw {who}.")
        except Exception:
            pass
    asked = notify_owner(
        f"MARK LII: I started up and didn't see you. The camera saw {who}. "
        f"The {MACHINE} is locked. Reply ALLOW to let them in, or DENY to keep it locked.",
        image,
    )
    _push({"type": "guardian", "state": "asking", "saw": who})
    if not asked:
        _say("no phone to ask -- the dashboard, the keyboard, or your face will unlock")

    decision = wait_for_decision()
    if decision == "allow":
        with _lock:
            still_locked = state.locked
        said = unlock_screen("owner (phone)") if still_locked else "Unlocked."
        notify_owner("Unlocked. I'll keep an eye on things." if said == "Unlocked." else said)
        return "allowed by owner"
    if decision == "deny":
        if _WIN:
            escalate()
        notify_owner("Understood, staying locked.")
        return "denied by owner"
    _watch_for_owner_face()
    return "locked; no answer"


def start(player=None, notify=None, log=None) -> threading.Thread | None:
    """Kick the start-up check off in the background."""
    if log is not None:
        state.log = log
    if notify is not None:
        state.notify = notify
    if not enabled():
        return None
    if _WIN:
        # "Opening Jarvis" means passing Face ID: until then nothing listens.
        from core import face_unlock
        state.checking = bool(face_unlock.method())
    t = threading.Thread(target=startup_check, args=(player,), daemon=True,
                         name="markii-guardian")
    t.start()
    return t


def status() -> str:
    faces = ", ".join(owner_faces()) or "none enrolled"
    parts = [
        f"{'Locked' if state.locked else 'Unlocked'}.",
        f"Owner {'verified this session' if state.verified else 'not yet seen'}.",
        f"Owner faces: {faces}.",
    ]
    if _WIN:
        from core import face_unlock, telegram
        parts += [face_unlock.describe(),
                  f"Phone: {'Telegram connected' if telegram.configured() else 'not connected'}.",
                  "Lock: " + ("Windows' own lock screen." if str(_cfg().get("guardian_lock")).lower() == "windows"
                              else "Jarvis's, which Face ID or your phone can open.")]
    else:
        parts += [f"Phone: {'configured' if owner_phone() else 'not configured'}.",
                  f"Unlock password: {'in Keychain' if has_password() else 'not stored'}."]
    if state.last_seen:
        parts.append(f"Last seen: {state.last_seen}.")
    return " ".join(parts)


def scan_now() -> str:
    names, _ = look()
    if not names:
        state.last_seen = "nobody"
        return "I can't see anyone."
    state.last_seen = ", ".join(names)
    if owner_present(names):
        with _lock:
            state.verified = True
        return f"I can see you ({', '.join(names)})."
    return f"I can see {', '.join(names)} -- not you."
