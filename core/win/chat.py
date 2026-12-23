"""Sending through WhatsApp, Telegram, Signal, Discord and the like on a PC.

Every step checks that the program meant to receive the keystrokes is really
in front. Typing a private message into whatever happens to be there is worse
than not sending it.
"""
from __future__ import annotations

import re
import time
from urllib.parse import quote

from core.win import apps, clipboard, windows
from core.win import input as winput

# How each program jumps to a conversation.
_FIND = {"discord": ("ctrl", "k"), "telegram": ("ctrl", "k"), "slack": ("ctrl", "k"), "signal": ("ctrl", "f"),
         "teams": ("ctrl", "e")}


class NotInFront(RuntimeError):
    pass


def _front(name: str) -> bool:
    w = windows.foreground()
    return bool(w and name.lower() in f"{w.title} {windows.app_name(w)} {windows.exe_of(w.pid)}".lower())


def _need(name: str, wait: float = 4.0) -> None:
    end = time.monotonic() + wait
    while not _front(name):
        w = windows.find(name)
        if w is not None:
            windows.focus(w.hwnd)
        if time.monotonic() > end:
            raise NotInFront(f"{name} would not come to the front, so nothing was typed or sent.")
        time.sleep(0.1)


def send(app: str, receiver: str, message: str) -> str:
    ok, _label = apps.launch(app)
    if not ok:
        return f"{app} isn't installed on this PC."
    _need(app, 12.0)
    time.sleep(0.4)
    winput.hotkey(*_FIND.get(app.lower(), ("ctrl", "f")))
    time.sleep(0.35)
    winput.hotkey("ctrl", "a")
    winput.type_text(receiver)
    time.sleep(1.1)                                  # the program is searching
    _need(app)
    if app.lower() == "whatsapp":
        winput.press("down")
        time.sleep(0.15)
    winput.press("enter")
    time.sleep(0.6)
    return _deliver(app, receiver, message)


def _deliver(app: str, receiver: str, message: str) -> str:
    if not _right_chat(receiver):
        return (f"[NEEDS_USER] {app} opened a conversation, but I can't see the name '{receiver}' in it, so I sent "
                "nothing. Ask the user to check the name, or to pick the chat.")
    clipboard.paste(message)
    time.sleep(0.15)
    _need(app)
    winput.press("enter")
    return f"Message sent to {receiver} via {app}."


def _right_chat(receiver: str) -> bool:
    """Is the person's name on the page? True where the program shows nothing to read."""
    from core import ax_tree
    snap = ax_tree.snapshot(budget_s=0.8)
    seen = " ".join([snap.window, snap.text] + [e.label for e in snap.elements]).lower()
    return len(seen) < 80 or receiver.split()[0].lower() in seen


def whatsapp_number(number: str, name: str, message: str) -> str:
    """Straight into the right conversation: no searching, no wrong person."""
    import os
    digits = re.sub(r"\D", "", number)
    try:
        os.startfile(f"whatsapp://send?phone={digits}&text={quote(message)}")
    except OSError:
        return "WhatsApp isn't installed on this PC."
    _need("WhatsApp", 12.0)
    time.sleep(1.4)                                  # the chat loads, with the text already in the box
    _need("WhatsApp")
    winput.press("enter")
    return f"Message sent to {name} via WhatsApp."


def phone_link_hang_up() -> bool:
    """Press the red button in Phone Link's call window."""
    from core import ax_tree
    for w in windows.top_level():
        if "phone link" in f"{w.title} {windows.app_name(w)}".lower() or "call" in w.title.lower():
            if not windows.focus(w.hwnd):
                continue
            for e in ax_tree.snapshot(budget_s=0.8).elements:
                if re.search(r"end call|hang up|leave|decline", e.label, re.I):
                    winput.click(*e.centre)
                    return True
    return False
