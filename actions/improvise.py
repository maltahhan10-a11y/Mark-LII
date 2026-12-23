"""Improvising mode: Jarvis writes the message, you approve it, then it goes.

"Send a message to Sarah asking if we can go out for dinner" and "write an
email to my advisor asking to switch from physics to business" are not
dictation -- nobody said what the words should be. In improvising mode the
assistant composes them itself, from the request, what it knows about the
person, and (for a reply) the last thing they said. It is the one place the
assistant writes in the user's name, so it is the one place that always
asks: the draft is read back word for word, and nothing leaves the machine
until the user says yes.

The flow is three tool calls and lives entirely here so the model cannot
shortcut it:

    propose  -- park a draft: channel, recipient, text (subject for email).
                The recipient is resolved *now*, so an unknown name fails
                before anything is read out. Returns the draft with an
                instruction to read it back verbatim and ask.
    send     -- deliver the parked draft. Refuses if there is none, or if it
                has gone stale.
    cancel   -- drop it.
    context  -- for a reply: the last message from that person (iMessage or
                Mail) plus what memory holds about them, so the draft can
                actually answer what was asked.

Dictated messages ("text Mum: running late") keep using the plain imessage /
send_message tools and are not gated -- the user already said the words.
"""
from __future__ import annotations

import re
import sys
import threading
import time
from dataclasses import dataclass, field

from actions import imessage as _im
from actions import apple_native as _mail

# A draft that has sat unconfirmed this long is not what the user is saying
# yes to any more.
DRAFT_TTL_S = 300.0

CHANNELS = ("imessage", "email", "whatsapp", "telegram")


@dataclass
class Draft:
    channel: str
    to: str
    resolved: str
    body: str
    subject: str = ""
    at: float = field(default_factory=time.monotonic)

    @property
    def stale(self) -> bool:
        return time.monotonic() - self.at > DRAFT_TTL_S


_pending: Draft | None = None
_lock = threading.Lock()


# ── recipients ──────────────────────────────────────────────────────────────

def _lookup_email(name: str) -> str | None:
    """An email address for `name`: saved contacts first, then Contacts.app."""
    if "@" in name:
        return name.strip()
    saved = _im._load_contacts().get(name.strip().lower())
    if saved and "@" in saved:
        return saved
    script = f'''
        tell application "Contacts"
            set matchedPeople to people whose name contains "{_im._escape(name)}"
            if (count of matchedPeople) > 0 then
                set p to item 1 of matchedPeople
                if (count of emails of p) > 0 then
                    return value of email 1 of p
                end if
            end if
        end tell
    '''
    if sys.platform == "win32":
        from core.win import office
        return office.address_of(name)
    ok, out = _im._run_applescript(script, timeout=10)
    out = (out or "").strip()
    return out if ok and "@" in out else None


def _resolve(channel: str, to: str) -> tuple[str | None, str]:
    """(resolved recipient, error). One of the two is empty."""
    if channel == "email":
        addr = _lookup_email(to)
        if not addr:
            return None, (f"I don't have an email address for {to}. Tell me the "
                          "address, or save it with the imessage add_contact action.")
        return addr, ""
    if channel == "imessage":
        resolved = _im._resolve_contact(to)
        if not _im._is_phone_or_email(resolved):
            return None, (f"I don't have a number for {to}. Tell me the number, or "
                          "save it with the imessage add_contact action.")
        return resolved, ""
    return to, ""       # whatsapp / telegram take a name and find it themselves


def _normalise_channel(raw: str | None, to: str) -> str:
    c = (raw or "").strip().lower().replace("-", "_").replace(" ", "_")
    if c in ("mail", "e_mail", "email", "gmail"):
        return "email"
    if c in CHANNELS:
        return c
    if not c:
        return "email" if "@" in (to or "") else "imessage"
    return "imessage"           # "text", "sms", "message", anything else


# ── context for a reply ─────────────────────────────────────────────────────

def _last_email_from(name: str) -> str:
    if sys.platform == "win32":
        from core.win import office
        return office.last_from(name)
    err = _mail._check_macos()
    if err:
        return ""
    safe = _mail._escape_applescript(name)
    script = f'''
tell application "Mail"
    set inboxMessages to messages of inbox
    repeat with msg in inboxMessages
        try
            if (sender of msg contains "{safe}") then
                set body to content of msg
                if (length of body) > 1200 then set body to text 1 thru 1200 of body
                return "Subject: " & subject of msg & linefeed & "From: " & sender of msg & linefeed & "Date: " & date received of msg & linefeed & linefeed & body
            end if
        end try
    end repeat
    return ""
end tell
'''
    ok, out = _mail._run_applescript(script, timeout=45)
    return (out or "").strip() if ok else ""


def _person_facts(name: str) -> str:
    try:
        from actions.people import facts_for
        facts = facts_for(name)
    except Exception:
        return ""
    if not facts:
        return ""
    return "; ".join(f"{k.replace('_', ' ')}: {v}" for k, v in list(facts.items())[:8])


def _user_name() -> str:
    try:
        import json
        from pathlib import Path
        cfg = json.loads((Path(__file__).resolve().parent.parent / "config" /
                          "api_keys.json").read_text(encoding="utf-8"))
        return (cfg.get("user_name") or "").strip()
    except Exception:
        return ""


