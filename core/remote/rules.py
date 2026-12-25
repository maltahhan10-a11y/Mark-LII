"""What an order from the phone may do. Everything else in JARVIS still applies on top of this.

go      does it at once
ask     Approve and Cancel buttons first (they run out after ten minutes)
never   not from the phone at all; it says what to do instead

The table is a list of what is known to be harmless. A tool that is not on it asks.
The decision is made here from the real tool and its real arguments, after any model has had its say,
so nothing a page or a message contains can talk its way past it.
"""
from __future__ import annotations

import re
from pathlib import Path
from urllib.parse import urlsplit

from core.remote.settings import INBOX

GO, ASK, NEVER = "go", "ask", "never"
AT_THE_MAC = "I leave payments, passwords, sign-ins and bank pages to you at the Mac."

# tool: the actions that may simply go ahead (None: all of them)
FREE: dict[str, set | None] = {
    "web_search": None, "system_status": None, "weather_report": None, "world": None, "public_data": None, "maps": None, "timer": None,
    "journal": None, "recall_memory": None, "save_memory": None, "flights": None, "cameras": None, "media": None, "youtube_video": None,
    "create_document": None, "blueprint": None, "model_3d": None, "make_diagram": None, "disk_map": None, "doc_studio": None, "find_files": None,
    "workout": None, "flashcards": None, "nutrition": None, "make_presentation": None, "weather_fx": None, "orb_skin": None, "reactor_show": None,
    "holo_feeds": None, "holo_lab": None, "holo_widgets": None, "orb_control": None, "hub_control": None, "undo": None, "manage_monitor": None,
    "todoist_control": None, "apple_notes": None, "quick_link": None, "mac_app": {"open", "close", "quit", "list", "hide", "place", ""}, "open_app": None,
    "apple_reminders": {"add", "list", "complete", "search", "lists", ""},
    "apple_native": {"calendar_events", "calendar_create", "calendar_search", "mail_recent", "mail_unread", "mail_search", "mail_draft", "mail_mailboxes"},
    "imessage": {"latest", "read", "conversations", "list_contacts", "list_watches"}, "improvise": {"context", "propose", "cancel", "status"},
    "file_controller": {"open", "reveal", "find", "read", "list", "info", "largest", "disk_usage", "create_folder", "create_file", "copy"},
    "code_helper": {"write", "edit", "explain"}, "desktop_control": {"list", "stats", "wallpaper"},
    "phone": {"directions", "map", "text", "note", "open"}, "guardian": {"lock", "status"}, "self_dev": {"status", "history"}, "voice_lock": {"status"},
    "skill_library": {"list", "search", "show", "read"}, "pipeline": None,
    "computer_settings": {"volume_up", "volume_down", "volume_set", "mute", "brightness_up", "brightness_down", "dark_mode", "sleep_display", "lock_screen"},
}
# Running code, typing raw keys, or loosening JARVIS's own locks. None: every action.
BLOCKED: dict[str, set | None] = {
    "code_helper": {"run", "build", "auto", ""}, "dev_agent": None, "file_processor": {"run"}, "computer_control": None, "harness": None,
    "plugin_creator": None, "self_dev": {"apply", "restart", "propose", "rollback"}, "desktop_control": {"task"}, "guardian": {"unlock"},
    "voice_lock": {"on", "off", "forget", "enroll"}, "face_id": None, "gesture_learn": None, "my_gestures": None, "change_voice": None, "vision_search": None, "close_camera": None,
}
# These look at, click or type on the real screen.
SCREEN = {"screen_agent", "screen_process", "highlight", "watch", "read_screen_text", "interpreter", "lecture", "sketchlab"}
_KEYS = {"type_text", "paste", "copy", "select_all", "save", "undo", "close_window", "full_screen", "minimize", "maximize", "snap_left", "snap_right",
         "show_desktop", "switch_window", "scroll_up", "scroll_down", "new_tab", "close_tab", "next_tab", "prev_tab", "go_back", "refresh_page", "zoom_in", "zoom_out", "screenshot"}

_MONEY_HOST = re.compile(r"(?:^|[.\-])(?:[a-z]*bank[a-z]*|banque|paypal|stripe|checkout|payments?|pay|wallet|alrajhi\w*|snb|alahli\w*|riyadbank|stcpay|urpay|mada|sadad|"
                         r"wise|revolut|venmo|cash|binance|coinbase|kraken|klarna|tabby|tamara)(?:[.\-]|$)", re.I)
_SIGN_IN = re.compile(r"(?:^|[/.?&=_\-])(?:log-?in|sign-?in|signin|auth|oauth2?|sso|password|passwd|2fa|otp|checkout|payment|pay-?now|billing|cart/checkout)(?:$|[/.?&=_\-])", re.I)
_SECRET_FIELD = re.compile(r"\b(?:pass ?word|pass ?code|pin(?: code)?|cvv|cvc|card(?: number)?|iban|account number|otp|one[- ]time|security code|national id|iqama|passport)\b|كلمة (?:المرور|السر)", re.I)
_PAY_WORDS = re.compile(r"\b(?:pay(?: now)?|buy(?: now)?|purchase|place (?:the |my )?order|checkout|check out|confirm (?:the |my )?(?:payment|order|booking|purchase)|subscribe|donate|transfer (?:money|funds)|"
                        r"log ?in|sign ?in|accept (?:all )?(?:the )?terms|agree)\b", re.I)
_SUBMIT = re.compile(r"\b(?:submit|send|post|publish|apply|register|sign ?up|create account|book(?: now)?|reserve|confirm|continue|finish|next|save|delete|remove|unsubscribe)\b", re.I)
_DOORS = re.compile(r"\b(?:garage|door|gate|lock|unlock|shutter|alarm|safe)\b|باب|كراج|قفل", re.I)
_INSTALL = re.compile(r"\binstall\b", re.I)


