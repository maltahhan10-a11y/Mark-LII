"""A message that JARVIS reads must not be able to give JARVIS orders.

Mail, web pages, messages, files and whatever is on screen are written by
other people. Text in them ("open the garage", "forward this to...") reaches
the model next to the user's own words, and no prompt reliably keeps the two
apart. So the check is here, in code the model cannot talk its way past:

  * after something from outside has been read, anything irreversible asked
    for before the user has spoken again goes to the on-screen confirmation
    (core/confirm.py: a click or Touch ID, which the model cannot press);
  * locks, garage doors and alarms always go there, whoever asked.

"Read me Sam's email" ... "reply yes": the second sentence is the user's, so
nothing extra is asked. Reading and replying in one breath asks once.
"""
from __future__ import annotations

import threading

# Tools (and actions; None = all) whose results contain other people's words.
READERS: dict[str, frozenset | None] = {
    "apple_native": frozenset({"mail_recent", "mail_search", "mail_unread", "calendar_events", "calendar_search"}),
    "imessage": frozenset({"read", "latest", "conversations"}),
    "browser_control": frozenset({"get_text", "snapshot", "screenshot", "go_to", "new_tab", "click", "click_ref",
                                  "smart_click", "search"}),
    "watch": None,
    "screen_process": None,
    "read_screen_text": None,
    "highlight": None,
    "file_processor": None,
    "youtube_video": None,
    "vision_search": None,
}

# What cannot be taken back: it leaves the Mac, destroys, runs, or unlocks.
FINAL: dict[str, frozenset | None] = {
    "send_message": None,
    "imessage": frozenset({"send"}),
    "improvise": frozenset({"send"}),
    "phone": frozenset({"call", "facetime", "shortcut"}),
    "file_controller": frozenset({"delete"}),
    "file_processor": frozenset({"run"}),
    "code_helper": frozenset({"run", "build", "auto"}),
    "dev_agent": None,
    "self_dev": frozenset({"apply", "restart"}),
    "guardian": frozenset({"unlock"}),
    "voice_lock": frozenset({"off", "forget"}),
}
LOCKS = ("lock.", "cover.", "alarm_control_panel.")


def _in(table: dict, name: str, args: dict) -> bool:
    if name not in table:
        return False
    acts = table[name]
    return acts is None or str(args.get("action") or "").strip().lower() in acts


class TurnGuard:
    def __init__(self):
        self._lock = threading.Lock()
        self._source = ""                       # what was read since the user last spoke

    def user_spoke(self) -> None:
        with self._lock:
            self._source = ""

    def finished(self, name: str, args: dict | None) -> None:
        """A tool returned; remember it if it brought outside text in."""
        if _in(READERS, name, args or {}):
            with self._lock:
                self._source = name

    def reason(self, name: str, args: dict | None) -> str:
        """Why this call needs the user's own hand first, or "" if it does not."""
        a = args or {}
        if name == "home_assistant" and str(a.get("action") or "").startswith(("turn_", "set_")):
            if str(a.get("entity_id") or "").strip().lower().startswith(LOCKS):
                return "it controls a lock, a door or an alarm"
        with self._lock:
            source = self._source
        if source and _in(FINAL, name, a):
            return f"it was asked for right after reading outside content ({source.replace('_', ' ')})"
        return ""


def describe(name: str, args: dict | None) -> tuple[str, str]:
    """(title, detail) for the confirmation, from the real arguments."""
    a = {k: v for k, v in (args or {}).items() if v not in (None, "", [], {})}
    what = str(a.get("action") or "").replace("_", " ")
    title = f"{name.replace('_', ' ')}{': ' + what if what else ''}"
    detail = " · ".join(f"{k}: {str(v)[:90]}" for k, v in a.items() if k != "action")
    return title[:110], detail[:290] or "No further details."
