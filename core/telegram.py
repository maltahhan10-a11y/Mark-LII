"""The owner's phone, through a Telegram bot of their own.

iMessage only exists on a Mac. On Windows this carries the guardian's "someone
is at your PC, let them in?" and the answer. Set `telegram_bot_token` (from
@BotFather) in config/api_keys.json, then say "connect my Telegram": Jarvis
shows a six-digit code, and the chat that sends it to the bot becomes the only
chat that is listened to. Nobody else's message counts as an answer.
"""
from __future__ import annotations

import json
import re
import secrets
import threading
import time
import urllib.error
import urllib.request
import uuid

_offset = 0
_poll = threading.Lock()


def _cfg() -> dict:
    from core import models
    return models.config()


def _token() -> str:
    t = str(_cfg().get("telegram_bot_token") or "").strip()
    return t if re.fullmatch(r"\d+:[\w-]{20,}", t) else ""


def configured() -> bool:
    return bool(_token() and str(_cfg().get("telegram_chat_id") or "").strip())


def _api(method: str, fields: dict, photo: bytes | None = None, timeout: float = 15.0) -> dict:
    url = f"https://api.telegram.org/bot{_token()}/{method}"
    if photo is None:
        req = urllib.request.Request(url, json.dumps(fields).encode(), {"Content-Type": "application/json"})
    else:
        mark = uuid.uuid4().hex
        body = b""
        for k, v in fields.items():
            v = v if isinstance(v, str) else json.dumps(v)
            body += f'--{mark}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode()
        body += (f'--{mark}\r\nContent-Disposition: form-data; name="photo"; filename="look.jpg"\r\n'
                 "Content-Type: image/jpeg\r\n\r\n").encode() + photo + f"\r\n--{mark}--\r\n".encode()
        req = urllib.request.Request(url, body, {"Content-Type": f"multipart/form-data; boundary={mark}"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310 - fixed https host
            return json.loads(r.read())
    except urllib.error.HTTPError as exc:
        # The URL holds the token, so the exception itself is never passed on.
        raise RuntimeError(f"Telegram refused {method} ({exc.code})") from None
    except Exception as exc:
        raise RuntimeError(f"Telegram is unreachable ({type(exc).__name__})") from None


def send(text: str, photo: bytes | None = None, ask: bool = False) -> bool:
    """Message the owner. `ask` adds Allow and Deny buttons."""
    if not configured():
        return False
    fields: dict = {"chat_id": str(_cfg()["telegram_chat_id"])}
    if ask:
        fields["reply_markup"] = {"inline_keyboard": [[{"text": "Allow", "callback_data": "allow"},
                                                       {"text": "Deny", "callback_data": "deny"}]]}
    if photo:
        return bool(_api("sendPhoto", {**fields, "caption": text[:1000]}, photo).get("ok"))
    return bool(_api("sendMessage", {**fields, "text": text[:4000]}).get("ok"))


def _updates(wait: int = 0) -> list[dict]:
    global _offset
    with _poll:
        got = _api("getUpdates", {"offset": _offset, "timeout": wait,
                                  "allowed_updates": ["message", "callback_query"]},
                   timeout=wait + 15).get("result", [])
        if got:
            _offset = got[-1]["update_id"] + 1
    return got


def _pressed_after(t0: float, update: dict) -> bool:
    """A button press carries no time of its own, only its message's. Buttons
    on an older question must not answer this one."""
    return float(((update["callback_query"].get("message") or {}).get("date")) or 0) >= t0 - 30


def reply_since(t0: float) -> str | None:
    """The owner's newest answer sent after `t0`."""
    if not configured():
        return None
    chat, answer = str(_cfg()["telegram_chat_id"]), None
    for u in _updates():
        if "callback_query" in u:
            q = u["callback_query"]
            if str(q.get("from", {}).get("id")) == chat and _pressed_after(t0, u):
                answer = q.get("data") or answer
                try:
                    _api("answerCallbackQuery", {"callback_query_id": q["id"], "text": "Got it"})
                except Exception:
                    pass
        elif "message" in u:
            m = u["message"]
            if str(m.get("chat", {}).get("id")) == chat and float(m.get("date", 0)) >= t0 - 2:
                answer = m.get("text") or answer
    return answer


def pair(show, timeout: float = 120.0) -> str:
    """Tie the bot to one private chat. `show(code)` puts the code on screen."""
    if not _token():
        return ("There is no Telegram bot yet. Create one with @BotFather in Telegram, put its token in "
                "config/api_keys.json as telegram_bot_token, then say this again.")
    code = f"{secrets.randbelow(1_000_000):06d}"
    try:
        _updates()                                   # whatever was sent before the code existed
        show(code)
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            for u in _updates(wait=5):
                m = u.get("message") or {}
                chat = m.get("chat") or {}
                if chat.get("type") == "private" and code in str(m.get("text") or ""):
                    from memory.config_manager import _patch_config
                    _patch_config(telegram_chat_id=str(chat["id"]))
                    send("Connected. I'll ask you here before I let anybody in.")
                    return "Telegram is connected. I'll ask you there when someone else is at the PC."
    except RuntimeError as exc:
        return str(exc)
    return "Nobody sent the code in time, so nothing was connected."