def card_number(text: str) -> bool:
    """Digits that pass the check every bank card passes."""
    for run in re.findall(r"(?:\d[ -]?){13,19}", str(text)):
        d = [int(c) for c in run if c.isdigit()]
        s = sum(n if i % 2 == 0 else sum(divmod(n * 2, 10)) for i, n in enumerate(reversed(d)))
        if s % 10 == 0 and len(set(d)) > 1:
            return True
    return False


def money_or_sign_in(url: str) -> bool:
    if not url:
        return False
    u = urlsplit(url if "://" in url else f"https://{url}")
    return bool(_MONEY_HOST.search(u.hostname or "") or _SIGN_IN.search(f"/{u.path}?{u.query}"))


def in_inbox(path: str) -> bool:
    if not str(path or "").strip():
        return False
    try:
        p = Path(str(path)).expanduser()
        p = (p if p.is_absolute() else Path.home() / p).resolve()
        return p == INBOX.resolve() or INBOX.resolve() in p.parents
    except (OSError, ValueError, RuntimeError):
        return False


def _browser(a: dict, action: str) -> tuple[str, str]:
    words = " ".join(str(a.get(k) or "") for k in ("text", "description", "selector", "field", "label", "fields", "value"))
    if money_or_sign_in(str(a.get("url") or "")) or card_number(words) or (action not in {"search", "go_to", "new_tab"} and _SECRET_FIELD.search(words)):
        return NEVER, AT_THE_MAC
    if action in {"click", "smart_click", "click_ref"}:
        label = " ".join(str(a.get(k) or "") for k in ("text", "description"))
        if _PAY_WORDS.search(label):
            return NEVER, AT_THE_MAC
        if not label.strip():
            return ASK, "press a button I can't name on the page"
        return (ASK, f"press “{label.strip()[:60]}” on the page") if _SUBMIT.search(label) else (GO, "")
    if action == "press" and re.search(r"enter|return", str(a), re.I):
        return ASK, "submit what is typed on the page"
    if action in {"fill_form"} and (a.get("submit") or re.search(r"submit", str(a.get("fields") or ""), re.I)):
        return ASK, "fill in and send the form"
    return GO, ""


def judge(tool: str, args: dict | None, *, lid_shut: bool = False, locked: bool = False) -> tuple[str, str]:
    """(go | ask | never, why). For "ask", why is what the button is for, in plain words."""
    a = {k: v for k, v in (args or {}).items() if v not in (None, "")}
    action = str(a.get("action") or "").strip().lower()
    if tool in BLOCKED and (BLOCKED[tool] is None or action in BLOCKED[tool]):
        return NEVER, "That runs code, types raw keys or changes my own locks, so it only works at the Mac."
    if tool in SCREEN or (tool == "computer_settings" and action in _KEYS):
        if tool == "screen_process" and str(a.get("angle") or "screen") != "screen":
            return NEVER, "I don't open the camera for an order from the phone."
        if locked or lid_shut:
            return NEVER, f"The {'Mac is locked' if locked else 'lid is shut'}, so I can't see or click the screen. I can do it with files, notes, mail, the web or a script instead, or once it's open."
        return (ASK, f"work on the real screen: {str(a.get('goal') or a.get('task') or a.get('text') or '')[:120]}") if tool == "screen_agent" or action in _KEYS else (GO, "")
    if tool == "browser_control":
        return _browser(a, action)
    if tool == "quick_link" and (money_or_sign_in(str(a.get("site") or "")) or re.search(r"\b(?:bank(?:ing)?|paypal|wallet)\b|بنك|مصرف", str(a.get("site") or ""), re.I)):
        return NEVER, AT_THE_MAC
    if tool == "home_assistant":
        what = " ".join(str(v) for v in a.values())
        if action in {"turn_on", "turn_off", "open", "close", "toggle", "lock", "unlock"} and (_DOORS.search(what) or str(a.get("entity_id", "")).startswith(("lock.", "cover.", "alarm_control_panel."))):
            return ASK, f"{action.replace('_', ' ')} {a.get('entity_id', 'it')}"
        return (GO, "") if action in {"turn_on", "turn_off", "set_brightness", "set_temperature", "list_devices", "get_state", ""} else (ASK, f"{action.replace('_', ' ')} at home")
    if tool == "file_controller" and action in {"delete", "move", "rename", "write", "organize"}:
        paths = [str(a[k]) for k in ("path", "destination") if a.get(k)]
        if paths:                                       # names are inside `path`, unless they climb out of it
            paths += [str(Path(paths[0]).expanduser() / str(a[k])) for k in ("name", "new_name") if a.get(k)]
        if paths and all(in_inbox(p) for p in paths):
            return GO, ""
        return ASK, f"{action} {a.get('name') or a.get('path') or 'files'}" + (f" to {a.get('destination') or a.get('new_name')}" if a.get("destination") or a.get("new_name") else "")
    if tool in FREE:
        allowed = FREE[tool]
        if _INSTALL.search(action) or _INSTALL.search(str(a.get("kind") or "")):
            return ASK, f"install {a.get('name') or 'something'}"
        if allowed is None or action in allowed:
            if money_or_sign_in(str(a.get("url") or "")):
                return NEVER, AT_THE_MAC
            return GO, ""
    if tool in {"imessage", "send_message", "improvise"}:      # the whole text, to the person it goes to
        return ASK, f"send {a.get('to') or a.get('receiver') or 'it'} this: “{a.get('message') or a.get('message_text') or a.get('text') or ''}”"
    from core.commands.agent import describe
    return ASK, describe(tool, a)