def context(channel: str, to: str) -> str:
    parts = []
    if channel == "email":
        last = _last_email_from(to)
        if last:
            parts.append(f"Latest email from {to}:\n{last}")
    else:
        last = _im._get_latest_from(to)
        if last and not last.startswith(("No messages", "Please", "Messages database", "Could not")):
            parts.append(last)
    facts = _person_facts(to)
    if facts:
        parts.append(f"What I know about {to}: {facts}")
    me = _user_name()
    if me:
        parts.append(f"The message is from {me}.")
    if not parts:
        return (f"[IMPROVISE_CONTEXT] Nothing on file from or about {to}. Write the "
                "message from the request alone, then call improvise(action='propose').")
    return ("[IMPROVISE_CONTEXT]\n" + "\n\n".join(parts) +
            "\n\nNow write the message in the user's voice -- natural, the length the "
            "occasion needs, no sign-off theatrics -- and call improvise(action='propose') "
            "with it.")


# ── the gate ────────────────────────────────────────────────────────────────

def _readback_instruction(d: Draft) -> str:
    where = f"{d.to}" + (f" ({d.resolved})" if d.resolved != d.to else "")
    head = f"[DRAFT_READY] {d.channel} to {where}."
    if d.channel == "email":
        head += f" Subject: {d.subject}"
    return (
        f"{head}\n---\n{d.body}\n---\n"
        "Read the message above back to the user WORD FOR WORD, in the language it "
        "is written in, then ask in one short sentence whether to send it. Do NOT "
        "send yet. If they want changes, call improvise(action='propose') again with "
        "the new text. Only when they clearly say yes, call improvise(action='send')."
    )


def _propose(channel: str, to: str, body: str, subject: str) -> str:
    global _pending
    if not to:
        return "Who is it for? I need a recipient."
    if not body:
        return "I need the message text to propose it."
    channel = _normalise_channel(channel, to)
    if channel == "email" and not subject:
        subject = _subject_from(body)
    resolved, err = _resolve(channel, to)
    if err:
        return err
    d = Draft(channel=channel, to=to, resolved=resolved, body=body.strip(),
              subject=subject.strip())
    with _lock:
        _pending = d
    return _readback_instruction(d)


def _subject_from(body: str) -> str:
    """A fallback subject when the model did not give one: the first real
    sentence after the greeting, trimmed to a handful of words."""
    text = re.sub(r"^\s*(hi|hello|hey|dear|good (morning|afternoon|evening))\b[^,\n]*[,\n]\s*",
                  "", body.strip(), flags=re.I)
    text = re.sub(r"\b(Dr|Mr|Mrs|Ms|Prof|Sr|Jr)\.", r"\1", text)   # not sentence ends
    first = re.split(r"(?<=[.!?])\s|\n", text, maxsplit=1)[0].strip()
    words = first.rstrip(".!?,;:").split()
    return " ".join(words[:8]) or "Hello"


def _send(player=None) -> str:
    global _pending
    with _lock:
        d, _pending = _pending, None
    if d is None:
        return ("There's no draft waiting. Call improvise(action='propose') first, read "
                "it back, and send only after the user says yes.")
    if d.stale:
        return ("That draft is more than five minutes old, so I've dropped it rather "
                "than send something the user may not remember. Propose it again.")

    if d.channel == "email":
        result = _mail.mail_send(d.resolved, d.subject, d.body)
    elif d.channel == "imessage":
        result = _im._send_imessage(d.resolved, d.body)
    else:
        from actions.send_message import send_message
        result = send_message({"receiver": d.to, "message_text": d.body,
                               "platform": d.channel}, player=player)
    if player is not None:
        try:
            player.write_log(f"[Improvise] {d.channel} → {d.to}: {d.body[:80]}")
        except Exception:
            pass
    return result


def _cancel() -> str:
    global _pending
    with _lock:
        had, _pending = _pending is not None, None
    return "Draft dropped." if had else "There was no draft to drop."


def _status() -> str:
    with _lock:
        d = _pending
    if d is None or d.stale:
        return "No draft is waiting."
    return _readback_instruction(d)


def improvise(parameters: dict, player=None) -> str:
    params = parameters or {}
    action = (params.get("action") or "propose").strip().lower().replace("-", "_")
    to = (params.get("to") or params.get("recipient") or "").strip()
    channel = params.get("channel") or ""

    if player is not None:
        try:
            player.write_log(f"[Improvise] {action}" + (f" → {to}" if to else ""))
        except Exception:
            pass

    if action in ("context", "reply_context", "lookup"):
        return context(_normalise_channel(channel, to), to)
    if action in ("propose", "draft", "compose", "write", "revise"):
        return _propose(channel, to, (params.get("body") or params.get("message") or "").strip(),
                        (params.get("subject") or "").strip())
    if action in ("send", "confirm", "approve", "yes"):
        return _send(player)
    if action in ("cancel", "discard", "drop", "no"):
        return _cancel()
    if action in ("status", "pending", "read_back"):
        return _status()
    return f"Unknown improvise action '{action}'. Use context, propose, send, cancel or status."
