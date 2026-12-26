from __future__ import annotations

import platform as _platform
import subprocess as _subprocess

# ── Console encoding ─────────────────────────────────────────────────────────
# Windows consoles default to a legacy codepage — cp1254 in Turkey, cp1251 in
# Russia, cp932 in Japan. Printing an emoji there raises UnicodeEncodeError, and
# several of these prints sit inside except handlers, so the handler itself dies
# and skips the recovery code after it. Reconfiguring to UTF-8 with a
# replacement fallback costs nothing and makes the app behave in every locale.
import sys as _sys

for _stream in ("stdout", "stderr"):
    try:
        _s = getattr(_sys, _stream, None)
        if _s is not None and hasattr(_s, "reconfigure"):
            _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass          # pythonw / redirected pipes / anything exotic — never fatal

# ── Run under the project venv, whatever interpreter was typed ───────────────
# The dependencies live in ./venv, not in the system Python, so a cold
# `python3 main.py` would die on the first third-party import. Re-exec into the
# venv interpreter instead of failing — this must happen before ANY third-party
# import below. If the venv is already active, or PyQt6 is importable here,
# nothing happens.
def _reexec_into_venv() -> None:
    import importlib.util
    import os
    from pathlib import Path as _Path

    if os.environ.get("MARKLII_REEXEC") == "1":
        return                       # already re-execed once — never loop
    if importlib.util.find_spec("PyQt6") is not None:
        return                       # this interpreter already has what we need
    if not _sys.argv or not os.path.isfile(_sys.argv[0]):
        return                       # `-c` / `-m` / a REPL: argv would not survive

    here = _Path(__file__).resolve().parent
    names = ("Scripts/python.exe",) if _platform.system() == "Windows" else ("bin/python",)
    for env in ("venv", ".venv"):
        for name in names:
            py = here / env / name
            if py.exists() and str(py) != _sys.executable:
                os.environ["MARKLII_REEXEC"] = "1"
                if _platform.system() == "Windows":
                    # execv there joins the arguments unquoted ("Mark LII" has
                    # a space) and hands the console back while Jarvis runs.
                    _sys.exit(_subprocess.call([str(py), "-X", "utf8", *_sys.argv]))
                try:
                    os.execv(str(py), [str(py), *_sys.argv])
                except OSError as exc:
                    print(f"[JARVIS] Could not start the venv interpreter: {exc}")
                    return
    if _platform.system() == "Windows":
        _how = "         Double-click install.bat in this folder, then start.bat."
    else:
        _how = ("         Create one and install them:\n"
                "           python3 -m venv venv\n"
                "           ./venv/bin/pip install -r requirements.txt")
    print("[JARVIS] Dependencies are missing and no project venv was found.\n" + _how)


_reexec_into_venv()

# ── The start-up screen, before anything heavy ───────────────────────────────
# Everything below takes seconds to import. The boot sequence runs in a small
# process of its own from here on, so it is on screen at once and nothing this
# one does can make it stutter. See core/boot.py. The network check goes with
# it: it can take 1.5 s and has to be finished before the first connection.
from core import boot as _boot
from core import crew
from core import voices as _voices
if __name__ == "__main__":
    import threading as _threading
    _BACKGROUND = "--background" in _sys.argv   # started by the keeper: no start-up show, nothing on screen
    if _BACKGROUND:
        import os as _os
        _os.environ["JARVIS_NO_BOOT"] = "1"
    _boot.launch()
    from core import crash_guard as _crash_guard
    if _crash_guard.start():                # the last run ended without saying goodbye
        print(f"[JARVIS] {_crash_guard.explain(_crash_guard.last)}")
    _crash_guard.catch()                    # one broken button must not take all of JARVIS with it

    def _check_network() -> None:
        from core import net
        net.ensure()
    _threading.Thread(target=_check_network, daemon=True, name="net-check").start()


def _windows_start() -> None:
    """Text files are UTF-8 here as on a Mac, and pythonw gets a log to write to.

    Windows defaults to an old code page, which turns every accented letter in
    a saved note or contact into something else. start.bat and the shortcuts
    pass -X utf8; this covers a plain `python main.py`.
    """
    import os
    if _sys.platform != "win32" or __name__ != "__main__":
        return
    if not _sys.flags.utf8_mode and os.environ.get("MARKLII_UTF8") != "1":
        env = {**os.environ, "MARKLII_UTF8": "1", "PYTHONUTF8": "1"}
        _sys.exit(_subprocess.call([_sys.executable, "-X", "utf8", *_sys.argv], env=env))
    os.environ["PYTHONUTF8"] = "1"                   # and for the programs started from here
    os.environ["PATH"] = os.path.dirname(_sys.executable) + os.pathsep + os.environ.get("PATH", "")      # ffmpeg.exe is there
    if _sys.stdout is None:
        from core.win import log_path
        out = open(log_path(fresh=True), "w", encoding="utf-8", buffering=1)
        _sys.stdout = _sys.stderr = out


_windows_start()


# ── Nuclear: force CREATE_NO_WINDOW on EVERY subprocess call on Windows ───────
# This patches Popen itself, so no per-file flag is needed anywhere.
if _platform.system() == "Windows":
    _OrigPopen = _subprocess.Popen

    class _Popen(_OrigPopen):
        def __init__(self, *args, **kw):
            flags = kw.get("creationflags", 0)
            # CREATE_NEW_CONSOLE and DETACHED_PROCESS cannot be combined with
            # CREATE_NO_WINDOW: a caller that asked for a window (or for no
            # console at all) keeps what it asked for.
            if not flags & (_subprocess.CREATE_NEW_CONSOLE | _subprocess.DETACHED_PROCESS):
                kw["creationflags"] = flags | _subprocess.CREATE_NO_WINDOW
                kw.pop("startupinfo", None)   # drop any stale/shared STARTUPINFO
            super().__init__(*args, **kw)

    _subprocess.Popen = _Popen

# ─────────────────────────────────────────────────────────────────────────────

import asyncio
import re
import threading
import time
import json
import sys
import traceback
from datetime import datetime
from pathlib import Path

import sounddevice as sd
import numpy as np
from core.lazy_import import genai, genai_types as types     # a third of the start-up time: loaded once the orb is up
from ui import JarvisUI
from memory.memory_manager import (
    load_memory, update_memory, format_memory_for_prompt,
    search_memory, set_trim_notifier,
)

from actions.file_processor import file_processor
from actions.creator        import creator
from actions.self_dev       import self_dev
from actions.open_app          import open_app
from actions.weather_report    import weather_action
from actions.send_message      import send_message
from actions.reminder          import reminder
from actions.computer_settings import computer_settings
from actions.screen_processor  import _capture_camera, _capture_screen
from actions.youtube_video     import youtube_video
from actions.desktop           import desktop_control
from actions.browser_control   import browser_control
from actions.file_controller   import file_controller
from actions.code_helper       import code_helper
from actions.dev_agent         import dev_agent
from actions.web_search        import web_search as web_search_action
from actions.computer_control  import computer_control
from actions.game_updater      import game_updater
from actions.system_monitor    import SystemMonitor, get_system_status
from actions.proactive         import ProactiveEngine
from actions.background_monitor import (
    add_monitor, remove_monitor, list_monitors, check_all as monitor_check_all,
)
from actions.home_assistant    import home_assistant
from actions.todoist_control   import todoist_control
from actions.apple_notes       import apple_notes
from actions.apple_native      import apple_native
from actions.apple_reminders   import apple_reminders
from actions.voice_lock        import voice_lock
from actions.gesture_learn     import gesture_learn
from actions.my_gestures       import change_voice, my_gestures
from actions.improvise         import improvise
from actions.screen_agent      import screen_agent
from actions.face_id           import face_id
from actions.world_data        import world
from actions.highlight         import highlight
from actions.timers            import timer
from actions.routines          import routine
from actions.sketchlab         import sketchlab
from actions.guardian_control  import guardian_control
from core import guardian as _guardian
from config import OWNER_CHECK as _OWNER_CHECK, for_this_machine
from actions import screen_agent as _screen_agent_mod
from actions.public_data       import public_data
from actions.imessage          import imessage
from actions.web_search        import _news as _fetch_news_sync
from memory.config_manager     import (
    get_brief_enabled, get_voice, get_input_device, get_output_device,
)
from core.plugin_loader        import discover_plugins
from core                      import plugin_host
from core                      import undo as undo_stack
from core                      import confirm as confirm_gate
from core                      import audio_devices
from core                      import live_config, models
from core.background           import when_quiet
from core.text_clean           import strip_emoji
from core.turn_guard           import TurnGuard, describe as describe_call
from core.turn_timing          import TIMER as turn_timer
from core.speech_output        import SpeechOutput
from core.timefmt              import strf
from core.voice_gate           import VoiceGate

def get_base_dir():
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parent

BASE_DIR        = get_base_dir()
API_CONFIG_PATH = BASE_DIR / "config" / "api_keys.json"
PROMPT_PATH     = BASE_DIR / "core" / "prompt.txt"
CHANNELS            = 1
# The local 150M router is consulted before Gemini for typed commands. It
# stays off until a checkpoint exists, so a fresh clone behaves exactly as
# before; `local_router` in config turns it off even when one does.
def _local_router_wanted() -> bool:
    """Is the locally fine-tuned model available and wanted?

    Off unless an adapter has actually been trained, so a fresh clone -- or
    a machine where the fine-tune was never run -- behaves exactly as it did
    before any of this existed.
    """
    try:
        cfg = dict(models.config())
        if not cfg.get("local_router", True):
            return False
    except Exception:
        pass
    here = Path(__file__).resolve().parent
    return (here / "brain" / "adapters" / "adapters.safetensors").exists()


_LOCAL_ROUTER       = _local_router_wanted()


def _local_first() -> bool:
    try:
        return bool(dict(models.config()).get("local_first", True))
    except Exception:
        return True


_LOCAL_FIRST        = _LOCAL_ROUTER and _local_first()

SEND_SAMPLE_RATE    = 16000
_MIC_MIME           = f"audio/pcm;rate={SEND_SAMPLE_RATE}"
RECEIVE_SAMPLE_RATE = 24000
CHUNK_SIZE          = 512    # 32 ms blocks: half the wait before a word starts moving
# The mic queue holds only a fraction of a second. It deliberately drops the
# oldest chunk under load so the assistant stays in real time instead of slowly
# answering speech from several seconds ago while memory grows without bound.
# Tools that only read -- safe to run side by side when one turn asks for several.
PARALLEL_SAFE = frozenset({"web_search", "maps", "weather_report", "system_status", "recall_memory", "journal",
                           "public_data", "world", "apple_notes", "apple_reminders", "apple_native",
                           "todoist_control", "youtube_video", "watch", "highlight"})
# Tools that must not wait behind a long task: they only steer Jarvis itself,
# and "stop" is useless if it queues behind the thing it is meant to stop.
IMMEDIATE_TOOLS = frozenset({"hub_control", "orb_control", "close_camera", "guardian", "save_memory",
                             "shutdown_jarvis", "voice_lock", "screen_process", "screen_share"})
MIC_SILENT_S = 10.0        # this long at exactly zero is a dead stream, not a quiet room
REALTIME_QUEUE_SIZE = 60   # ~0.4 s of mic audio — stale frames are dropped anyway

# Speech going *out* is the opposite case. The model sends a whole answer in
# bursts far faster than real time, so any bound here is a bound on how long
# an answer may be before its middle is thrown away. It is unbounded, and
# interrupt() is what empties it. See core/speech_output.py.
PLAYBACK_QUEUE_SIZE = 0

# RMS below which 16-bit PCM is treated as room silence; above _LEVEL_FULL it
# reads as a full-height waveform. Tuned so ordinary speech lands mid-range and
# the bars still move for a quiet talker — language- and device-independent.
_LEVEL_FLOOR = 60.0
_LEVEL_FULL  = 2600.0


def _voice_engine() -> str:
    """"local": ears, thinking and voice on this computer (core/voice). "live": a Gemini Live session.
    `voice_engine` in config chooses; by default local wherever it can run."""
    from core import models
    from core.voice import session as _local
    want = str(models.config().get("voice_engine") or "auto").lower()
    if want == "live":
        return "live"
    ok, why = _local.available()
    if not ok:
        print(f"[JARVIS] Local voice unavailable ({why}); using Gemini Live")
    return "local" if ok else "live"


def _mic_settings() -> str:
    """Where this computer lets an app use the microphone."""
    if sys.platform == "win32":
        return "Settings > Privacy & security > Microphone"
    return "System Settings > Privacy & Security > Microphone"


def _voice_lock_wanted() -> bool:
    """`voice_lock_enabled` from config; on by default, because the gate is
    inert until a voice has been enrolled anyway."""
    try:
        cfg = dict(models.config())
        return bool(cfg.get("voice_lock_enabled", True))
    except Exception:
        return True


def _pcm_level(samples) -> float:
    """Map a block of int16 PCM samples to a 0.0–1.0 loudness level for the HUD
    waveform. Returns 0.0 on empty/invalid input so it can never raise."""
    try:
        x = np.asarray(samples, dtype=np.float32)
        if x.size == 0:
            return 0.0
        rms = float(np.sqrt(np.mean(x * x)))
    except Exception:
        return 0.0
    if rms <= _LEVEL_FLOOR:
        return 0.0
    return min(1.0, (rms - _LEVEL_FLOOR) / (_LEVEL_FULL - _LEVEL_FLOOR))


def _load_all_api_keys() -> list[str]:
    """Return [primary, fallback1, fallback2, ...] Gemini API keys."""
    with open(API_CONFIG_PATH, "r", encoding="utf-8") as f:
        cfg = json.load(f)
    keys = [cfg["gemini_api_key"]]
    keys.extend(cfg.get("gemini_api_key_fallbacks", []))
    return [k for k in keys if k]

_api_key_index = 0

def _get_api_key() -> str:
    keys = _load_all_api_keys()
    return keys[_api_key_index % len(keys)]

def _rotate_api_key(reason: str = "") -> str:
    """Switch to the next fallback key. Returns the new key."""
    global _api_key_index
    keys = _load_all_api_keys()
    _api_key_index = (_api_key_index + 1) % len(keys)
    label = f"key {_api_key_index + 1}/{len(keys)}"
    print(f"[JARVIS] Rotated to {label}" + (f" ({reason})" if reason else ""))
    return keys[_api_key_index]


def _load_system_prompt() -> str:
    try:
        return PROMPT_PATH.read_text(encoding="utf-8")
    except Exception:
        return (
            "You are JARVIS, Tony Stark's AI assistant. "
            "Be concise, direct, and always use the provided tools to complete tasks. "
            "Never simulate or guess results — always call the appropriate tool."
        )

_CTRL_RE = re.compile(r"<ctrl\d+>", re.IGNORECASE)

def _clean_transcript(text: str) -> str:    
    text = _CTRL_RE.sub("", text)
    text = re.sub(r"[\x00-\x08\x0b-\x1f]", "", text)
    return strip_emoji(text).strip()

# What the tools named after Apple's apps are on a PC.
_WINDOWS_TOOLS = {
    "apple_notes": (
        "The user's notes on this PC (Markdown files in Documents). List recent notes, read, search, create, list "
        "folders. Use for ANY notes request."),
    "apple_native": (
        "The user's calendar and email on this PC (Outlook, a subscribed calendar, or the mail account in the config). "
        "Calendar: list upcoming events, create events, search events. Mail: read recent emails, count unread, search, "
        "create drafts (NEVER sends). Use for ANY calendar or email request. For to-dos and 'remind me' use "
        "apple_reminders."),
    "apple_reminders": (
        "The user's to-do list and dated reminders on this PC; dated ones pop up when due. list open reminders "
        "(optionally within N days or in one list), add one (with an optional due date and notes), mark one done, "
        "delete one, search, list the lists. Use for ANY 'remind me to', to-do, task or shopping-list request. For a "
        "one-off timed alert from the assistant itself use reminder instead."),
    "imessage": (
        "Text messages through the user's own phone. send puts the text on their paired phone as a card, ready to go: "
        "THEY tap it to send, so say it is waiting on their phone, never that it was sent. Windows cannot read "
        "messages from an iPhone, and says so if asked. add_contact / remove_contact / list_contacts keep the names "
        "and numbers. For WhatsApp, Telegram and the like use send_message."),
}


def _tools_here(tools: list) -> list:
    """The tool list as the model should read it on this machine."""
    if sys.platform != "win32":
        return tools

    def reword(v):
        if isinstance(v, dict):
            return {k: reword(x) if k != "name" else x for k, x in v.items()}
        if isinstance(v, list):
            return [reword(x) for x in v]
        return for_this_machine(v) if isinstance(v, str) else v
    return [{**reword(t), **({"description": _WINDOWS_TOOLS[t["name"]]} if t["name"] in _WINDOWS_TOOLS else {})}
            for t in tools]


TOOL_DECLARATIONS = [
    {
        "name": "open_app",
        "description": (
            "Opens any application on the computer. "
            "Use this whenever the user asks to open, launch, or start any app, "
            "website, or program. Always call this tool — never just say you opened it."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "app_name": {
                    "type": "STRING",
                    "description": "Exact name of the application (e.g. 'WhatsApp', 'Chrome', 'Spotify')"
                }
            },
            "required": ["app_name"]
        }
    },
    {
        "name": "web_search",
        "description": (
            "Searches the web. Use for ANY question about current facts, events, prices, "
            "or topics — always prefer this over guessing. "
            "Modes: 'search' (default), 'news' (latest headlines on a topic), "
            "'research' (deep comprehensive answer), 'price' (product cost lookup), "
            "'compare' (side-by-side comparison of items)."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "query":  {"type": "STRING", "description": "Search query or topic"},
                "mode":   {"type": "STRING", "description": "search | news | research | price | compare"},
                "items":  {"type": "ARRAY",  "items": {"type": "STRING"}, "description": "Items to compare (compare mode)"},
                "aspect": {"type": "STRING", "description": "Comparison aspect: price | specs | reviews | features"},
            },
            "required": ["query"]
        }
    },
    {
        "name": "system_status",
        "description": (
            "Returns real-time system metrics: CPU usage, RAM, GPU load, CPU temperature, "
            "uptime, and process count. Use when the user asks about computer performance, "
            "temperature, memory, or resource usage."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "report": {"type": "BOOLEAN", "description": "true when they ask how the whole computer is doing: it is then read out for you. "
                                                             "Leave it out for one detail, such as the battery."},
            },
        }
    },
    {
        "name": "weather_report",
        "description": "Gives the weather report to user",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "city": {"type": "STRING", "description": "City name"}
            },
            "required": ["city"]
        }
    },
    {
        "name": "send_message",
        "description": "Sends a text message via WhatsApp, Telegram, or other messaging platform.",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "receiver":     {"type": "STRING", "description": "Recipient contact name"},
                "message_text": {"type": "STRING", "description": "The message to send"},
                "platform":     {"type": "STRING", "description": "Platform: WhatsApp, Telegram, etc."}
            },
            "required": ["receiver", "message_text", "platform"]
        }
    },
    {
        "name": "reminder",
        "description": "Sets a timed reminder using Task Scheduler.",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "date":    {"type": "STRING", "description": "Date in YYYY-MM-DD format"},
                "time":    {"type": "STRING", "description": "Time in HH:MM format (24h)"},
                "message": {"type": "STRING", "description": "Reminder message text"}
            },
            "required": ["date", "time", "message"]
        }
    },
    {
        "name": "youtube_video",
        "description": (
            "Controls YouTube. Use for: playing videos, summarizing a video's content, "
            "getting video info, or showing trending videos."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action": {"type": "STRING", "description": "play | summarize | get_info | trending (default: play)"},
                "query":  {"type": "STRING", "description": "Search query for play action"},
                "save":   {"type": "BOOLEAN", "description": "Save summary to Notepad (summarize only)"},
                "region": {"type": "STRING", "description": "Country code for trending e.g. TR, US"},
                "url":    {"type": "STRING", "description": "Video URL for get_info action"},
            },
            "required": []
        }
    },
    {
        "name": "screen_process",
        "description": (
            "Captures the screen or webcam image and lets you analyze it. "
            "MUST be called when user asks what is on screen, what you see, "
            "look at camera, analyze my screen, etc. "
            "You have NO visual ability without this tool. "
            "After the image is captured it is sent directly to you — describe what you see and answer the user's question. "
            "When using camera: the live view stays open until user says close it or calls close_camera."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "angle": {"type": "STRING", "description": "'screen' to capture display, 'camera' for webcam. Default: 'screen'"},
                "text":  {"type": "STRING", "description": "The question or instruction about the captured image"}
            },
            "required": ["text"]
        }
    },
    {
        "name": "close_camera",
        "description": (
            "Closes the live camera view shown on screen. "
            "Call when user says: close camera, stop camera, turn off camera, "
            "kamerayı kapat, kapat, creepy, etc."
        ),
        "parameters": {"type": "OBJECT", "properties": {}, "required": []}
    },
    {
        "name": "computer_settings",
        "description": (
            "Controls the computer: volume, brightness, window management, keyboard shortcuts, "
            "typing text on screen, closing apps, fullscreen, dark mode, WiFi, restart, shutdown, "
            "scrolling, tab management, zoom, screenshots, lock screen, refresh/reload page. "
            "Use for ANY single computer control command. "
            "restart, shutdown and toggle_wifi put a confirmation on the user's screen "
            "and do NOT happen until they press it — never claim they are done. "
            "Volume, brightness and dark mode can be reversed with the `undo` tool."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                # The exact vocabulary, spelled out.
                #
                # This used to say only "The action to perform", so the model
                # usually filled `description` instead — and computer_settings
                # then made a SECOND Gemini call, inside the tool, purely to
                # translate that sentence into one of these names. Every
                # "turn the volume down" cost two model round trips.
                "action": {
                    "type": "STRING",
                    "description": (
                        "The exact action. Prefer this over `description` — pick one of: "
                        "volume_up | volume_down | volume_set | mute | "
                        "brightness_up | brightness_down | sleep_display | "
                        "pause_video | close_app | close_window | full_screen | "
                        "minimize | maximize | snap_left | snap_right | "
                        "switch_window | show_desktop | task_manager | focus_search | "
                        "refresh_page | close_tab | new_tab | next_tab | prev_tab | "
                        "go_back | go_forward | zoom_in | zoom_out | zoom_reset | "
                        "find_on_page | scroll_up | scroll_down | scroll_top | "
                        "scroll_bottom | page_up | page_down | copy | paste | cut | "
                        "undo | redo | select_all | save | enter | escape | press_key | "
                        "type_text | screenshot | lock_screen | open_settings | "
                        "file_explorer | open_run | dark_mode | toggle_wifi | "
                        "restart | shutdown"
                    ),
                },
                "description": {
                    "type": "STRING",
                    "description": (
                        "Fallback only, when no action name above fits. "
                        "Resolved locally — no extra model call."
                    ),
                },
                "value":       {"type": "STRING", "description": "Optional value: volume level 0-100, text to type, key name, etc."}
            },
            "required": []
        }
    },
    {
        "name": "browser_control",
        "description": (
            "Controls any web browser. Use for: opening websites, searching the web, "
            "clicking elements, filling forms, scrolling, screenshots, navigation, any web-based task. "
            "Simple open/search requests launch the user's own browser normally (their real profile "
            "and logged-in accounts); interactive actions (click, type, fill_form...) attach an "
            "automation browser. "
            "Always pass the 'browser' parameter when the user specifies a browser (e.g. 'open in Edge', "
            "'use Firefox', 'open Chrome'). Multiple browsers can run simultaneously."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action":      {"type": "STRING", "description": "go_to | search | click | type | scroll | fill_form | smart_click | smart_type | get_text | get_url | press | new_tab | close_tab | screenshot | snapshot | click_ref | type_ref | back | forward | reload | switch | list_browsers | close | close_all"},
                "browser":     {"type": "STRING", "description": "Target browser: chrome | edge | firefox | opera | operagx | brave | vivaldi | safari. Omit to use the currently active browser."},
                "url":         {"type": "STRING", "description": "URL for go_to / new_tab action"},
                "query":       {"type": "STRING", "description": "Search query for search action"},
                "engine":      {"type": "STRING", "description": "Search engine: google | bing | duckduckgo | yandex (default: google)"},
                "selector":    {"type": "STRING", "description": "CSS selector for click/type"},
                "ref":         {"type": "STRING", "description": "Element ref from a snapshot (e.g. e12) for click_ref/type_ref"},
                "text":        {"type": "STRING", "description": "Text to click or type"},
                "description": {"type": "STRING", "description": "Element description for smart_click/smart_type"},
                "direction":   {"type": "STRING", "description": "up | down for scroll"},
                "amount":      {"type": "INTEGER", "description": "Scroll amount in pixels (default: 500)"},
                "key":         {"type": "STRING", "description": "Key name for press action (e.g. Enter, Escape, F5)"},
                "path":        {"type": "STRING", "description": "Save path for screenshot"},
                "incognito":   {"type": "BOOLEAN", "description": "Open in private/incognito mode"},
                "clear_first": {"type": "BOOLEAN", "description": "Clear field before typing (default: true)"},
            },
            "required": ["action"]
        }
    },
    {
        "name": "file_controller",
        "description": (
            "Files and folders on this Mac: open a file or folder, find things by a rough "
            "name, read, list, create, delete, move, copy, rename, write, and ORGANIZE a "
            "folder into subfolders (Images, Documents, Videos, Music, Archives, Code). "
            "'Organize my downloads' -> action=organize, path=downloads. "
            "'Open the physics report' -> action=open, name='physics report' (no path needed; "
            "it searches Desktop, Downloads, Documents, Pictures). "
            "'Show me where that is' -> action=reveal. Paths accept plain words like "
            "'my downloads folder'. Every reply says where the file is. Use create_document "
            "instead for Word/Excel/PowerPoint/images."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action":      {"type": "STRING", "description": "open | reveal | find | read | list | organize | create_file | create_folder | delete | move | copy | rename | write | largest | disk_usage | info"},
                "path":        {"type": "STRING", "description": "Folder or file: desktop, downloads, documents, pictures, home, or a real path. For organize: the folder to tidy (default downloads)."},
                "destination": {"type": "STRING", "description": "Destination path for move/copy"},
                "new_name":    {"type": "STRING", "description": "New name for rename"},
                "content":     {"type": "STRING", "description": "Content for create_file/write"},
                "name":        {"type": "STRING", "description": "File or folder name -- exact or rough ('physics report', 'that screenshot'). Used by open, reveal, find, read, info, move, rename, delete."},
                "extension":   {"type": "STRING", "description": "File extension to search (e.g. .pdf)"},
                "count":       {"type": "INTEGER", "description": "Number of results for largest"},
                "by":          {"type": "STRING", "description": "For organize: 'type' (default) or 'date'"},
            },
            "required": ["action"]
        }
    },
    {
        "name": "create_document",
        "description": (
            "Creates and edits real documents and images, and says where it saved them. "
            "Documents: Word (docx), Excel (xlsx), PowerPoint (pptx), Markdown, plain text -- "
            "give the content, or just a brief and it will write the text. Images: any "
            "description -> a PNG (posters, logos, illustrations, diagrams). Edits: replace a "
            "phrase, append text, or apply an instruction ('make the intro shorter') to an "
            "existing file found by name. Files go to ~/Documents/JARVIS or ~/Pictures/JARVIS "
            "unless a folder is given, and open automatically. Spreadsheets, quick plain documents, "
            "images and edits live here; when those plugins are on, PRESENTATIONS go to "
            "make_presentation, designed documents / PDFs to doc_studio, and diagrams to make_diagram."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action":      {"type": "STRING", "description": "document | image | edit"},
                "kind":        {"type": "STRING", "description": "For document: docx | xlsx | pptx | md | txt (default docx)"},
                "title":       {"type": "STRING", "description": "Title / file name"},
                "content":     {"type": "STRING", "description": "The full text to put in it (Markdown headings/bullets ok; CSV rows for xlsx; '# Slide' + bullets for pptx)"},
                "brief":       {"type": "STRING", "description": "What it should be about, if you are not supplying the content -- the text is drafted for you"},
                "prompt":      {"type": "STRING", "description": "For image: describe the picture"},
                "folder":      {"type": "STRING", "description": "Where to save (desktop, downloads, documents, or a path). Optional."},
                "name":        {"type": "STRING", "description": "For edit: the file to change (rough name is fine)"},
                "path":        {"type": "STRING", "description": "For edit: folder the file is in (optional)"},
                "find":        {"type": "STRING", "description": "For edit: exact text to replace"},
                "replace":     {"type": "STRING", "description": "For edit: replacement text"},
                "append":      {"type": "STRING", "description": "For edit: text to add at the end"},
                "instruction": {"type": "STRING", "description": "For edit: a change to apply in words ('add a conclusion', 'fix the grammar')"},
                "open":        {"type": "BOOLEAN", "description": "Open it when done (default true)"},
            },
            "required": ["action"]
        }
    },
    {
        "name": "self_dev",
        "description": (
            "JARVIS working on its own source code, safely. 'Make sure all your systems are "
            "working' / 'run a self check' -> action=status (no confirmation needed; reports "
            "keys, local router, camera, tests). 'Optimise your gesture engine', 'add a "
            "word-count action to your file tool', 'give yourself an update', 'fix your X' -> "
            "action=propose with the goal (and file or function if known): it drafts the "
            "change and vets it. Then action=apply puts it up for the user's confirmation on "
            "screen, runs the test suite, and reverts itself if anything fails. "
            "action=rollback undoes the last self-change; action=history lists them; "
            "action=restart relaunches to load new code (confirmed on screen). Hard limits: "
            "it can never touch the guardian, Touch ID, Face ID, confirmation gate, voice lock, keys, "
            "or its own rails, and never writes code that exits, locks the screen, deletes, "
            "or reads secrets. Tell the user exactly what the tool reports."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action":   {"type": "STRING", "description": "status | propose | apply | rollback | history | restart"},
                "goal":     {"type": "STRING", "description": "For propose: what to change, in plain words"},
                "file":     {"type": "STRING", "description": "For propose/rollback: the source file, e.g. core/gestures.py (optional)"},
                "function": {"type": "STRING", "description": "For propose: a function or class name to limit the change to (needed for big files)"},
                "tests":    {"type": "BOOLEAN", "description": "For status: also run the test suite (default true, ~15 s)"},
            },
            "required": ["action"]
        }
    },
    {
        "name": "desktop_control",
        "description": "Controls the desktop: wallpaper, organize, clean, list, stats.",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action": {"type": "STRING", "description": "wallpaper | wallpaper_url | organize | clean | list | stats | task"},
                "path":   {"type": "STRING", "description": "Image path for wallpaper"},
                "url":    {"type": "STRING", "description": "Image URL for wallpaper_url"},
                "mode":   {"type": "STRING", "description": "by_type or by_date for organize"},
                "task":   {"type": "STRING", "description": "Natural language desktop task"},
            },
            "required": ["action"]
        }
    },
    {
        "name": "code_helper",
        "description": (
            "Writes programs FOR THE USER: 'code me a calculator', 'write a script that "
            "renames photos', 'build a snake game'. action=build writes it, runs it, and "
            "fixes errors itself (up to 3 tries). Files go to ~/Documents/JARVIS/code with "
            "a name from the description unless output_path is given. Say where it saved. "
            "For changes to JARVIS's OWN code use self_dev instead."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action":      {"type": "STRING", "description": "write | edit | explain | run | build | auto (default: auto)"},
                "description": {"type": "STRING", "description": "What the code should do or what change to make"},
                "language":    {"type": "STRING", "description": "Programming language (default: python)"},
                "output_path": {"type": "STRING", "description": "Where to save the file"},
                "file_path":   {"type": "STRING", "description": "Path to existing file for edit/explain/run/build"},
                "code":        {"type": "STRING", "description": "Raw code string for explain"},
                "args":        {"type": "STRING", "description": "CLI arguments for run/build"},
                "timeout":     {"type": "INTEGER", "description": "Execution timeout in seconds (default: 30)"},
            },
            "required": ["action"]
        }
    },
    {
        "name": "dev_agent",
        "description": "Builds complete multi-file projects from scratch: plans, writes files, installs deps, opens VSCode, runs and fixes errors.",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "description":  {"type": "STRING", "description": "What the project should do"},
                "language":     {"type": "STRING", "description": "Programming language (default: python)"},
                "project_name": {"type": "STRING", "description": "Optional project folder name"},
                "timeout":      {"type": "INTEGER", "description": "Run timeout in seconds (default: 30)"},
            },
            "required": ["description"]
        }
    },
    {
        "name": "computer_control",
        "description": "Direct computer control: type, click, hotkeys, scroll, move mouse, screenshots, find elements on screen.",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action":      {"type": "STRING", "description": "type | smart_type | click | double_click | right_click | hotkey | press | scroll | move | copy | paste | screenshot | wait | clear_field | focus_window | screen_find | screen_click | random_data | user_data"},
                "text":        {"type": "STRING", "description": "Text to type or paste"},
                "x":           {"type": "INTEGER", "description": "X coordinate"},
                "y":           {"type": "INTEGER", "description": "Y coordinate"},
                "keys":        {"type": "STRING", "description": "Key combination e.g. 'ctrl+c'"},
                "key":         {"type": "STRING", "description": "Single key e.g. 'enter'"},
                "direction":   {"type": "STRING", "description": "up | down | left | right"},
                "amount":      {"type": "INTEGER", "description": "Scroll amount (default: 3)"},
                "seconds":     {"type": "NUMBER",  "description": "Seconds to wait"},
                "title":       {"type": "STRING",  "description": "Window title for focus_window"},
                "description": {"type": "STRING",  "description": "Element description for screen_find/screen_click"},
                "type":        {"type": "STRING",  "description": "Data type for random_data"},
                "field":       {"type": "STRING",  "description": "Field for user_data: name|email|city"},
                "clear_first": {"type": "BOOLEAN", "description": "Clear field before typing (default: true)"},
                "path":        {"type": "STRING",  "description": "Save path for screenshot"},
            },
            "required": ["action"]
        }
    },
    {
        "name": "game_updater",
        "description": (
            "THE ONLY tool for ANY Steam or Epic Games request. "
            "Use for: installing, downloading, updating games, listing installed games, "
            "checking download status, scheduling updates. "
            "ALWAYS call directly for any Steam/Epic/game request. "
            "NEVER use browser_control or web_search for Steam/Epic."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action":    {"type": "STRING",  "description": "update | install | list | download_status | schedule | cancel_schedule | schedule_status (default: update)"},
                "platform":  {"type": "STRING",  "description": "steam | epic | both (default: both)"},
                "game_name": {"type": "STRING",  "description": "Game name (partial match supported)"},
                "app_id":    {"type": "STRING",  "description": "Steam AppID for install (optional)"},
                "hour":      {"type": "INTEGER", "description": "Hour for scheduled update 0-23 (default: 3)"},
                "minute":    {"type": "INTEGER", "description": "Minute for scheduled update 0-59 (default: 0)"},
                "shutdown_when_done": {"type": "BOOLEAN", "description": "Shut down PC when download finishes"},
            },
            "required": []
        }
    },
    {
        "name": "manage_monitor",
        "description": (
            "Add, remove, or list background monitoring topics. "
            "JARVIS checks these topics once a day and alerts the user when there is a new development. "
            "Use 'add' when the user says 'monitor X', 'track X', 'follow X'. "
            "Use 'remove' when the user says 'stop monitoring X'. "
            "Use 'list' when the user asks what is being monitored. "
            "Do NOT add crypto, financial, or trading topics."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action": {
                    "type":        "STRING",
                    "description": "add | remove | list",
                },
                "topic": {
                    "type":        "STRING",
                    "description": "Topic to monitor or stop monitoring (e.g. 'space exploration', 'AI news')",
                },
            },
            "required": ["action"],
        },
    },
    {
        "name": "home_assistant",
        "description": (
            "Controls smart home devices via Home Assistant. "
            "List devices, get state, turn on/off lights and switches, set brightness, set thermostat temperature. "
            "Use for ANY smart home, IoT, or home automation request."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action":     {"type": "STRING", "description": "list_devices | get_state | turn_on | turn_off | set_brightness | set_temperature"},
                "entity_id":  {"type": "STRING", "description": "Home Assistant entity ID (e.g. light.living_room)"},
                "brightness": {"type": "INTEGER", "description": "Brightness 0-255 for set_brightness"},
                "temperature": {"type": "NUMBER", "description": "Temperature for set_temperature"},
            },
            "required": ["action"]
        }
    },
    {
        "name": "todoist_control",
        "description": (
            "Manages tasks via Todoist. List tasks, add new tasks with due dates and priorities, "
            "mark tasks complete, list projects, search tasks. "
            "Use for ANY task management, to-do list, or Todoist request."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action":       {"type": "STRING", "description": "get_tasks | add_task | complete_task | get_projects | search_tasks"},
                "content":      {"type": "STRING", "description": "Task content/title for add_task"},
                "due_string":   {"type": "STRING", "description": "Due date string (e.g. 'tomorrow', '2024-12-25') for add_task"},
                "priority":     {"type": "INTEGER", "description": "Priority 1-4 (4=urgent) for add_task"},
                "project_name": {"type": "STRING", "description": "Project name to filter by or add to"},
                "task_id":      {"type": "STRING", "description": "Task ID for complete_task"},
                "query":        {"type": "STRING", "description": "Search query or filter for search_tasks"},
                "description":  {"type": "STRING", "description": "Task description for add_task"},
            },
            "required": ["action"]
        }
    },
    {
        "name": "apple_notes",
        "description": (
            "Read, search, and create notes in Apple Notes (macOS only). "
            "List recent notes, open a note on screen, read note content, search across all notes, "
            "create new notes, add to the end of an existing note, list folders. Use for ANY Apple Notes request."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action": {"type": "STRING", "description": "list_notes | open_note | read_note | search_notes | create_note | append_note | list_folders"},
                "title":  {"type": "STRING", "description": "Note title, rough is fine"},
                "body":   {"type": "STRING", "description": "Text for create_note or append_note"},
                "folder": {"type": "STRING", "description": "Folder name for list_notes or create_note"},
                "query":  {"type": "STRING", "description": "Search query for search_notes"},
                "limit":  {"type": "INTEGER", "description": "Max notes to list (default: 10)"},
            },
            "required": ["action"]
        }
    },
    {
        "name": "apple_native",
        "description": (
            "Access macOS Calendar.app and Mail.app natively (no API key needed). "
            "Calendar: list upcoming events, create events, search events. "
            "Mail: read recent emails, count unread, search, create drafts (NEVER sends). "
            "Use for ANY calendar or email request. For to-dos and 'remind me' use apple_reminders."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action":        {"type": "STRING", "description": "calendar_events | calendar_create | calendar_search | mail_recent | mail_unread | mail_search | mail_draft | mail_mailboxes"},
                "days_ahead":    {"type": "INTEGER", "description": "Days ahead for calendar_events (default: 7)"},
                "title":         {"type": "STRING", "description": "Event title for calendar_create"},
                "start_date":    {"type": "STRING", "description": "Start date/time for calendar_create (YYYY-MM-DD HH:MM)"},
                "end_date":      {"type": "STRING", "description": "End date/time for calendar_create (YYYY-MM-DD HH:MM)"},
                "calendar_name": {"type": "STRING", "description": "Calendar name for calendar_create"},
                "location":      {"type": "STRING", "description": "Event location for calendar_create"},
                "notes":         {"type": "STRING", "description": "Event notes for calendar_create"},
                "query":         {"type": "STRING", "description": "Search query for calendar_search or mail_search"},
                "count":         {"type": "INTEGER", "description": "Number of emails for mail_recent (default: 10)"},
                "to":            {"type": "STRING", "description": "Recipient email for mail_draft"},
                "subject":       {"type": "STRING", "description": "Subject for mail_draft"},
                "body":          {"type": "STRING", "description": "Body text for mail_draft"},
            },
            "required": ["action"]
        }
    },
    {
        "name": "apple_reminders",
        "description": (
            "Apple Reminders.app — the user's to-do list and dated reminders, synced to their iPhone. "
            "list open reminders (optionally within N days or in one list), add one (with an optional "
            "due date and notes), mark one done, delete one, search, list the lists. "
            "Use for ANY 'remind me to…', to-do, task or shopping-list request. "
            "For a one-off timed alert from the assistant itself use reminder instead."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action":     {"type": "STRING", "description": "list | add | complete | delete | search | lists"},
                "title":      {"type": "STRING", "description": "Reminder text for add"},
                "due":        {"type": "STRING", "description": "Due date for add: YYYY-MM-DD HH:MM, or YYYY-MM-DD (defaults to 09:00)"},
                "notes":      {"type": "STRING", "description": "Notes for add"},
                "list_name":  {"type": "STRING", "description": "Reminders list to use (default: the default list)"},
                "days_ahead": {"type": "INTEGER", "description": "For list: only reminders due within this many days"},
                "query":      {"type": "STRING", "description": "Text to match for complete / delete / search"},
            },
            "required": ["action"]
        }
    },
    {
        "name": "voice_lock",
        "description": (
            "Voice lock: make the microphone respond ONLY to the user's own voice, ignoring "
            "other people, TV and background speech. enroll = learn the user's voice now "
            "(the user hears a beep, talks naturally for ~15 seconds, hears a second beep -- "
            "call this as soon as they ask, do not explain first). on/off = switch the lock. "
            "status = whose voice it is locked to. forget = erase the learned voice. "
            "Use for 'learn my voice', 'only listen to me', 'listen to everyone', "
            "'who are you locked to', 'ignore other people'."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action":  {"type": "STRING", "description": "enroll | on | off | status | forget"},
                "name":    {"type": "STRING", "description": "The user's name, for enroll"},
                "seconds": {"type": "INTEGER", "description": "Seconds of speech to learn from (default 15)"},
            },
            "required": ["action"]
        }
    },
    {
        "name": "guardian",
        "description": (
            f"Who is at the {_guardian.MACHINE}, and locking/unlocking it. Every start-up runs Face ID; if "
            f"the owner isn't seen the {_guardian.MACHINE} locks and the owner is asked on their phone. "
            "status = locked?, owner verified?, what's configured. scan = look at the camera now "
            "and say who is there. learn = enrol the OWNER's face properly (many views over ~8s, "
            "spoken cues) -- use for 'learn my face', 'remember me'. lock = lock the screen. "
            "unlock = open it again -- accepted from the phone dashboard. deny = keep it locked. "
            "connect_telegram = tie the owner's Telegram bot to this machine, so it can ask their phone. "
            "Use for 'lock my mac', 'lock my PC', 'unlock it', 'who's at my computer', 'is it locked', 'set up Face ID', "
            "'let them in', 'keep it locked'."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action": {"type": "STRING", "description": "status | scan | learn | lock | unlock | deny | connect_telegram"},
                "reason": {"type": "STRING", "description": "Why, for the log (lock)"},
                "name": {"type": "STRING", "description": "The owner's own name, if they said it (learn, the first time)"},
            },
            "required": ["action"]
        }
    },
    {
        "name": "screen_agent",
        "description": (
            "Understand the screen and act on it. Use screen_process to simply SEE the screen; "
            "use THIS when the user wants something done with what is there. "
            "analyze = detailed read of what is on screen (errors, key text, what the user is "
            "asking about). solve = work out the problem shown (maths, quiz, code error, puzzle) "
            "and return the answer; type_answer=true also types it at the cursor. "
            "read_text = transcribe the text on screen (or a region) onto the clipboard. "
            "identify = name the object/product/place shown and suggest a web search. "
            "annotate = answer a question about an IMAGE or anything on screen AND DRAW the "
            "answer on the screen with a marker: circles the right option, arrows to the "
            "mistake, writes the result beside the sum. Use for 'answer this', 'which one is "
            "right', 'show me where', 'circle it', 'what's the answer to this image/question'. "
            "clear_marks = erase the drawing. "
            "do = TAKE OVER: given a goal ('open the settings tab and turn on dark mode', 'copy "
            "the address and paste it into the maps search', 'fill this form with my details', "
            "'click the blue Continue button'), it looks, clicks, types, scrolls and repeats "
            "until done -- it will come back with [NEEDS_USER] before anything that sends, buys, "
            "deletes or signs, and you must ask the user and re-call with approved=true only on a "
            "clear yes. continue = keep going on the last goal. stop = drop what it is doing. "
            "Use for 'look at my screen and fix it', 'solve the problem on my screen', 'take over', "
            "'go into screen control' (do, text='screen control'; it answers [READY] and you ask what to do), "
            "'do it for me', 'copy the text on screen', 'what is this product', 'click on…', "
            "'type … into …'."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action":      {"type": "STRING", "description": "analyze | solve | annotate | clear_marks | read_text | identify | do | continue | stop"},
                "text":        {"type": "STRING", "description": "The question (analyze/solve/identify) or the GOAL (do)"},
                "region":      {"type": "STRING", "description": "For read_text: which part of the screen"},
                "type_answer": {"type": "BOOLEAN", "description": "For solve: also type the answer at the cursor"},
                "approved":    {"type": "BOOLEAN", "description": "For do: the user has said yes to an irreversible step"},
                "max_steps":   {"type": "INTEGER", "description": "For do: step cap (default 30)"},
            },
            "required": ["action"]
        }
    },
    {
        "name": "screen_share",
        "description": (
            "Keep watching the user's screen live while they work, so you can answer questions about it at any moment "
            "without taking a new screenshot. start = when the user says 'watch my screen', 'share my screen with you', "
            "'keep an eye on this while I work', 'follow along'. stop = 'stop watching', 'stop sharing'. Only on "
            "request. For a single look use screen_process."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {"action": {"type": "STRING", "description": "start | stop | status"}},
            "required": ["action"]
        }
    },
    {
        "name": "sketchlab",
        "description": (
            "Sketchlab: a shared whiteboard page in the hub that the user and JARVIS both write and draw on. "
            "JARVIS can SEE the page (the user's handwriting, drawings, pasted/imported images) and the screen. "
            "explain = solve / explain / check work ('explain this problem', 'solve this', 'check my working', "
            "'what's wrong with my answer'): reads the page or the screen and writes the working step by step "
            "with proper maths, drawing graphs or diagrams when useful. draw = draw something from scratch or "
            "from the page ('graph y = sin x', 'draw the vectors a=(3,4) and b=(1,2)', 'draw a blueprint of a "
            "two-bedroom flat', 'sketch a circuit'). look = say what is on the page ('what did I draw', 'can you "
            "see my page'). source: page | screen | auto (default auto: the page when the user is on it or "
            "mentions it, the screen when they mention the screen). Answer out loud briefly; the page carries "
            "the detail. write = put text/an equation on the page. new_page. import_screen = user snips the "
            "screen onto the page. open = show Sketchlab."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action":   {"type": "STRING", "description": "explain | draw | look | write | new_page | import_screen | open"},
                "source":   {"type": "STRING", "description": "For explain/draw: page | screen | auto (default)"},
                "question": {"type": "STRING", "description": "For explain/draw: what the user asked, in their words"},
                "text":     {"type": "STRING", "description": "For write: the text, may include $inline LaTeX$"},
                "math":     {"type": "STRING", "description": "For write: a display equation in LaTeX (no $)"},
                "title":    {"type": "STRING", "description": "For new_page: the page title"},
            },
            "required": ["action"]
        }
    },
    {
        "name": "timer",
        "description": (
            "Timers, alarms, a stopwatch and focus (Pomodoro) sessions -- they ring with a card by the orb "
            "and you announce them. set = countdown ('10 minute timer', 'pasta timer for 8 minutes'): "
            "hours/minutes/seconds + optional label. alarm = a clock time ('wake me at 7', 'alarm 6:45 on "
            "weekdays'): time HH:MM (24h, or with am/pm) + optional repeat. list = what's running. cancel "
            "(label, or kind=timer|alarm|focus with no label for all of that kind), pause, resume, add "
            "(more time to a timer). focus_start = a study/work session ('focus mode', 'pomodoro', 'help "
            "me study for an hour'): work/break minutes, cycles. focus_stop. stopwatch_start | "
            "stopwatch_stop | stopwatch_lap | stopwatch_read | stopwatch_reset."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action":     {"type": "STRING", "description": "set | alarm | list | cancel | pause | resume | add | focus_start | focus_stop | stopwatch_start | stopwatch_stop | stopwatch_lap | stopwatch_read | stopwatch_reset"},
                "hours":      {"type": "NUMBER"},
                "minutes":    {"type": "NUMBER"},
                "seconds":    {"type": "NUMBER"},
                "label":      {"type": "STRING", "description": "What it's for, e.g. 'pasta', 'laundry'"},
                "time":       {"type": "STRING", "description": "For alarm: HH:MM or '7:30 pm'"},
                "repeat":     {"type": "STRING", "description": "For alarm: daily | weekdays | weekends | 'mon,wed,fri'; empty = once"},
                "kind":       {"type": "STRING", "description": "For cancel: timer | alarm | focus"},
                "work":       {"type": "NUMBER", "description": "focus_start: work minutes (default 25)"},
                "break":      {"type": "NUMBER", "description": "focus_start: break minutes (default 5)"},
                "cycles":     {"type": "NUMBER", "description": "focus_start: rounds (default 4)"},
            },
            "required": ["action"]
        }
    },
    {
        "name": "routine",
        "description": (
            "The user's own routines: a name for a list of steps you then carry out with your tools "
            "('make a routine called study mode: open Notes, volume 20, start a 25 minute focus session'). "
            "create = name + steps (+ optional time/repeat to run it on a schedule). run = when the user says "
            "a routine's name or 'run X' -- the result lists the steps; then DO them with your tools, in order. "
            "list | show | delete | schedule (time, repeat) | unschedule."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action": {"type": "STRING", "description": "create | run | list | show | delete | schedule | unschedule"},
                "name":   {"type": "STRING", "description": "The routine's name, e.g. 'study mode', 'good night'"},
                "steps":  {"type": "STRING", "description": "For create: the steps, one per line or separated by ';'"},
                "time":   {"type": "STRING", "description": "For create/schedule: HH:MM to run it automatically"},
                "repeat": {"type": "STRING", "description": "For create/schedule: daily | weekdays | weekends | 'mon,fri'"},
            },
            "required": ["action"]
        }
    },
    {
        "name": "highlight",
        "description": (
            "Whatever text the user has highlighted/selected in the front app (browser, PDF, docs, "
            "mail). read = fetch the highlighted text so you can answer about it ('explain what I "
            "highlighted', 'what does this mean', 'summarise the selected text', 'translate this "
            "selection', 'is this right?'). Pass their request as question. open = show the Ask "
            "bubble by the cursor so they can type ('let me type a question about this')."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action":   {"type": "STRING", "description": "read | open"},
                "question": {"type": "STRING", "description": "For read: what the user wants done with the text"},
            },
            "required": ["action"]
        }
    },
    {
        "name": "world",
        "description": (
            "Live world data with a 3D globe in the hub. overhead = aircraft flying near the user "
            "right now ('what planes are above me', 'what's that plane', 'flight detector'), with "
            "callsign, route, altitude, speed and direction. track = one flight by callsign/flight "
            "number ('track EK202', 'where is SV1020') -- highlights it on the globe. quakes = recent "
            "earthquakes ('any earthquakes today'). iss = where the International Space Station is. "
            "show = open the globe ('show me the world map / globe'), optional focus 'home', 'iss' "
            "or 'lat,lon'. radar = open the flight radar scope ('show me the flight radar', 'radar'). "
            "Data: OpenSky, USGS, wheretheiss.at. Read results back briefly."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action":    {"type": "STRING", "description": "overhead | radar | track | quakes | iss | show"},
                "callsign":  {"type": "STRING", "description": "For track: flight number or callsign, e.g. EK202, SVA1020"},
                "radius_km": {"type": "NUMBER", "description": "For overhead: search radius (default 80)"},
                "period":    {"type": "STRING", "description": "For quakes: hour | day | week"},
                "min_mag":   {"type": "NUMBER", "description": "For quakes: minimum magnitude (default 4)"},
                "focus":     {"type": "STRING", "description": "For show: home | iss | 'lat,lon'"},
            },
            "required": ["action"]
        }
    },
    {
        "name": "face_id",
        "description": (
            "Faces through the camera. scan = who is in front of the camera: enrolled people by "
            "name and saved profile, everyone else as 'someone I don't know' ('scan nearby faces', "
            "'who's here'). whoami = 'who am I', 'what do you know about me', 'do you recognise "
            "me': recognises the person asking and reads their saved profile. lookup_me = the "
            "OWNER asks to be looked up on the web ('search the web for me', 'what's online about "
            "me'): the camera confirms it is the owner, then it runs a normal web search by their "
            "saved name and returns what's public; if it returns [ASK_USER], ask whether to save "
            "the new details and call save_lookup only on a clear yes. It never searches for "
            "anyone other than the owner and never searches from a face -- do not offer to look "
            "up strangers. enroll = 'remember this face as <name>'. identify = name who's in "
            "view. forget / list / details = manage saved faces and profiles. There is no age "
            "or gender guessing."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action":    {"type": "STRING", "description": "scan | whoami | lookup_me | save_lookup | enroll | identify | forget | list | details"},
                "name":      {"type": "STRING", "description": "For enroll/forget/details: the person's name"},
                "attribute": {"type": "STRING", "description": "For details: which saved fact (school, age, ...)"},
            },
            "required": ["action"]
        }
    },
    {
        "name": "improvise",
        "description": (
            "IMPROVISING MODE: the user wants a message or email written FOR them -- they gave "
            "the intent, not the words ('send a message to Sarah asking if we can go for dinner', "
            "'write an email to my advisor asking to switch my courses to business', 'reply to "
            "Dad and tell him I'll be late'). YOU compose the text, then this tool gates it: "
            "context (optional, for replies) = get the last message from that person and what "
            "is known about them; propose = park your draft -- the result tells you to READ IT "
            "BACK WORD FOR WORD and ask whether to send; send = deliver it, ONLY after the user "
            "has clearly said yes; cancel = drop it. Never send on the propose call, never skip "
            "the read-back, and if the user wants changes call propose again. Dictated messages "
            "where the user said the exact words go through imessage / send_message instead."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action":  {"type": "STRING", "description": "context | propose | send | cancel | status"},
                "channel": {"type": "STRING", "description": "imessage | email | whatsapp | telegram (default: email if the recipient is an address, else imessage)"},
                "to":      {"type": "STRING", "description": "Recipient name, number or address"},
                "body":    {"type": "STRING", "description": "The message you composed, for propose"},
                "subject": {"type": "STRING", "description": "Email subject, for propose (email only)"},
            },
            "required": ["action"]
        }
    },
    {
        "name": "my_gestures",
        "description": (
            "The user's own hand gestures: a sign made at the camera runs a command written in plain words. "
            "add = bind a sign to a command ('when I give a thumbs up, play my music'). Signs known: point, three fingers, four fingers, "
            "call me, rock on, thumbs up, thumbs down, swipe up, swipe down, wave, circle clockwise, circle the other way, tick, Z, triangle. "
            "Any other sign: record opens the Gestures panel, where the user shows it. list, remove, on, off manage them. "
            "mouse_on and mouse_off switch the hand mouse: the user's hand then moves the pointer, clicks, drags, scrolls and throws windows. "
            "To practise the built-in gestures use gesture_learn instead."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action":  {"type": "STRING", "description": "add | list | remove | on | off | record | mouse_on | mouse_off"},
                "gesture": {"type": "STRING", "description": "The sign, or the name the user gave it"},
                "command": {"type": "STRING", "description": "For add: what to do, in the words the user would say to you"},
            },
            "required": ["action"]
        }
    },
    {
        "name": "change_voice",
        "description": "Switch your speaking voice. There are exactly three: jarvis, edith, ultron.",
        "parameters": {
            "type": "OBJECT",
            "properties": {"voice": {"type": "STRING", "description": "jarvis | edith | ultron"}},
            "required": ["voice"]
        }
    },
    {
        "name": "gesture_learn",
        "description": (
            "Learn the user's hand gestures from the webcam, like voice_lock learns their voice. "
            "learn = walk the user through it now: for each gesture it asks for ~15 seconds of the "
            "gesture (spoken cues cover angles and distances), then ~15 seconds of each everyday "
            "movement that looks like THAT gesture (hand on chin, hair, reaching across the screen, "
            "holding a pen...) so it knows not to fire on those. Everything is narrated aloud and "
            "beeped -- call it as soon as they ask, do not explain first. Takes ~7 minutes for all "
            "five; pass gestures=['pinch'] to practise just one ('learn my pinch again'). "
            "Every session ADDS to what it already knows, so repeat takes in different light or "
            "at a different angle keep making it better -- pass replace=true ONLY if a take went "
            "badly and should be thrown away. status = which gestures are learned. "
            "forget = erase recorded gestures (all, or the ones named). retrain = rebuild the model "
            "from what is recorded. Use for 'learn my gestures', 'learn my hand movements', "
            "'teach you my pinch', 'redo the fist', 'which gestures do you know', 'forget my gestures'."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action":   {"type": "STRING", "description": "learn | status | forget | retrain"},
                "gestures": {"type": "ARRAY", "items": {"type": "STRING"},
                             "description": "Subset to learn/forget: pinch, fist, open_palm, dial_volume, dial_brightness (default: all)"},
                "replace":  {"type": "BOOLEAN", "description": "Discard this gesture's existing frames instead of adding to them (default false)"},
                "seconds":  {"type": "INTEGER", "description": "Seconds per clip (default 15)"},
                "distractors": {"type": "BOOLEAN", "description": "Also record the don't-fire movements for each gesture (default true)"},
            },
            "required": ["action"]
        }
    },
    {
        "name": "public_data",
        "description": (
            "Free public data lookups — NO API key needed. "
            "Currency conversion, cryptocurrency prices, public holidays, "
            "country info, IP geolocation, spaceflight news. "
            "Use BEFORE web_search for these factual lookups — faster and more accurate."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action":        {"type": "STRING", "description": "currency | crypto | holidays | country | ip_geo | space_news"},
                "amount":        {"type": "NUMBER", "description": "Amount for currency conversion"},
                "from_currency": {"type": "STRING", "description": "Source currency code (e.g. USD, EUR)"},
                "to_currency":   {"type": "STRING", "description": "Target currency code"},
                "coin_id":       {"type": "STRING", "description": "Cryptocurrency ID (e.g. bitcoin, ethereum)"},
                "country":       {"type": "STRING", "description": "Country name or code for holidays/country info"},
                "year":          {"type": "INTEGER", "description": "Year for holidays (default: current year)"},
                "ip":            {"type": "STRING", "description": "IP address for ip_geo (default: current IP)"},
                "limit":         {"type": "INTEGER", "description": "Number of articles for space_news (default: 5)"},
            },
            "required": ["action"]
        }
    },
    {
        "name": "imessage",
        "description": (
            "Send and read iMessages on macOS. "
            "Send a text message to any contact BY NAME (resolves via saved contacts or macOS Contacts.app), "
            "read recent messages, check the latest message from someone, list conversations, "
            "and WATCH for replies from a specific person (notifies you when they respond). "
            "Use add_contact to save a name→phone mapping so future messages resolve correctly. "
            "Use for ANY iMessage, text message, or SMS request. "
            "Prefer this over send_message for Apple/iMessage users."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action":     {"type": "STRING", "description": "send | read | latest | conversations | watch | stop_watch | list_watches | add_contact | remove_contact | list_contacts"},
                "to":         {"type": "STRING", "description": "Recipient name, phone, or email for send — names are resolved to phone numbers automatically"},
                "message":    {"type": "STRING", "description": "Message text for send"},
                "contact":    {"type": "STRING", "description": "Contact name, phone, or email for read/latest/watch/stop_watch"},
                "count":      {"type": "INTEGER", "description": "Number of messages/conversations to return (default: 10)"},
                "name":       {"type": "STRING", "description": "Display name for add_contact/remove_contact (e.g. 'Ali')"},
                "identifier": {"type": "STRING", "description": "Phone number or email for add_contact (e.g. '+1234567890')"},
            },
            "required": ["action"]
        }
    },
    {
        "name": "hub_control",
        "description": (
            "Shows or hides the full dashboard window (the 'hub'), and opens it "
            "directly onto one of its subsections. Sections 'screen' (the desktop "
            "as you see it, with your marks), 'camera' and 'tasks' switch the hub's "
            "centre view — use them when the user asks to see what you see or what "
            "you are doing. "
            "The assistant normally runs as a small floating orb with no window; "
            "call this with action='open' when the user asks to see the "
            "interface, dashboard, hub, panel or HUD, and action='close' when "
            "they want it out of the way. "
            "When the user names something specific — the logs, system stats, "
            "memory, plugins, audio devices, settings or phone pairing — open "
            "with that 'section' so the hub lands on it instead of just "
            "appearing. Use action='status' to check what is on screen. "
            "The user can say this in ANY language."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action": {
                    "type": "STRING",
                    "description": "open | close | toggle | status",
                },
                "section": {
                    "type": "STRING",
                    "description": (
                        "Subsection to land on: overview | skills | planner | telemetry | logs | "
                        "files | content | memory | plugins | audio | settings "
                        "| remote"
                    ),
                },
            },
            "required": ["action"],
        }
    },
    {
        "name": "orb_control",
        "description": (
            "Controls the small floating orb that is always on screen. "
            "action='hide' takes it off screen (say when the user asks you to "
            "hide, disappear, or get out of the way — 'Jarvis hide'), "
            "action='show' brings it back ('Jarvis show'), "
            "action='expand' opens its side panel with live status and recent "
            "activity, and action='minimize' folds that panel away. "
            "Hiding the orb is cosmetic only: you keep listening and every "
            "tool keeps working. Do NOT use this to close the dashboard "
            "window — that is hub_control. "
            "The user can say this in ANY language."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action": {
                    "type": "STRING",
                    "description": "show | hide | expand | minimize | toggle",
                },
            },
            "required": ["action"],
        }
    },
    {
        "name": "shutdown_jarvis",
        "description": (
            "Shuts down the assistant completely. "
            "Call this when the user expresses intent to end the conversation, "
            "close the assistant, say goodbye, or stop Jarvis. "
            "The user can say this in ANY language."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {},
        }
    },
    {
    "name": "file_processor",
    "description": (
        "Processes any file that the user has uploaded or dropped onto the interface. "
        "Use this when the user refers to an uploaded file and wants an action on it. "
        "Supports: images (describe/ocr/resize/compress/convert), "
        "PDFs (summarize/extract_text/to_word), "
        "Word docs & text files (summarize/fix/reformat/translate), "
        "CSV/Excel (analyze/stats/filter/sort/convert), "
        "JSON/XML (validate/format/analyze), "
        "code files (explain/review/fix/optimize/run/document/test), "
        "audio (transcribe/trim/convert/info), "
        "video (trim/extract_audio/extract_frame/compress/transcribe/info), "
        "archives (list/extract), "
        "presentations (summarize/extract_text). "
        "ALWAYS call this tool when a file has been uploaded and the user gives a command about it. "
        "If the user's command is ambiguous, pick the most logical action for that file type."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "file_path": {
                "type": "STRING",
                "description": "Full path to the uploaded file. Leave empty to use the currently uploaded file."
            },
            "action": {
                "type": "STRING",
                "description": (
                    "What to do with the file. Examples by type:\n"
                    "image: describe | ocr | resize | compress | convert | info\n"
                    "pdf: summarize | extract_text | to_word | info\n"
                    "docx/txt: summarize | fix | reformat | translate_hint | word_count | to_bullet\n"
                    "csv/excel: analyze | stats | filter | sort | convert | info\n"
                    "json: validate | format | analyze | to_csv\n"
                    "code: explain | review | fix | optimize | run | document | test\n"
                    "audio: transcribe | trim | convert | info\n"
                    "video: trim | extract_audio | extract_frame | compress | transcribe | info | convert\n"
                    "archive: list | extract\n"
                    "pptx: summarize | extract_text | analyze"
                )
            },
            "instruction": {
                "type": "STRING",
                "description": "Free-form instruction if action doesn't cover it. E.g. 'translate this to Turkish', 'find all email addresses'"
            },
            "format": {
                "type": "STRING",
                "description": "Target format for conversion. E.g. 'mp3', 'pdf', 'csv', 'png'"
            },
            "width":     {"type": "INTEGER", "description": "Target width for image resize"},
            "height":    {"type": "INTEGER", "description": "Target height for image resize"},
            "scale":     {"type": "NUMBER",  "description": "Scale factor for image resize (e.g. 0.5)"},
            "quality":   {"type": "INTEGER", "description": "Quality 1-100 for image/video compress"},
            "start":     {"type": "STRING",  "description": "Start time for trim: seconds or HH:MM:SS"},
            "end":       {"type": "STRING",  "description": "End time for trim: seconds or HH:MM:SS"},
            "timestamp": {"type": "STRING",  "description": "Timestamp for video frame extraction HH:MM:SS"},
            "column":    {"type": "STRING",  "description": "Column name for CSV filter/sort"},
            "value":     {"type": "STRING",  "description": "Filter value for CSV filter"},
            "condition": {"type": "STRING",  "description": "Filter condition: equals|contains|gt|lt"},
            "ascending": {"type": "BOOLEAN", "description": "Sort order for CSV sort (default: true)"},
            "save":      {"type": "BOOLEAN", "description": "Save result to file (default: true)"},
            "destination": {"type": "STRING", "description": "Output folder for archive extract"},
        },
        "required": []
    }
},
    {
        "name": "save_memory",
        "description": (
            "Save an important personal fact about the user to long-term memory. "
            "Call this silently whenever the user reveals something worth remembering: "
            "name, age, city, job, preferences, hobbies, relationships, projects, or future plans. "
            "Do NOT call for: weather, reminders, searches, or one-time commands. "
            "Do NOT announce that you are saving — just call it silently. "
            "Values must be in English regardless of the conversation language."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "category": {
                    "type": "STRING",
                    "description": (
                        "identity — name, age, birthday, city, job, language, nationality | "
                        "preferences — favorite food/color/music/film/game/sport, hobbies | "
                        "projects — active projects, goals, things being built | "
                        "relationships — friends, family, partner, colleagues | "
                        "wishes — future plans, things to buy, travel dreams | "
                        "notes — habits, schedule, anything else worth remembering"
                    )
                },
                "key":   {"type": "STRING", "description": "Short snake_case key (e.g. name, favorite_food, sister_name)"},
                "value": {"type": "STRING", "description": "Concise value in English (e.g. Fatih, pizza, older sister)"},
            },
            "required": ["category", "key", "value"]
        }
    },
    {
        "name": "maps",
        "description": (
            "JARVIS's own map (hub Globe tab -> MAP mode): routes with travel time and turn-by-turn directions, "
            "nearby places, saved destinations. route = 'how long to X', 'directions to X', 'get me to school' "
            "(destination: an address, a place name, or a saved place like home/work/school; mode car|bike|walk|plane; "
            "times for every mode come back too). nearby = 'coffee shops near me', 'nearest pharmacy', 'anywhere to "
            "eat around here' (query). recommend = a request needing judgement ('somewhere I can take my family for dinner', "
            "'a quiet cafe to study', 'something fun to do tonight') -> real nearby places chosen with reasons (query = "
            "their words). save_place = 'save <address> as work', 'save this place as gym' (name + address, "
            "or address 'here'). places | delete_place | where. ALWAYS use this for maps, directions and places -- use "
            "apple_maps ONLY if the user explicitly says 'Apple Maps'. (On their iPhone, the `phone` tool sends routes "
            "to the phone instead.)"
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action":      {"type": "STRING", "description": "route | nearby | recommend | save_place | places | delete_place | where | apple_maps"},
                "destination": {"type": "STRING", "description": "route / apple_maps: where to (address, place, or saved name)"},
                "origin":      {"type": "STRING", "description": "route: start, if not the user's current location"},
                "mode":        {"type": "STRING", "description": "route: car | bike | walk | plane"},
                "query":       {"type": "STRING", "description": "nearby: what to look for (coffee, sushi, gas station...)"},
                "radius_km":   {"type": "NUMBER", "description": "nearby: search radius (default 5)"},
                "name":        {"type": "STRING", "description": "save_place / delete_place: e.g. home, work, school"},
                "address":     {"type": "STRING", "description": "save_place: the address or place, or 'here'"},
            },
            "required": ["action"]
        }
    },
    {
        "name": "watch",
        "description": (
            "Watch the video playing on the user's screen WITH them (YouTube in the browser, or any video): "
            "it reads the transcript, knows where they are in the video, and sees the frames. ask = any question "
            "about it ('what's this video about', 'explain the principle', 'what did he just say', 'what is he "
            "doing now', 'how do I set this up' -> step-by-step from the video, with timestamps). start = 'watch "
            "this with me'. stop = 'stop watching'. Prefer this over screen_process whenever a video is involved."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action":   {"type": "STRING", "description": "ask | start | stop | status"},
                "question": {"type": "STRING", "description": "For ask: the user's question, in their words"},
            },
            "required": ["action"]
        }
    },
    {
        "name": "phone",
        "description": (
            "Do something ON the user's iPhone through the JARVIS phone app (one-tap cards there): "
            "directions = Apple Maps route ON THE PHONE ('send directions to my phone', 'navigate to school on my "
            "phone') with destination and mode driving|walking|transit; map = find a place ('coffee near me'); "
            "call / facetime = who (contact name or number) -- from the PHONE, not the Mac; text = who + message "
            "(opens Messages pre-filled; they press send); shortcut = run one of their iOS Shortcuts by name "
            "(set an iPhone alarm, Focus, HomeKit scenes...); open = an https link on the phone; note = put text on "
            "the phone (a list, an address, something to copy). Use when the user is on their phone or says "
            "'on my phone'. Notes, reminders and calendar don't need this -- they sync to the phone by themselves."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action":      {"type": "STRING", "description": "directions | map | call | facetime | text | shortcut | open | note"},
                "destination": {"type": "STRING", "description": "directions: where to"},
                "mode":        {"type": "STRING", "description": "directions: driving | walking | transit"},
                "query":       {"type": "STRING", "description": "map: what to search for"},
                "who":         {"type": "STRING", "description": "call / facetime / text: contact name or number"},
                "message":     {"type": "STRING", "description": "text: the message body"},
                "name":        {"type": "STRING", "description": "shortcut: the Shortcut's exact name"},
                "input":       {"type": "STRING", "description": "shortcut: optional text input"},
                "url":         {"type": "STRING", "description": "open: an https URL"},
                "text":        {"type": "STRING", "description": "note: the text"},
                "label":       {"type": "STRING", "description": "open/note: a short title"},
            },
            "required": ["action"]
        }
    },
    {
        "name": "journal",
        "description": (
            "Your journal of past conversations with the user, by day: what they asked for and what got done. "
            "Use ONLY when the user asks about the past -- 'what did we do on October 5th', 'what did we talk "
            "about yesterday', 'when did we work on the essay', 'what have we done this week'. recall = one day "
            "or a range (when: 'yesterday', '2026-10-05', 'last week', '2026-10-01 to 2026-10-04', 'last "
            "monday'); search = find the days about a topic; recent = the last few days. Instant, local. "
            "Answer from the summary in a sentence or two; never volunteer journal contents unasked."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action": {"type": "STRING", "description": "recall | search | recent"},
                "when":   {"type": "STRING", "description": "For recall: a date (YYYY-MM-DD preferred), 'yesterday', 'last week', or 'A to B'"},
                "query":  {"type": "STRING", "description": "For search: what it was about"},
            },
            "required": ["action"]
        }
    },
    {
        "name": "recall_memory",
        "description": (
            "Look up a fact you have stored about the user but which is NOT in "
            "the memory block of your system prompt. "
            "The prompt lists the keys it did not have room for under "
            "'[ALSO REMEMBERED]' — if the user asks about anything named there, "
            "call this FIRST. "
            "Also call it before saying you do not know something personal, and "
            "when the user asks what you remember about them (leave query empty "
            "for everything). "
            "This is a local file search: it is instant and costs nothing."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "query": {
                    "type": "STRING",
                    "description": (
                        "Keyword to search for — a name, a topic, a category "
                        "(e.g. 'ayse', 'coffee', 'projects'). "
                        "Leave empty to list everything stored."
                    ),
                },
            },
            "required": [],
        },
    },
    {
        "name": "undo",
        "description": (
            "Reverse the last change YOU made to this computer — a file you "
            "moved, renamed, created or wrote, or a setting you changed such as "
            "volume, brightness, dark mode or WiFi. "
            "Call this whenever the user says undo, revert, take it back, put it "
            "back, cancel that, or tells you that you did the wrong thing, in ANY "
            "language. "
            "Use action='list' when they ask what can be undone. "
            "This only covers your own actions — it is not the Ctrl+Z of whatever "
            "application is on screen (that is computer_settings with action 'undo')."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action": {
                    "type": "STRING",
                    "description": "undo (default) — reverse the last change | list — show what can be undone",
                },
            },
            "required": [],
        },
    },
]

class _ConfirmedCall:
    """A tool call the user has confirmed on screen; _execute_tool takes it as is."""
    confirmed = True

    def __init__(self, id_, name: str, args: dict):
        self.id, self.name, self.args = id_, name, args


class _ReconnectSignal(Exception):
    """Raised inside the session TaskGroup to force a clean, voluntary reconnect
    (e.g. the user picked a new voice — the voice is fixed at connect time, so
    the session must be rebuilt).

    Carries `keep_context`: True for an ordinary rebuild, where the stored
    resumption handle is replayed and the conversation continues; False when the
    new session must genuinely start clean (see the voice-change note in
    _on_voice_change)."""

    def __init__(self, keep_context: bool = True):
        super().__init__()
        self.keep_context = keep_context


def _is_reconnect_signal(exc: BaseException) -> bool:
    """True if `exc` is a _ReconnectSignal, or a(n) (Base)ExceptionGroup that
    wraps one — TaskGroup bundles child exceptions into a group."""
    if isinstance(exc, _ReconnectSignal):
        return True
    if isinstance(exc, BaseExceptionGroup):
        return any(_is_reconnect_signal(sub) for sub in exc.exceptions)
    return False


def _keep_context_of(exc: BaseException) -> bool:
    """Read `keep_context` off a reconnect signal, unwrapping the group the
    TaskGroup put it in. Defaults to True: an unexpected shape must not silently
    wipe the conversation."""
    if isinstance(exc, _ReconnectSignal):
        return getattr(exc, "keep_context", True)
    if isinstance(exc, BaseExceptionGroup):
        for sub in exc.exceptions:
            if _is_reconnect_signal(sub):
                return _keep_context_of(sub)
    return True


class JarvisLive:

    def __init__(self, ui: JarvisUI):
        self.ui             = ui
        self._asst_name     = "JARVIS"   # updated each session from config
        self.session              = None
        self.audio_in_queue       = None
        self.out_queue            = None
        self._loop                = None
        self._is_speaking         = False
        self._speaking_lock       = threading.Lock()
        self._speech_out: SpeechOutput | None = None   # the speaker, once open
        self._voice_tail          = False   # the turn is complete: play what the speaker still holds
        self._voice_gate: VoiceGate | None = None      # the mic's speaker filter
        self._phone_active        = False   # True while phone mic is streaming; pauses PC mic
        self._mic_hold            = False   # True while a tool narrates aloud (gesture enrolment)
        self._duplex              = False   # mic stays open while JARVIS speaks (headphones: barge-in)
        self._running_tools: dict[str, tuple[str, asyncio.Task]] = {}   # call id -> (tool, task)
        self._stopped_tools: set[str] = set()                           # ids the user pressed STOP on
        self._tool_jobs: set[asyncio.Task] = set()                      # batches in flight, outside the receive loop
        self._withdrawn_calls: set[str] = set()                         # ids the server no longer wants answered
        self._act_lock: asyncio.Lock | None = None                      # tools that act run one at a time, in order
        self._live_model          = live_config.current()               # the model this session is connected to
        self._screen_share        = None                                # core.screen_share.ScreenShare while sharing
        self._pending_vision       = None    # (img_bytes, mime_type, question, angle) to inject after tool response
        self._vision_cam_active    = False   # True if camera was opened for vision → auto-close after response
        self._vision_close_pending = False   # True after vision injected; next turn_complete closes camera
        self._vision_last_time     = 0.0     # monotonic time of last screen_process call (cooldown guard)
        self._vision_busy          = False   # True while a vision capture/inject cycle is in flight
        self._interrupted          = False   # True while draining audio after user interrupt
        self.ui.on_text_command   = self._on_text_command
        self.ui.on_remote_clicked = self._make_remote_key
        self.ui.on_interrupt      = self.interrupt
        self.ui.on_stop_task      = self.stop_task
        # Pinch-tap / double-click on the orb: unmuting is handled by the UI,
        # this just tells the live session someone is about to speak.
        self.ui.on_wake           = self._on_wake
        self.ui.on_voice_change   = self._on_voice_change     # voice picker → rebuild session
        self.ui.on_audio_device_change = self._on_audio_device_change
        self._reconnect_event: asyncio.Event | None = None
        self._reconnect_keep = True   # False → next rebuild drops the resumption handle

        # ── Session resumption ─────────────────────────────────────────
        # The server issues a resumption handle every few seconds and reissues
        # it as the conversation moves on. Before this, session_resumption was
        # switched ON in the config and the update was never read, so the handle
        # was thrown away and EVERY reconnect — a dropped packet, a voice change,
        # switching microphone — started an empty session. "Unlimited sessions"
        # leaked through exactly this hole.
        #
        # Deliberately in RAM only, never written to disk. Persisting it would
        # make a fresh launch continue yesterday's conversation, which sounds
        # appealing but breaks the session-summary flow: _save_session_summary
        # runs at shutdown and the morning briefing pops it the next day. A
        # conversation that never ends never produces a summary, and the
        # "yesterday we talked about…" line silently disappears.
        self._resume_handle: str | None = None
        self._turn_done_event: asyncio.Event | None = None
        self._dashboard     = None
        self._briefing_sent    = False          # morning briefing fires once per process
        self._sys_monitor      = SystemMonitor()  # persistent cooldown state
        self._proactive        = ProactiveEngine()
        # Timers, alarms, focus sessions, scheduled routines: one clock thread.
        from core import scheduler as _sch
        self._sched = _sch.get()
        self._sched.on_fire = self._on_schedule
        self._sched.start()
        self._last_user_speech = time.monotonic()  # updated on every user utterance
        self._session_log: list[str] = []          # conversation turns for end-of-session summary
        self._journal_turns: list[str] = []        # turns not yet written to the journal
        self._journal_busy = False

        self._local_warming = False
        self._guard = TurnGuard()       # what JARVIS reads may not give him orders
        self._echo = None               # EchoGuard while "talk over JARVIS" runs through speakers
        self._wake_ear = None           # local "Hey Jarvis", built the first time he sleeps
        self._mic_alive = time.monotonic()
        self._local_failed = 0      # times the local voice loop would not start; then Gemini Live takes over
        self._enhanced_live = True  # affective dialog + proactive audio; auto-disabled if the server rejects them
        _core_names = {t["name"] for t in TOOL_DECLARATIONS}
        self._plugin_registry = discover_plugins(
            plugins_dir=Path(__file__).resolve().parent / "plugins",
            core_tool_names=_core_names,
            logger=lambda msg: print(f"[Plugins] {msg}"),
        )
        _rows = self._plugin_registry.list_for_ui()
        _bad = [r["name"] for r in _rows if not r["valid"]]
        _boot.step("plugins", "fail" if _bad else "ok",
                   f"{len(_rows) - len(_bad)} loaded" + (f", {len(_bad)} bad" if _bad else ""))
        self.ui.write_log(f"SYS: {len(_rows) - len(_bad)} plugins loaded."
                          + (f" Could not load: {', '.join(_bad)}." if _bad else ""))
        self.ui.get_plugins = self._plugin_registry.list_for_ui
        if getattr(self.ui, "plugins", None) is not None:
            self.ui.plugins.attach(self._plugin_registry, reconnect=self.request_reconnect)   # pages, Holo, services
        crew.CREW.attach(self._crew_play, self._crew_may, bool(models.config().get("voice_jobs", True)))
        self.ui.request_say = self.plugin_say   # plugins: mid-task speech channel
        from core import pet_bridge
        pet_bridge.install(self)                # pet mode's typed panel runs tools through _execute_tool

    def plugin_say(self, instruction: str) -> None:
        """
        Thread-safe speech channel for plugins: lets a plugin ask JARVIS to
        say something short WHILE its run() is still executing (plugins block
        their executor thread, so they can't speak through the tool response
        until they finish). The instruction is injected into the Live session
        exactly like a proactive check-in; Gemini phrases it naturally in the
        user's language. Silently a no-op when no session is connected.
        """
        loop = getattr(self, "_loop", None)
        if not loop or not self.session:
            return

        async def _say():
            try:
                await self._send_text(instruction)
            except Exception as e:
                print(f"[PluginSay] {e}")

        try:
            asyncio.run_coroutine_threadsafe(_say(), loop)
        except Exception as e:
            print(f"[PluginSay] {e}")

    async def _send_text(self, text: str, image: bytes | None = None, mime: str = "image/jpeg") -> None:
        """One typed turn into the live session, in the form this model takes."""
        if hasattr(self.session, "user_text"):          # the local voice, not a Gemini Live session
            parts = [{"text": text}]
            if image:
                parts.insert(0, {"inline_data": {"mime_type": mime, "data": image}})
            await self.session.send_client_content(turns={"parts": parts})
            return
        await live_config.send_text(self.session, self._live_model, text, image=image, mime=mime)

    def _fetch_parts(self) -> None:
        """Windows, first start: his own ears, voice and command model come down in the background. Until
        they are here (and whenever they fail) Gemini Live does the talking."""
        import os
        import shutil

        from core import models as _m
        from core import native
        from core.win import parts
        want = str(_m.config().get("voice_engine") or "auto").lower()
        first = not native.built()
        if want == "live" or not first and parts.have("own") or os.environ.get("JARVIS_NO_DOWNLOADS"):
            return
        parts.root().mkdir(parents=True, exist_ok=True)
        if shutil.disk_usage(parts.root()).free < (12e9 if first else 1e9):
            self.ui.write_log("SYS: There isn't enough free disk space for my own voice (12 GB), so Gemini Live stays.")
            return
        self.ui.write_log("SYS: Downloading my own ears, voice and command model in the background. You can keep talking to me." if first
                          else "SYS: Downloading my better local voice in the background (98 MB).")
        if not parts.fetch(log=self.ui.write_log):
            return
        while self._is_speaking or self._running_tools:
            time.sleep(1.0)
        self.ui.write_log("SYS: My own voice is ready. From now on commands are heard and carried out on this PC." if first
                          else "SYS: My better local voice is ready.")
        self.request_reconnect(keep_context=True, reason="local voice")

    def request_reconnect(self, keep_context: bool = True, reason: str = ""):
        """Thread-safe: ask the run loop to tear down and rebuild the Live
        session. Called from the Qt thread. No-op until the async loop and
        reconnect event exist.

        `keep_context=False` drops the resumption handle so the new session
        starts empty — only for changes the server cannot apply to a resumed
        session."""
        loop = getattr(self, "_loop", None)
        ev   = self._reconnect_event
        self._reconnect_keep   = keep_context
        self._reconnect_reason = reason
        if loop and ev is not None:
            loop.call_soon_threadsafe(ev.set)

    def _on_voice_change(self):
        """Voice picker applied.

        The voice is baked into the session at connect time, so a rebuild is
        required. It is rebuilt WITHOUT the resumption handle on purpose:
        resuming restores the server's own session state, and the safe reading
        is that it restores the voice with it — which would make the picker
        appear to do nothing. Losing context here is acceptable because changing
        voice is a deliberate, rare act; losing it on a dropped packet was not."""
        self.request_reconnect(keep_context=False, reason="new voice")

    def _on_audio_device_change(self):
        """Microphone or speaker changed. Both streams are opened inside the
        session TaskGroup, so they can only be re-opened by rebuilding it —
        but the conversation is kept, which is the whole reason resumption
        landed before this feature did."""
        self.request_reconnect(keep_context=True, reason="audio device")

    async def _watch_reconnect(self):
        """Session-scoped task: when a voluntary reconnect is requested, raise a
        signal that unwinds the TaskGroup so the run loop rebuilds the session."""
        assert self._reconnect_event is not None
        await self._reconnect_event.wait()
        self._reconnect_event.clear()
        keep   = self._reconnect_keep
        reason = getattr(self, "_reconnect_reason", "") or "settings"
        self.ui.write_log(
            f"SYS: Applying {reason}, reconnecting"
            + ("..." if keep else " (starting a fresh conversation)...")
        )
        raise _ReconnectSignal(keep_context=keep)

    def _approve_phone(self, pair_id: str, device: str, addr: str) -> None:
        """A phone used the pairing code: only the owner, at the Mac, lets it in."""
        from core import confirm as _confirm
        dash = self._dashboard
        _confirm.request(
            key=f"pair-{pair_id}", title=f"Pair {device} with {self._asst_name}",
            detail=(f"A {device} on {addr} used the pairing code. Approve (or {_OWNER_CHECK}) only if it is "
                    "yours -- it will be able to talk to and control JARVIS."),
            run=lambda: dash.approve(pair_id))
        self.ui.write_log(f"SYS: {device} wants to pair, confirm on screen or with {_OWNER_CHECK}.")

    def _make_remote_key(self):
        """Called from Qt main thread when user presses Remote Control."""
        if self._dashboard is None:
            self.ui.write_log(
                "SYS: Dashboard unavailable. "
                "Run: pip install fastapi \"uvicorn[standard]\" cryptography"
            )
            return None
        from dashboard.server import allow_phone
        threading.Thread(target=allow_phone, args=(self.ui.write_log,), daemon=True, name="allow-phone").start()
        key    = self._dashboard.new_key()
        # With a Tailscale certificate the trusted address works at home and away
        # (and is the only one iOS gives the microphone to), so the QR uses it.
        url    = (self._dashboard.get_remote_url() if getattr(self._dashboard, "_ts_name", "")
                  else self._dashboard.get_url())
        manual = self._dashboard.get_manual_url()
        remote = self._dashboard.get_remote_url()
        if remote:
            self.ui.write_log(f"SYS: Away from home, use {remote}/auto-login?key={key}")
        return url, key, f"{url}/auto-login?key={key}", manual

    def _on_text_command(self, text: str):
        if not self._loop:
            return
        self._guard.user_spoke()
        if hasattr(self.session, "user_text"):
            self.session.user_text(text)
            return
        # The local model is the reserve, not the first choice. Measured on
        # this machine it routes in ~4.1s against ~0.5s for Gemini, so
        # preferring it would make every command slower -- but it has no
        # quota, and Gemini's free tier is 500 requests a day. So it runs
        # when the session is not there to ask: no connection, or the
        # quota spent. That is the failure this was built for.
        # `local_first` (config) makes the local model the default for typed
        # commands: it answers what it is sure of, offline and with no quota,
        # and hands the rest to Gemini. Off, it is the fallback for when the
        # session is not there at all.
        from core.commands import compound
        parts = compound.split(text)
        if len(parts) > 1:                      # the small model takes one request at a time: it would do the first and drop the rest
            return self._several(text, parts)
        if self._at_once(parts, alone=True):    # typed, or one of the user's gestures: nothing to think about, so nobody is asked
            return self._do_here(text)
        if (_LOCAL_FIRST or self.session is None) and self._try_local(text):
            return
        if self.session is None:                # offline, and not something the local model is sure of
            self.ui.write_log("SYS: Not connected, so I couldn't act on that. Try again in a moment.")
            return
        asyncio.run_coroutine_threadsafe(
            self._send_text(text), self._loop
        )

    def local_available(self) -> bool:
        """Is there a trained local model to fall back on?"""
        return bool(_LOCAL_ROUTER)

    def _warm_local(self) -> None:
        """Get the local model ready, once, the first time it could be of use.

        It takes ten seconds and 2.5 GB, only typed commands and offline use
        ever reach it, and loading it at every launch made the first twenty
        seconds stutter and pushed a 16 GB Mac into swap. So it loads on the
        first typed command or the first lost connection -- in the background,
        at low priority, and only once there is memory to spare.
        """
        if not _LOCAL_ROUTER or self._local_warming:
            return
        self._local_warming = True

        def load():
            try:
                from brain.local_brain import get as _get_brain
                ok = _get_brain().load()
                print("[LocalBrain] ready" if ok else f"[LocalBrain] unavailable ({_get_brain().error})")
            except Exception as exc:
                print(f"[LocalBrain] unavailable ({exc})")
        when_quiet(load, name="LocalBrain", need_gb=4.0)

    @staticmethod
    def _at_once(parts: list[str], alone: bool = False) -> bool:
        """Is every one of these a plain command that can be carried out here? Not when one of them needs a spoken yes
        (the session that would hear it is Gemini's), and, for one on its own, not when an answer has to be said."""
        from core import turn_guard
        from core.commands import direct, prepare, registry
        for p in parts:
            if (m := direct.match(p)) is None:
                return False
            skill = registry.get(m.skill)
            if turn_guard._in(turn_guard.FINAL, *prepare.ready(*skill.call(m.args), p)) or (alone and skill.reply != "sound"):
                return False
        return bool(parts)

    def _do_here(self, text: str) -> None:
        def go() -> None:
            from core.commands.router import Router
            from core.remote.orders import listed
            from core.voice.host import Host
            host = Host(self, TOOL_DECLARATIONS)
            out = Router(host.run_tool, host.declarations, host.progress).handle(text)
            self.ui.write_log("JARVIS: " + (listed(out.parts) if out.parts else str(out.say or out.detail or "Done.")))
            self.ui.set_state("LISTENING")
        threading.Thread(target=go, daemon=True, name="typed").start()

    def _several(self, text: str, parts: list[str]) -> None:
        """Several requests typed at once while the voice is Gemini's. When every one of them is a plain command it is done
        here, in order, at once; otherwise Gemini gets the list, numbered, so that none is missed."""
        if not self._at_once(parts):
            if self.session is None:
                self.ui.write_log("SYS: Not connected, so I couldn't act on that. Try again in a moment.")
                return
            say = (f"{text}\n\n[That is {len(parts)} requests. Call the tools for every one of them, in this order, then answer once for all:\n"
                   + "\n".join(f"{i}. {p}" for i, p in enumerate(parts, 1)) + "]")
            asyncio.run_coroutine_threadsafe(self._send_text(say), self._loop)
            return

        self._do_here(text)

    def _try_local(self, text: str) -> bool:
        """Run `text` locally if the small model is confident. True if handled.

        Deliberately total in its error handling: a local model that throws,
        mis-parses or has never been trained must cost nothing but a log line,
        because the network path behind it always works.
        """
        if not _LOCAL_ROUTER:
            return False
        try:
            from brain.local_brain import get as _get_brain
            if self.session is not None and not _get_brain().ready:
                self._warm_local()
                return False                     # still loading: Gemini is faster than waiting for it
            call = _get_brain().route(text)      # safe tools only; see SAFE_TOOLS
            if not call:
                return False

            class _Shim:                      # what _execute_tool expects
                id = "local"
                name = call["tool"]
                args = call["args"]

            self.ui.write_log(
                f"[local] {call['tool']} ({call['confidence']:.2f}, {call['ms']:.0f} ms)")
            asyncio.run_coroutine_threadsafe(
                self._run_local_call(_Shim(), text), self._loop)
            return True
        except Exception as exc:
            print(f"[local] declined ({exc}); using Gemini")
            return False

    async def _run_local_call(self, shim, said: str) -> None:
        """Execute a locally-routed call, and tell Gemini what happened.

        The session is still the thing that speaks, and it has to know an
        action occurred or its next answer will contradict the machine.
        """
        try:
            fr = await self._execute_tool(shim)
            self._report_done(shim.name, fr)
            result = (fr.response or {}).get("result", "")
            if self.session:
                await self._send_text(
                        f"[LOCAL_ACTION] The user said: {said!r}. I already ran "
                        f"{shim.name} locally and it returned: {result}. "
                        "Tell them the outcome in one short sentence. Do not "
                        "call the tool again.")
        except Exception as exc:
            print(f"[local] execution failed ({exc}); handing to Gemini")
            if self.session:
                await self._send_text(said)

    def set_speaking(self, value: bool):
        with self._speaking_lock:
            changed = self._is_speaking != value
            self._is_speaking = value
        if changed and self._voice_gate is not None:
            self._voice_gate.assistant_speaking(value)   # a reply to you keeps the conversation trusted
        if value:
            self.ui.set_state("SPEAKING")
        elif not self.ui.muted:
            self.ui.set_state("LISTENING")

    @staticmethod
    def _put_latest(queue: asyncio.Queue | None, item) -> None:
        """Insert one real-time item, evicting stale data if the queue is full.

        Audio is time-sensitive. Preserving an old frame is less useful than the
        most recent one, and an unbounded queue turns a temporary network or
        device slowdown into increasing RAM use and unacceptable latency.
        """
        if queue is None:
            return
        try:
            queue.put_nowait(item)
            return
        except asyncio.QueueFull:
            pass
        try:
            queue.get_nowait()
        except asyncio.QueueEmpty:
            pass
        try:
            queue.put_nowait(item)
        except asyncio.QueueFull:
            # Another callback consumed/filled the queue between these two
            # operations; dropping one frame is still preferable to blocking.
            pass

    def interrupt(self) -> None:
        """Stop JARVIS mid-speech: drain queued audio and open mic immediately."""
        self._interrupted = True
        _screen_agent_mod.stop()          # and drop any screen takeover in progress
        q = self.audio_in_queue
        if q:
            drained = 0
            while True:
                try:
                    q.get_nowait()
                    drained += 1
                except Exception:
                    break
            if drained:
                print(f"[JARVIS] Interrupted — {drained} audio chunks discarded")
        if hasattr(self.session, "voice"):      # the local loop: stop the sentence being made, and the job behind it
            self.session.voice.stop()
            self.session.router.cancel.set()
            self._interrupted = False
        if self._speech_out is not None:
            self._speech_out.clear()
        self.set_speaking(False)
        if self._turn_done_event:
            self._turn_done_event.clear()
        self.ui.write_log("SYS: Interrupted, listening...")

    async def _run_stoppable(self, fc, key: str) -> types.FunctionResponse:
        """Run one tool call as its own task, so the TASKS view's STOP can end it.

        STOP cancels the task and the model is told at once. Work
        already handed to a thread cannot be killed mid-flight; it finishes in
        the background and its result is thrown away. Tools with their own
        stop switch (the screen agent) are told to halt as well.
        """
        task = asyncio.ensure_future(self._execute_tool(fc))
        self._running_tools[key] = (fc.name, task)
        try:
            fr = await task
            self._report_done(fc.name, fr, key)
            return fr
        except asyncio.CancelledError:
            if key not in self._stopped_tools:
                task.cancel()
                raise                                   # the session itself is going down
            self._stopped_tools.discard(key)
            if fc.name == "screen_process":
                self._vision_busy = False
            if not self.ui.muted and not getattr(self, "_is_speaking", False):
                self.ui.set_state("LISTENING")
            self.ui.task_finished(fc.name, "Stopped by you", ok=False, call_id=key)
            print(f"[JARVIS] {fc.name} stopped by the user")
            return types.FunctionResponse(id=fc.id, name=fc.name, response={"result": (
                "The user pressed STOP on this task and it was cancelled before it finished. "
                "Acknowledge in a few words; do not retry unless they ask.")})
        finally:
            self._running_tools.pop(key, None)

    def _start_tools(self, calls: list) -> None:
        """Hand a turn's tool calls to their own tasks and return at once.

        The receive loop used to wait for the tools, which left Jarvis deaf and
        unable to speak or be interrupted for as long as one was working. Now
        the loop keeps reading audio while they run. Look-ups run side by side;
        tools that act keep strict order through one lock.
        """
        keyed = []
        for fc in calls:
            print(f"[JARVIS] {fc.name}")
            key = fc.id or f"{fc.name}-{time.monotonic_ns()}"
            self.ui.task_started(fc.name, dict(fc.args or {}), call_id=key)
            keyed.append((fc, key))
        if live_config.is_legacy(self._live_model):
            groups = [keyed]                       # that model waits for one reply holding every result
        else:
            groups = [[pair] for pair in keyed]    # each result goes back the moment it is ready
        for group in groups:
            job = asyncio.ensure_future(self._run_tools(group, self.session))
            self._tool_jobs.add(job)
            job.add_done_callback(self._tool_job_done)

    def _tool_job_done(self, job: asyncio.Task) -> None:
        self._tool_jobs.discard(job)
        if not job.cancelled() and job.exception() is not None:
            print(f"[JARVIS] Tool result could not be delivered: {job.exception()}")

    async def _run_tools(self, keyed: list, session) -> None:
        async def _one(fc, key):
            args = dict(fc.args or {})
            if (fc.name in PARALLEL_SAFE or fc.name in IMMEDIATE_TOOLS
                    or str(args.get("action", "")).lower() == "stop"):
                return await self._run_stoppable(fc, key)
            if self._act_lock is None:
                self._act_lock = asyncio.Lock()
            async with self._act_lock:
                return await self._run_stoppable(fc, key)

        answers = await asyncio.gather(*(_one(fc, key) for fc, key in keyed))
        keep = []
        for fr in answers:
            if fr.id and fr.id in self._withdrawn_calls:
                self._withdrawn_calls.discard(fr.id)
                continue
            if ((fr.response or {}).get("silent")
                    and live_config.can_schedule(self._live_model, models.config())):
                fr.scheduling = types.FunctionResponseScheduling.SILENT
            keep.append(fr)
        if not keep:
            return
        if session is self.session and session is not None:
            await session.send_tool_response(function_responses=keep)
            return
        # The connection was rebuilt while the tool worked. Its call id means
        # nothing to the new session, so the outcome is told in words.
        for _ in range(100):
            if self.session is not None:
                break
            await asyncio.sleep(0.1)
        if self.session is not None:
            done = "; ".join(f"{fr.name}: {str((fr.response or {}).get('result', ''))[:600]}" for fr in keep)
            await self._send_text(f"[TASK_RESULT] A task finished while you were reconnecting. {done}. "
                                  "Tell the user the outcome in one short sentence.")

    def _report_done(self, name: str, fr, key: str | None = None) -> None:
        """Every path out of a tool -- early returns included -- ends its TASKS row."""
        result = str((fr.response or {}).get("result", "")) if fr is not None else ""
        self.ui.task_finished(name, result, ok=not result.startswith(("Tool '", "Unknown tool")), call_id=key)
        if name not in ("journal", "recall_memory", "save_memory", "hub_control", "orb_control"):
            self._journal_turns.append(f"[did {name}] {result[:140]}")   # what got done, for the journal

    def stop_task(self, key: str | None = None) -> int:
        """STOP from the hub (any thread): one call id, or None for all. Returns how many."""
        loop = self._loop
        if loop is None:
            return 0
        stopped = 0
        for k, (name, task) in list(self._running_tools.items()):
            if key not in (None, k) or task.done():
                continue
            self._stopped_tools.add(k)
            loop.call_soon_threadsafe(task.cancel)
            stopped += 1
            if name == "screen_agent":
                try:
                    _screen_agent_mod.stop()
                except Exception:
                    pass
        return stopped

    def _barge_in(self) -> None:
        """The server heard the user cut in: silence the reply now. Unlike
        interrupt(), later audio is NOT discarded -- it is the new answer."""
        q = self.audio_in_queue
        while q is not None:
            try:
                q.get_nowait()
            except Exception:
                break
        if self._speech_out is not None:
            self._speech_out.clear()
        self.set_speaking(False)

    def _on_schedule(self, item, ev: dict) -> None:
        """Scheduler thread: a timer/alarm/focus phase/routine came due."""
        from core.scheduler import fmt_duration
        if item.kind == "routine":
            from actions.routines import find, run_text
            hit = find(item.label)
            if not hit:
                return
            self.ui.notify(f"Routine · {hit[1].get('title') or hit[0]}", "Running it now.", "routine", timeout=6)
            if not self.ui.quiet:
                self.speak(run_text(*hit, scheduled=True))
            return
        self.ui.schedule_fired(item, ev)
        if self._dashboard is not None and self._loop is not None:
            title = {"timer": item.label, "alarm": item.label}.get(item.kind, "Focus")
            asyncio.run_coroutine_threadsafe(self._dashboard.broadcast(
                {"type": "notify", "kind": item.kind, "title": title, "event": ev.get("type"), "ts": time.time()}),
                self._loop)
        if self.ui.quiet:
            return                                   # meeting: the card is enough
        et = ev.get("type")
        if item.kind == "timer":
            what = f"the '{item.label}' timer" if not (item.label or "x")[0].isdigit() else f"the {item.label} timer"
            line = (f"[TIMER] {what} finished while you were offline." if ev.get("late") else
                    f"[TIMER] {what} ({fmt_duration(item.duration)}) just finished.")
            self.speak(line + " Tell the user in one short sentence.")
        elif item.kind == "alarm":
            self.speak(f"[ALARM] It's {strf(datetime.now(), '%-I:%M %p')} -- the '{item.label}' alarm. "
                       "Tell the user briefly and warmly; if it's morning, a one-line good morning.")
        elif et == "focus_phase":
            ph = ev.get("phase")
            if ph == "work":
                self.speak(f"[FOCUS] Break over; round {ev.get('cycle')} of {ev.get('cycles')} starts now, "
                           f"{ev.get('minutes')} minutes. One short line, then stay quiet.")
            else:
                self.speak(f"[FOCUS] Round {ev.get('cycle')} of {ev.get('cycles')} done; {ev.get('minutes')} minute "
                           f"{'long ' if ph == 'long_break' else ''}break. One short, encouraging line.")
        elif et == "focus_complete":
            self.speak(f"[FOCUS] The focus session is complete: {ev.get('cycles')} rounds. Congratulate them in one line.")

    def speak(self, text: str):
        if not self._loop or not self.session:
            return
        asyncio.run_coroutine_threadsafe(
            self._send_text(text), self._loop
        )

    def _on_wake(self) -> None:
        """Called from the floating orb when the user wakes the assistant by
        hand — a pinch tap, a double click, or the orb's menu."""
        self.ui.write_log("SYS: Woken by hand.")
        if self._dashboard and self._loop:
            try:
                asyncio.run_coroutine_threadsafe(
                    self._dashboard.broadcast({"type": "status", "state": "listening"}),
                    self._loop,
                )
            except Exception:
                pass

    def speak_error(self, tool_name: str, error: str):
        short = str(error)[:120]
        self.ui.write_log(f"ERR: {tool_name}, {short}")
        self.speak(f"Sir, {tool_name} encountered an error. {short}")

    def _build_config(self) -> types.LiveConnectConfig:
        from datetime import datetime

        # Load customization from config
        try:
            _cfg = dict(models.config())
            self._asst_name = (_cfg.get("assistant_name") or "JARVIS").strip()
            _user_name = (_cfg.get("user_name") or "").strip()
        except Exception:
            _cfg = {}
            self._asst_name = "JARVIS"
            _user_name = ""

        memory     = load_memory()
        mem_str    = format_memory_for_prompt(memory)
        _facts     = sum(len(v) for v in memory.values() if isinstance(v, dict))
        _boot.step("memory", "ok", f"{_facts} facts")
        sys_prompt = _load_system_prompt()

        now      = datetime.now()
        time_str = now.strftime("%A, %B %d, %Y — %I:%M %p")
        time_ctx = (
            f"[CURRENT DATE & TIME]\n"
            f"Right now it is: {time_str}\n"
            f"Use this to calculate exact times for reminders.\n\n"
        )

        # Identity injection — overrides any hardcoded name in prompt.txt
        _addr = (f"ADDRESS: Always call the user '{_user_name}'."
                 if _user_name
                 else "ADDRESS: Address the user with the ordinary respectful form "
                      "for a superior in the language you are currently speaking — "
                      "\"sir\" in English, its everyday equivalent in any other "
                      "language. Never an archaic or aristocratic form, and never "
                      "the form from a different language than the one you are "
                      "speaking in this sentence.")
        identity_ctx = (
            f"[IDENTITY]\n"
            f"Your name is {self._asst_name}. "
            f"Always refer to yourself as {self._asst_name}.\n"
            f"{_addr}\n\n"
        )

        # How the voice actually sounds. The prebuilt voice supplies the
        # timbre; the accent, the cadence and the manner of the chosen voice
        # (core/voices.py) are direction, and the native-audio model does take
        # direction. Kept separate from the personality prompt because it
        # governs delivery, not content, and because it has to bend around
        # the language rule below: the accent applies to English, the
        # restraint applies in every language.
        voice = _voices.use(get_voice())
        delivery_ctx = _voices.delivery(voice)

        # The interface is an orb, not a window. Say so, so the assistant does
        # not describe a dashboard the user cannot see.
        surface_ctx = (
            "[INTERFACE]\n"
            "You run as a small floating orb that is always on screen. The full "
            "dashboard (the 'hub') stays closed until it is asked for — open it "
            "with hub_control(action='open') and close it with "
            "hub_control(action='close'). Every tool and integration works "
            "exactly the same whether the hub is open or closed, so never say "
            "you need it open to do something. The user also has bare-hand "
            "control: a clap wakes you when you are asleep or muted and opens "
            "the hub otherwise, an open palm swiped sideways hides the hub, a "
            "pinch-tap wakes you, a palm pushed at the camera stops you, a "
            "pinch-drag moves the orb, pinching with BOTH hands and pulling them "
            "apart or pushing them together makes the orb bigger or smaller, two "
            "fingers and the thumb turned like a knob change the volume, and two "
            "raised fingers slid up or down change screen brightness. Those two "
            "adjust the machine directly without going "
            "through you, so do not narrate them. The user can add gestures of "
            "their own (my_gestures). Say 'hide' to put the orb away and 'show' to bring it back, "
            "and ask for a specific part of the hub — the logs, system "
            "monitor, memory, plugins, audio devices, settings — to open it "
            "straight onto that section.\n\n"
        )

        parts = [time_ctx, identity_ctx, delivery_ctx, surface_ctx]
        if mem_str:
            parts.append(mem_str)
        parts.append(for_this_machine(sys_prompt))

        cfg = dict(
            response_modalities=["AUDIO"],
            output_audio_transcription={},
            input_audio_transcription={},
            system_instruction="\n".join(parts),
            tools=[{"function_declarations": _tools_here(
                TOOL_DECLARATIONS + self._plugin_registry.get_tool_declarations())}],
            # Hand back the handle captured from the last session_resumption
            # update. `handle=None` is exactly the old behaviour (ask for
            # handles, start fresh), so the first connect of a run is unchanged.
            session_resumption=types.SessionResumptionConfig(
                handle=self._resume_handle
            ),
            # Sliding-window compression: session never dies from a full context
            # window — JARVIS can stay in one conversation for hours
            context_window_compression=types.ContextWindowCompressionConfig(
                sliding_window=types.SlidingWindow(),
            ),
            speech_config=types.SpeechConfig(
                voice_config=types.VoiceConfig(
                    prebuilt_voice_config=types.PrebuiltVoiceConfig(
                        voice_name=voice.gemini
                    )
                )
            ),
        )
        # Turn detection is the model's, server side; these are its knobs.
        # The defaults are tuned for a call with a stranger and wait a long
        # beat after you stop before answering. A high-sensitivity start
        # catches the first syllable of a quiet request, a high-sensitivity
        # end with a short silence window turns the answer round fast, and
        # the voice lock (when enrolled) is what keeps a sensitive start from
        # being set off by the room. `stt_silence_ms` in config trades speed
        # for tolerance of mid-sentence pauses.
        def _sens(key, enum, default="high"):
            v = str(_cfg.get(key) or default).strip().upper()
            return getattr(enum, f"{enum.__name__.replace('Sensitivity', '').upper()}_SENSITIVITY_{v}",
                           getattr(enum, f"{enum.__name__.replace('Sensitivity', '').upper()}_SENSITIVITY_HIGH"))
        _silence = int(_cfg.get("stt_silence_ms") or 300)     # end of your sentence -> answer, sooner
        cfg["realtime_input_config"] = types.RealtimeInputConfig(
            automatic_activity_detection=types.AutomaticActivityDetection(
                start_of_speech_sensitivity=_sens("stt_start_sensitivity", types.StartSensitivity),
                end_of_speech_sensitivity=_sens("stt_end_sensitivity", types.EndSensitivity),
                prefix_padding_ms=int(_cfg.get("stt_prefix_ms") or 60),
                silence_duration_ms=max(150, min(_silence, 2000)),
            )
        )
        # Google Search inside the live session: a quick fact ("who won last
        # night") is looked up server-side mid-answer, with no round trip
        # through our web_search tool and a second model. (Rejected? The
        # enhanced fallback below reconnects without it.)
        if self._enhanced_live and _cfg.get("live_google_search", True):
            cfg["tools"] = list(cfg["tools"]) + [{"google_search": {}}]
        # Thinking, affective dialog and proactivity differ per model.
        cfg.update(live_config.options(self._live_model, _cfg, self._enhanced_live))
        return types.LiveConnectConfig(**cfg)

    def _ask_first(self, fc, name: str, args: dict, why: str) -> types.FunctionResponse:
        """Park a call behind the on-screen confirmation (see core/turn_guard.py)."""
        call = _ConfirmedCall(fc.id, name, args)
        loop = asyncio.get_running_loop()

        def go() -> str:
            fr = asyncio.run_coroutine_threadsafe(self._execute_tool(call), loop).result(timeout=180)
            return str((fr.response or {}).get("result", ""))[:200]
        title, detail = describe_call(name, args)
        print(f"[Guard] {title}: asking first, because {why}")
        result = confirm_gate.request(f"guard-{name}", title, detail, go)
        if not self.ui.muted:
            self.ui.set_state("LISTENING")
        return types.FunctionResponse(id=fc.id, name=name, response={"result": f"{result} (Asked because {why}.)"})

    async def _execute_tool(self, fc) -> types.FunctionResponse:
        name = fc.name
        args = dict(fc.args or {})

        print(f"[JARVIS] {name}  {args}")
        if not self._is_speaking:
            self.ui.set_state("THINKING")

        # A locked Mac takes orders from the owner's phone only. Everything
        # that could act on the machine is refused until it is unlocked.
        if _guardian.state.held and name != "guardian":
            return types.FunctionResponse(
                id=fc.id, name=name,
                response={"result": (f"The {_guardian.MACHINE} is locked by the guardian. Only the owner can "
                                     "unlock it, from their phone or with Face ID. Say so, briefly."
                                     if _guardian.state.locked else
                                     "Face ID is still checking who is here. Nothing runs until it has.")},
            )

        why = "" if getattr(fc, "confirmed", False) else self._guard.reason(name, args)
        if why:
            return self._ask_first(fc, name, args, why)

        if name == "save_memory":
            category = args.get("category", "notes")
            key      = args.get("key", "")
            value    = args.get("value", "")
            if key and value:
                update_memory({category: {key: {"value": value}}})
                print(f"[Memory] save_memory: {category}/{key} = {value}")
            if not self.ui.muted:
                self.ui.set_state("LISTENING")
            return types.FunctionResponse(
                id=fc.id, name=name,
                response={"result": "ok", "silent": True}
            )

        loop   = asyncio.get_event_loop()
        result = "Done."

        try:
            if name == "maps":
                from actions.maps import maps as _maps_tool
                r = await loop.run_in_executor(None, lambda: _maps_tool(parameters=args, player=self.ui))
                result = r or "Done."

            elif name == "watch":
                from actions.video_watch import watch as _watch_tool
                r = await loop.run_in_executor(None, lambda: _watch_tool(parameters=args, player=self.ui))
                result = r or "Done."

            elif name == "phone":
                from actions import phone_link as _pl
                act = await loop.run_in_executor(None, lambda: _pl.build(args))
                phones = 0
                if "error" not in act and self._dashboard is not None:
                    phones = await self._dashboard.phone_action(act["kind"], act["url"], act["label"], act["text"])
                result = _pl.describe(act, phones)

            elif name == "journal":
                from memory import journal as _journal
                act = str(args.get("action") or "recall").lower()
                if act == "search":
                    result = await asyncio.to_thread(_journal.search, str(args.get("query") or ""))
                elif act == "recent":
                    result = await asyncio.to_thread(_journal.recent, 7)
                else:
                    result = await asyncio.to_thread(_journal.recall, str(args.get("when") or "today"))
                if self._journal_turns and act != "search":
                    result += "\n(Today's latest conversation isn't filed yet; it is in your context.)"

            elif name == "recall_memory":
                # Local file search: no network, no second model. Kept out of
                # the executor deliberately — it is a dictionary scan over a few
                # hundred short strings, and a thread hop would cost more than
                # the work itself.
                result = search_memory(args.get("query", ""), limit=8)

            elif name == "undo":
                if str(args.get("action", "")).lower().strip() == "list":
                    items = undo_stack.history()
                    result = ("Things I can undo, most recent first:\n"
                              + "\n".join(f"{i+1}. {t}" for i, t in enumerate(items))
                              ) if items else "I have not changed anything I can undo yet."
                else:
                    result = await loop.run_in_executor(None, undo_stack.undo_last)

            elif name == "open_app":
                r = await loop.run_in_executor(None, lambda: open_app(parameters=args, response=None, player=self.ui))
                result = r or f"Opened {args.get('app_name')}."

            elif name == "weather_report":
                r = await loop.run_in_executor(None, lambda: weather_action(parameters=args, player=self.ui))
                result = r or "Weather delivered."

            elif name == "browser_control":
                r = await loop.run_in_executor(None, lambda: browser_control(parameters=args, player=self.ui))
                result = r or "Done."

            elif name == "file_controller":
                r = await loop.run_in_executor(None, lambda: file_controller(parameters=args, player=self.ui))
                result = r or "Done."

            elif name == "create_document":
                r = await loop.run_in_executor(None, lambda: creator(parameters=args, player=self.ui))
                result = r or "Done."

            elif name == "send_message":
                r = await loop.run_in_executor(None, lambda: send_message(parameters=args, response=None, player=self.ui, session_memory=None))
                result = r or f"Message sent to {args.get('receiver')}."

            elif name == "reminder":
                r = await loop.run_in_executor(None, lambda: reminder(parameters=args, response=None, player=self.ui))
                result = r or "Reminder set."

            elif name == "youtube_video":
                r = await loop.run_in_executor(None, lambda: youtube_video(parameters=args, response=None, player=self.ui))
                result = r or "Done."

            elif name == "screen_process":
                import time as _t_mod
                _now = _t_mod.monotonic()
                # Seconds. The old models re-asked while the picture was still
                # on its way, which the longer wait covers.
                _cooldown = 4.0 if live_config.is_legacy(self._live_model) else 0.8
                if self._vision_busy or (_now - self._vision_last_time) < _cooldown:
                    _wait = max(0, _cooldown - (_now - self._vision_last_time))
                    print(f"[Vision] Cooldown active ({_wait:.1f}s remaining) — ignoring duplicate call")
                    result = "Vision is still processing the previous request. I will not call this again."
                else:
                    self._vision_busy      = True
                    self._vision_last_time = _now
                    angle     = args.get("angle", "screen").lower()
                    user_text = args.get("text", "What do you see?")
                    if angle == "camera":
                        img_b, mime_t = await loop.run_in_executor(None, _capture_camera)
                        self.ui.start_camera_stream()
                        self._vision_cam_active = True
                        print(f"[Vision] Camera: {len(img_b):,} bytes")
                        _stall = "camera"
                    else:
                        img_b, mime_t = await loop.run_in_executor(None, _capture_screen)
                        print(f"[Vision] Screen: {len(img_b):,} bytes")
                        _stall = "screen"
                    if not live_config.is_legacy(self._live_model) and self.session:
                        # The picture goes in with the answer to this call, so the
                        # first thing said is already about what is on screen.
                        await live_config.send_frame(self.session, img_b)
                        self._vision_busy = False
                        if self._vision_cam_active:
                            self._vision_cam_active    = False
                            self._vision_close_pending = True
                        return types.FunctionResponse(id=fc.id, name=name, response={"result": (
                            f"[IMAGE_ATTACHED] The user's {_stall} as it is right now has just been sent to "
                            f"you as an image. Answer from it directly, without announcing that you are "
                            f"looking: {user_text}")})
                    self._pending_vision = (img_b, mime_t, user_text, angle)
                    result = (
                        f"[VISION_ACTIVE] {_stall.capitalize()} captured. "
                        f"Immediately say ONE short natural sentence in the user's own language, "
                        f"telling them you are looking at their {_stall} right now. "
                        f"Do NOT describe or guess content — the actual image arrives in the NEXT message."
                    )

            elif name == "screen_share":
                result = self._share_screen(str(args.get("action") or "start").lower())

            elif name == "close_camera":
                self.ui.stop_camera_stream()
                result = "Camera closed."

            elif name == "computer_settings":
                r = await loop.run_in_executor(None, lambda: computer_settings(parameters=args, response=None, player=self.ui))
                result = r or "Done."

            elif name == "desktop_control":
                r = await loop.run_in_executor(None, lambda: desktop_control(parameters=args, player=self.ui))
                result = r or "Done."

            elif name == "code_helper":
                r = await loop.run_in_executor(None, lambda: code_helper(parameters=args, player=self.ui, speak=self.speak))
                result = r or "Done."

            elif name == "self_dev":
                r = await loop.run_in_executor(None, lambda: self_dev(parameters=args, player=self.ui))
                result = r or "Done."

            elif name == "dev_agent":
                r = await loop.run_in_executor(None, lambda: dev_agent(parameters=args, player=self.ui, speak=self.speak))
                result = r or "Done."

            elif name == "web_search":
                r = await loop.run_in_executor(None, lambda: web_search_action(parameters=args, player=self.ui))
                result = r or "Done."
                # Mirror results to the on-screen content panel
                _mode = args.get("mode", "search")
                if r and not r.startswith("No results") and not r.startswith("Search failed"):
                    _query = args.get("query") or ", ".join(args.get("items", []))
                    _label = f"{_mode.upper()} — {_query[:38]}" if _query else _mode.upper()
                    self.ui.show_content(_label, r)
            elif name == "file_processor":
                if not args.get("file_path") and self.ui.current_file:
                    args["file_path"] = self.ui.current_file
                r = await loop.run_in_executor(
                    None,
                    lambda: file_processor(parameters=args, player=self.ui, speak=self.speak)
                )
                result = r or "Done."

            elif name == "computer_control":
                r = await loop.run_in_executor(None, lambda: computer_control(parameters=args, player=self.ui))
                result = r or "Done."

            elif name == "game_updater":
                r = await loop.run_in_executor(None, lambda: game_updater(parameters=args, player=self.ui, speak=self.speak))
                result = r or "Done."

            elif name == "system_status":
                r = await loop.run_in_executor(None, get_system_status)
                words = crew.say(*crew.board(r)) if args.get("report") in (True, "true") else ""
                result = crew.answered(words, f"The exact readings: {r}") if words else str(r)

            elif name == "manage_monitor":
                action = args.get("action", "").lower().strip()
                topic  = args.get("topic", "").strip()
                if action == "add" and topic:
                    result = await asyncio.to_thread(add_monitor, topic)
                elif action == "remove" and topic:
                    result = await asyncio.to_thread(remove_monitor, topic)
                elif action == "list":
                    topics = await asyncio.to_thread(list_monitors)
                    result = ("Monitoring: " + ", ".join(topics)) if topics else "No topics are being monitored."
                else:
                    result = "Specify action (add/remove/list) and a topic."

            elif name == "home_assistant":
                r = await loop.run_in_executor(None, lambda: home_assistant(parameters=args, player=self.ui))
                result = r or "Done."

            elif name == "todoist_control":
                r = await loop.run_in_executor(None, lambda: todoist_control(parameters=args, player=self.ui))
                result = r or "Done."

            elif name == "apple_notes":
                r = await loop.run_in_executor(None, lambda: apple_notes(parameters=args, player=self.ui))
                result = r or "Done."

            elif name == "apple_native":
                r = await loop.run_in_executor(None, lambda: apple_native(parameters=args, player=self.ui))
                result = r or "Done."

            elif name == "apple_reminders":
                r = await loop.run_in_executor(None, lambda: apple_reminders(parameters=args, player=self.ui))
                result = r or "Done."

            elif name == "voice_lock":
                r = await loop.run_in_executor(
                    None, lambda: voice_lock(parameters=args, player=self.ui, gate=self._voice_gate)
                )
                result = r or "Done."

            elif name == "guardian":
                # While locked the local microphone is dropped, so a turn that
                # reaches this tool on a locked Mac can only have come from
                # the owner's phone -- that is the whole authorisation.
                _src = "phone" if _guardian.state.locked else "local"
                r = await loop.run_in_executor(
                    None, lambda: guardian_control(parameters=args, player=self.ui, source=_src)
                )
                result = r or "Done."

            elif name == "screen_agent":
                r = await loop.run_in_executor(None, lambda: screen_agent(parameters=args, player=self.ui))
                result = r or "Done."

            elif name == "sketchlab":
                r = await loop.run_in_executor(None, lambda: sketchlab(parameters=args, player=self.ui))
                result = r or "Done."

            elif name == "timer":
                r = await loop.run_in_executor(None, lambda: timer(parameters=args, player=self.ui))
                result = r or "Done."

            elif name == "routine":
                r = await loop.run_in_executor(None, lambda: routine(parameters=args, player=self.ui))
                result = r or "Done."

            elif name == "highlight":
                r = await loop.run_in_executor(None, lambda: highlight(parameters=args, player=self.ui))
                result = r or "Done."

            elif name == "world":
                r = await loop.run_in_executor(None, lambda: world(parameters=args, player=self.ui))
                result = r or "Done."

            elif name == "face_id":
                r = await loop.run_in_executor(None, lambda: face_id(parameters=args, player=self.ui))
                result = r or "Done."

            elif name == "improvise":
                r = await loop.run_in_executor(None, lambda: improvise(parameters=args, player=self.ui))
                result = r or "Done."

            elif name == "my_gestures":
                r = await loop.run_in_executor(None, lambda: my_gestures(parameters=args, player=self.ui))
                result = r or "Done."

            elif name == "change_voice":
                r = await loop.run_in_executor(None, lambda: change_voice(parameters=args, player=self.ui))
                result = r or "Done."

            elif name == "gesture_learn":
                # The session talks the user through each clip out loud, so
                # the microphone is held shut for its duration -- otherwise
                # the model hears the narration as the user speaking.
                from core.gestures import get_engine as _get_engine
                self._mic_hold = True
                try:
                    r = await loop.run_in_executor(
                        None, lambda: gesture_learn(parameters=args, player=self.ui,
                                                    engine=_get_engine())
                    )
                finally:
                    self._mic_hold = False
                result = r or "Done."

            elif name == "public_data":
                r = await loop.run_in_executor(None, lambda: public_data(parameters=args, player=self.ui))
                result = r or "Done."

            elif name == "imessage":
                r = await loop.run_in_executor(None, lambda: imessage(parameters=args, player=self.ui))
                result = r or "Done."

            elif name == "hub_control":
                act = (args.get("action") or "toggle").strip().lower()
                sect = (args.get("section") or "").strip().lower()
                if sect and sect not in self.ui.hub_sections:
                    result = (
                        f"There is no hub section called '{sect}'. "
                        f"Available: {', '.join(self.ui.hub_sections)}."
                    )
                elif act in ("open", "show"):
                    self.ui.show_hub(sect)
                    result = f"Hub is on screen, showing {sect or 'the overview'}."
                elif act in ("close", "hide", "dismiss"):
                    self.ui.hide_hub()
                    result = "Hub hidden — still listening."
                elif act == "status":
                    result = (
                        f"Hub is {'open' if self.ui.hub_visible else 'closed'}"
                        f" (section: {self.ui.hub_section})."
                    )
                else:
                    self.ui.toggle_hub(sect)
                    result = f"Hub is now {'open' if self.ui.hub_visible else 'closed'}."

            elif name == "orb_control":
                act = (args.get("action") or "toggle").strip().lower()
                if act not in ("show", "hide", "expand", "minimize", "minimise",
                               "collapse", "toggle"):
                    result = "Use show, hide, expand or minimize."
                else:
                    self.ui.orb_action(act)
                    result = {
                        "show":   "Orb is back on screen.",
                        "hide":   "Orb hidden — still listening.",
                        "expand": "Orb panel expanded.",
                    }.get(act, "Done.")

            elif name == "shutdown_jarvis":
                self.ui.write_log("SYS: Shutdown requested.")
                async def _do_shutdown():
                    await self._save_session_summary()
                    if self.session:
                        try:
                            await self._send_text("Say a brief natural goodbye to the user.")
                        except Exception:
                            pass
                    await asyncio.sleep(1.5)
                    await asyncio.to_thread(plugin_host.shutdown_all)   # e.g. the power-down cinematic
                    from core import native as _native
                    _native.stop_all()
                    import os as _os
                    from core import crash_guard
                    crash_guard.clean_exit()
                    _os._exit(0)
                asyncio.create_task(_do_shutdown())

            else:
                if self._plugin_registry.has(name):
                    r = await loop.run_in_executor(
                        None,
                        lambda: self._plugin_registry.run(name, args, player=self.ui, session_memory=None)
                    )
                    result = r or "Done."
                else:
                    result = f"Unknown tool: {name}"

        except Exception as e:
            result = f"Tool '{name}' failed: {e}"
            traceback.print_exc()
            if not getattr(self.ui, "pet", False):     # pet mode: the panel shows the error; never speak
                self.speak_error(name, e)

        if not self.ui.muted and not self._is_speaking:
            self.ui.set_state("LISTENING")

        self._guard.finished(name, args)
        print(f"[JARVIS] {name} → {str(result)[:80]}")
        return types.FunctionResponse(
            id=fc.id, name=name,
            response={"result": result}
        )

    def _share_screen(self, action: str) -> str:
        """Start or stop letting the live model watch the screen."""
        from core.screen_share import ScreenShare
        on = self._screen_share is not None and self._screen_share.running
        if action == "stop":
            if on:
                self._screen_share.stop()
            self._screen_share = None
            return "I've stopped watching the screen." if on else "I wasn't watching the screen."
        if action == "status":
            return "Watching the screen." if on else "Not watching the screen."
        if on:
            return "Already watching the screen."
        loop = self._loop

        def send(jpeg: bytes) -> None:
            if self.session is not None:
                asyncio.run_coroutine_threadsafe(live_config.send_frame(self.session, jpeg), loop).result(5)

        def ended(why: str) -> None:
            self.ui.write_log("SYS: Screen sharing ended" + (" after 20 minutes." if why == "time" else "."))

        self._screen_share = ScreenShare(send, lambda: self.session is not None and not _guardian.state.held, ended).start()
        self.ui.write_log("SYS: Jarvis can see the screen now. Say 'stop watching' to end it.")
        return ("You now receive a picture of the user's screen whenever it changes. Do not narrate it. Use it to answer "
                "what they ask, and speak up unasked only about something they clearly missed.")

    async def _send_realtime(self):
        while True:
            msg = await self.out_queue.get()
            await self.session.send_realtime_input(audio=msg)

    async def _listen_audio(self):
        print("[JARVIS] Mic started")
        loop = asyncio.get_event_loop()

        def _send(data: bytes) -> None:
            loop.call_soon_threadsafe(
                self._put_latest,
                self.out_queue,
                types.Blob(data=data, mime_type=_MIC_MIME)
            )

        # The voice lock sits between the microphone and the model. With no
        # voice enrolled it passes everything through; with one, only that
        # speaker's audio goes on and everyone else becomes silence. It is
        # built once per process and survives reconnects; only the send
        # target is rebound here because the event loop may be new.
        if self._voice_gate is None:
            try:
                self._voice_gate = VoiceGate(
                    on_output=_send,
                    speaking_fn=lambda: self._is_speaking,
                    enabled=_voice_lock_wanted(),
                    log=lambda m: (print(f"[VoiceLock] {m}"), self.ui.write_log(f"SYS: voice lock, {m}")),
                )
                print(f"[VoiceLock] {self._voice_gate.status()}")
            except Exception as _exc:
                print(f"[VoiceLock] unavailable ({_exc}); microphone unfiltered")
                self._voice_gate = None
        else:
            self._voice_gate._out = _send
        # The local ears check whose voice it was on the whole sentence, so nothing is held back here.
        local = hasattr(self.session, "ears")
        gate = None if local else self._voice_gate
        _mcfg = {}
        try:
            _mcfg = dict(models.config())
        except Exception:
            pass
        from core.mic_conditioner import MicConditioner
        cond = MicConditioner(enabled=bool(_mcfg.get("mic_autogain", True)))

        # Barge-in: with the sound in your ears the mic cannot hear JARVIS, so
        # it stays open while he talks and you can cut in ("stop", "no, the
        # other one") -- the server notices and stops him. Through speakers
        # the mic would hear him, so it stays closed while he speaks.
        _saved_out = get_output_device()
        _out_name = (_saved_out if _saved_out and audio_devices.resolve(_saved_out, "output") is not None
                     else audio_devices.default_name("output"))      # what is really playing
        _bi = str(_mcfg.get("barge_in", "auto")).lower()
        self._duplex = _bi in ("on", "true", "1") or (_bi == "auto" and (local or audio_devices.is_headphones(_out_name)))
        # Through speakers the microphone does hear him. With "Always" chosen,
        # his own voice is cancelled out of it, so talking over him works there
        # too instead of him interrupting himself.
        self._echo = None
        if self._duplex and not audio_devices.is_headphones(_out_name):
            try:
                from core import echo
                if echo.available():
                    self._echo = echo.EchoGuard()
            except Exception as _exc:
                print(f"[Echo] unavailable ({_exc})")
        if local and self._echo is None and not audio_devices.is_headphones(_out_name):
            self._duplex = False                  # nothing to cancel his own voice with: listen between sentences
        print(f"[JARVIS] Barge-in {'on' if self._duplex else 'off'}"
              f"{' with echo cancelling' if self._echo else ''} (output: {_out_name or 'default'})")

        def _wake() -> None:
            if getattr(self.ui, "sleeping", False):
                self.ui.wake()
        if _mcfg.get("wake_word") and self._wake_ear is None:
            from core.wake_word import WakeEar
            self._wake_ear = WakeEar(_wake, log=lambda m: (print(f"[Wake] {m}"), self.ui.write_log(f"SYS: {m}.")))
        elif not _mcfg.get("wake_word"):
            self._wake_ear = None

        def callback(indata, frames, time_info, status):
            # Read the flag without a lock — this callback fires on the audio
            # thread at 16 kHz; acquiring a threading.Lock here can cause
            # priority inversion with the asyncio thread and add latency.
            # _is_speaking is written under the lock elsewhere but reading a
            # bool in CPython is atomic enough for this guard.
            mono = indata[:, 0]
            if mono.any():               # a live microphone is never exactly zero
                self._mic_alive = time.monotonic()
            if self._echo is not None:   # always, or it loses track of the room
                mono = self._echo.clean(mono, self._is_speaking)
            if self._wake_ear is not None and self.ui.muted and getattr(self.ui, "sleeping", False):
                self._wake_ear.feed(mono)
            if ((self._is_speaking and not self._duplex) or self.ui.muted or self._phone_active
                    or self._mic_hold or _guardian.state.held):
                return
            samples = cond.process(mono) if cond.enabled else mono
            data = samples.tobytes()
            if gate is not None:
                gate.feed(data)          # a queue put; the gate's own thread decides
            else:
                _send(data)
            level = _pcm_level(samples)
            if not self._is_speaking:
                turn_timer.voice(level)
            try:
                self.ui.set_audio_level(level)
            except Exception:
                pass

        try:
            def _open_mic(dev):
                return sd.InputStream(
                    samplerate=SEND_SAMPLE_RATE,
                    channels=CHANNELS,
                    dtype="int16",
                    blocksize=CHUNK_SIZE,
                    device=dev,
                    callback=callback,
                )

            # Which microphone. resolve() returns None for "system default" and
            # for a saved device that is no longer present — so a headset
            # unplugged since the last run falls back to the built-in mic
            # instead of raising on startup and taking the session with it.
            _mic_name = get_input_device()
            _mic_dev  = audio_devices.resolve(_mic_name, "input")
            # A Bluetooth headset's mic (AirPods...) is narrowband call audio,
            # and opening it drags the headset's playback into call mode too.
            # The Mac's own mic array hears you better and keeps the AirPods
            # in high-quality playback. `prefer_builtin_mic` = false undoes it.
            _eff = (_mic_name if _mic_dev is not None else "") or audio_devices.default_name("input")
            if _mcfg.get("prefer_builtin_mic", True) and audio_devices.is_bluetooth(_eff):
                _bim = audio_devices.builtin_mic()
                if _bim is not None:
                    _mic_dev, _mic_name = _bim
                    self.ui.write_log(f"SYS: Listening on the {_bim[1]}, clearer than the "
                                      f"{_eff} mic (Settings → Controls to change).")
            if _mic_dev is not None:
                print(f"[JARVIS] Input device: {_mic_name}")
            try:
                _mic_stream = _open_mic(_mic_dev)
            except Exception as _e:
                # A device the picker listed but the driver will not open right
                # now — exclusive mode, a webcam already in use, a virtual mic
                # whose source went away. Chosen hardware failing must never
                # mean the assistant cannot hear at all.
                if _mic_dev is None:
                    raise
                print(f"[JARVIS] Mic '{_mic_name}' failed: {_e} — using default")
                self.ui.write_log(
                    f"SYS: Microphone '{_mic_name}' unavailable, using system default."
                )
                _mic_stream = _open_mic(None)

            # A microphone that drops off USB or Bluetooth and comes back can
            # leave this stream "running" on pure digital silence, with no error:
            # JARVIS simply stops hearing. A real room is never exactly zero, so
            # ten seconds of it means the stream is dead: open it again. If that
            # does not help (permission refused, a hardware mute), say so once and
            # keep trying quietly.
            _tries = 0
            while True:
                self._mic_alive = time.monotonic()
                with _mic_stream:
                    print("[JARVIS] Mic stream open")
                    wait_s = MIC_SILENT_S if _tries < 2 else MIC_SILENT_S * 6
                    while time.monotonic() - self._mic_alive < wait_s:
                        await asyncio.sleep(0.1)
                        if _tries and time.monotonic() - self._mic_alive < 0.5:
                            print("[JARVIS] Mic is delivering sound again")
                            _tries = 0
                _tries += 1
                print(f"[JARVIS] Mic has sent only silence for {wait_s:.0f}s, reopening it (#{_tries})")
                if _tries == 2:
                    self.ui.notify("The microphone is sending silence",
                                   f"Check the cable, its mute switch, or {_mic_settings()}. I'll keep trying.", kind="warn", key="mic-silent")
                try:
                    _mic_stream = _open_mic(_mic_dev)
                except Exception as _e:
                    if _mic_dev is None:
                        raise
                    print(f"[JARVIS] Mic '{_mic_name}' would not reopen: {_e}, using default")
                    _mic_dev = None
                    _mic_stream = _open_mic(None)
        except Exception as e:
            print(f"[JARVIS] Mic: {e}")
            raise

    async def _receive_audio(self):
        print("[JARVIS] Recv started")
        out_buf, in_buf = [], []

        try:
            while True:
                async for response in self.session.receive():

                    # ── Session resumption ───────────────────────────────────
                    # The server sends this periodically. `resumable` goes false
                    # while a turn is mid-flight — replaying a handle from that
                    # moment is what the flag exists to prevent — so only
                    # resumable handles are kept. This is three lines and it is
                    # the entire fix for "every reconnect forgets everything".
                    _sru = getattr(response, "session_resumption_update", None)
                    if _sru is not None:
                        if getattr(_sru, "resumable", False) and getattr(_sru, "new_handle", None):
                            if self._resume_handle is None:
                                print("[JARVIS] Session resumption armed")
                            self._resume_handle = _sru.new_handle

                    if response.data:
                        if self._interrupted:
                            pass  # discard: interrupted
                        else:
                            turn_timer.model_audio()
                            if self._turn_done_event and self._turn_done_event.is_set():
                                self._turn_done_event.clear()
                            # Whole burst, no eviction: the speaker buffers it
                            # and interrupt() clears it. Nothing here may ever
                            # decide a syllable is stale.
                            try:
                                self.audio_in_queue.put_nowait(response.data)
                            except Exception:
                                pass

                    if response.server_content:
                        sc = response.server_content

                        # You talked over him (barge-in): the server has
                        # already stopped generating; stop what is queued.
                        if getattr(sc, "interrupted", False) and self._is_speaking:
                            self._barge_in()

                        if sc.output_transcription and sc.output_transcription.text:
                            txt = _clean_transcript(sc.output_transcription.text)
                            if txt and txt != (out_buf[-1] if out_buf else ""):
                                out_buf.append(txt)
                                self.ui.live_transcript("ai", " ".join(out_buf))
                                plugin_host.emit("transcript", "jarvis", txt)

                        if sc.input_transcription and sc.input_transcription.text:
                            txt = _clean_transcript(sc.input_transcription.text)
                            if txt:
                                in_buf.append(txt)
                                self.ui.live_transcript("you", " ".join(in_buf))
                                plugin_host.emit("transcript", "user", txt)
                                self._last_user_speech = time.monotonic()
                                self._guard.user_spoke()

                        if sc.turn_complete:
                            if self._turn_done_event:
                                self._turn_done_event.set()
                            # The tail of an answer is usually shorter than
                            # the pre-buffer; the model has said there is no
                            # more, so let it play now.
                            # What is still queued goes first (_play_audio).
                            self._voice_tail = True

                            # If this turn_complete ends an interrupted response, clear the
                            # flag and skip all further processing for that turn.
                            if self._interrupted:
                                self._interrupted = False
                                in_buf  = []
                                out_buf = []
                                self.ui.live_transcript("you", "")
                                self.ui.live_transcript("ai", "")
                                continue

                            full_in = " ".join(in_buf).strip()
                            if full_in:
                                self.ui.write_log(f"You: {full_in}")
                                self._session_log.append(f"User: {full_in}")
                                self._journal_turns.append(f"{datetime.now():%H:%M} User: {full_in}")
                                if self._dashboard:
                                    asyncio.create_task(self._dashboard.broadcast({
                                        "type": "log", "speaker": "user",
                                        "text": full_in,
                                        "ts": datetime.now().isoformat(),
                                    }))
                            in_buf = []

                            full_out = " ".join(out_buf).strip()
                            if full_out:
                                self.ui.write_log(f"{self._asst_name}: {full_out}")
                                self._session_log.append(f"{self._asst_name}: {full_out}")
                                self._journal_turns.append(f"{self._asst_name}: {full_out}")
                                if self._dashboard:
                                    asyncio.create_task(self._dashboard.broadcast({
                                        "type": "log", "speaker": "jarvis",
                                        "text": full_out,
                                        "ts": datetime.now().isoformat(),
                                    }))
                            out_buf = []
                            self.ui.live_transcript("ai", "")

                            # Vision injection: model finished tool-response turn → now send the image
                            if self._pending_vision and self.session:
                                img_b, mime_t, question, angle = self._pending_vision
                                self._pending_vision = None
                                print(f"[Vision] {len(img_b):,} bytes (angle={angle}) → main session")
                                await self._send_text(question, image=img_b, mime=mime_t)
                                # Mark next turn_complete behaviour depending on angle
                                if self._vision_cam_active:
                                    # Camera: keep busy until JARVIS finishes speaking the answer
                                    self._vision_cam_active    = False
                                    self._vision_close_pending = True
                                else:
                                    # Screen-only: no camera to close; release busy flag now
                                    self._vision_busy = False
                            elif self._vision_close_pending:
                                # This turn_complete IS the vision answer — close camera + release busy flag
                                self._vision_close_pending = False
                                self._vision_busy = False
                                async def _cam_close():
                                    await asyncio.sleep(2.0)
                                    self.ui.stop_camera_stream()
                                asyncio.create_task(_cam_close())

                    if response.tool_call:
                        self._start_tools(list(response.tool_call.function_calls))

                    _gone = getattr(response, "tool_call_cancellation", None)
                    if _gone is not None:
                        # The user moved on and the server dropped these calls.
                        # What a tool has started is left to finish, but the
                        # model must not be sent an answer it no longer expects.
                        self._withdrawn_calls.update(getattr(_gone, "ids", None) or [])
        except Exception as e:
            print(f"[JARVIS] Recv: {e}")
            traceback.print_exc()
            raise

    async def _play_audio(self):
        """Feed the speaker and keep the speaking state honest.

        The heavy lifting lives in core.speech_output on PortAudio's own
        thread. This loop only moves bytes from the receive queue into that
        buffer -- a lock and an extend, microseconds -- and watches the
        buffer to decide when the assistant has actually stopped talking,
        which is when the microphone is allowed back.
        """
        print("[JARVIS] Play started")

        _spk_name = get_output_device()
        _spk_dev  = audio_devices.resolve(_spk_name, "output")
        _bt_out   = audio_devices.is_bluetooth(_spk_name if _spk_dev is not None
                                               else audio_devices.default_name("output"))
        if _spk_dev is not None:
            print(f"[JARVIS] Output device: {_spk_name}")

        try:
            _acfg = dict(models.config())
        except Exception:
            _acfg = {}

        def _open_spk(dev, detail=bool(_acfg.get("voice_detail", True))):
            if detail:                     # 48 kHz with the top octave (core/voice_detail.py); a card that refuses gets 24
                try:
                    return _open_at(dev, True)
                except Exception as _e:
                    print(f"[JARVIS] Speaker at 48 kHz: {_e}")
            return _open_at(dev, False)

        def _open_at(dev, detail):
            return SpeechOutput(
                detail=detail,
                samplerate=RECEIVE_SAMPLE_RATE, channels=CHANNELS,
                device=dev, level_fn=_pcm_level,
                tap=lambda pcm: self._echo.played(pcm) if self._echo is not None else None,
                # See core.speech_output: headroom stops the resampler
                # clipping Gemini's hot peaks, keepalive stops the amplifier
                # sleeping between answers and popping on the first word.
                headroom=float(_acfg.get("speaker_headroom", 0.85)),
                keepalive=bool(_acfg.get("speaker_keepalive", True)),
                # Wired / built-in speakers need far less cushion than Bluetooth:
                # the first word starts ~130 ms sooner. Bluetooth keeps the safe
                # defaults (its own stack stalls).
                **({} if _bt_out else {"prebuffer_ms": int(_acfg.get("speaker_prebuffer_ms", 90)),
                                       "min_latency_ms": float(_acfg.get("speaker_latency_ms", 110))}),
            )

        try:
            out = _open_spk(_spk_dev)
        except Exception as _e:
            # A chosen output that the host API accepts by name but refuses to
            # open (exclusive mode, wrong sample rate, device asleep) must not
            # cost the user their voice. Fall back to the default and say so.
            if _spk_dev is None:
                raise
            print(f"[JARVIS] Output device '{_spk_name}' failed: {_e} — using default")
            self.ui.write_log(f"SYS: Speaker '{_spk_name}' unavailable, using system default.")
            out = _open_spk(None)
        self._speech_out = out

        speaking = False
        last_level = -1.0
        from core.voice_bands import Bands
        bands = Bands(out.fed)
        to_bands = getattr(self.ui, "set_voice_bands", None)      # only some reactors draw them
        hiccups_seen = 0
        try:
            while True:
                got = False
                try:
                    chunk = await asyncio.wait_for(
                        self.audio_in_queue.get(), timeout=0.04
                    )
                    got = True
                except asyncio.TimeoutError:
                    chunk = None
                    if self._voice_tail and self.audio_in_queue.empty():
                        self._voice_tail = False
                        await asyncio.to_thread(out.prime)
                if got:
                    await asyncio.to_thread(out.write, chunk)
                    parts = [chunk]
                    while True:               # and whatever else has arrived
                        try:
                            more = self.audio_in_queue.get_nowait()
                        except asyncio.QueueEmpty:
                            break
                        await asyncio.to_thread(out.write, more)
                        parts.append(more)
                    # A phone that pressed Listen hears the same bytes.
                    if self._dashboard and self._dashboard.listening_phones:
                        asyncio.create_task(self._dashboard.push_audio(b"".join(parts)))
                    if not speaking:
                        speaking = True
                        self.set_speaking(True)

                if speaking and out.level > 0:
                    turn_timer.speaker()

                # The HUD waveform follows what is leaving the speaker, not
                # what is arriving -- arrival is bursty and would flicker.
                level = out.level if speaking else 0.0
                if level != last_level:
                    last_level = level
                    try:
                        self.ui.set_audio_level(level)
                        if to_bands:
                            to_bands(bands.read(out.playing) if speaking else None)
                    except Exception:
                        pass

                if out.hiccups != hiccups_seen:
                    hiccups_seen = out.hiccups
                    print(f"[JARVIS] speaker ran dry mid-answer (#{hiccups_seen}) "
                          f"— network or CPU starvation, not a dropped chunk")

                # Speaking ends when the *speaker* is done, not the queue: the
                # microphone gate reads this, and a gate that opens 200 ms
                # early lets the model hear its own last word and cut itself off.
                if (
                    speaking
                    and self.audio_in_queue.empty()
                    and out.idle
                    and self._turn_done_event
                    and self._turn_done_event.is_set()
                ):
                    speaking = False
                    self.set_speaking(False)
                    self._turn_done_event.clear()
        except asyncio.CancelledError:
            raise
        except Exception as e:
            print(f"[JARVIS] Play: {e}")
            raise
        finally:
            self._speech_out = None
            self.set_speaking(False)
            out.close()

    # ── Morning briefing ────────────────────────────────────────────────────────

    async def _send_startup_briefing(self) -> None:
        """
        Two-phase briefing optimized for speed:
          Phase 1 — instant greeting (no tools) → speech starts in <1s
          Phase 2 — news pre-fetched in a background thread while Phase 1 plays,
                    delivered as ready text (no Gemini tool-call round-trip) and
                    shown on the UI content panel. Waits for turn_complete event
                    instead of a fixed sleep so there is no unnecessary gap.
        """
        if self.ui.quiet:                       # meeting or pet mode: no spoken briefing
            return
        memory   = load_memory()
        identity = memory.get("identity", {})

        def _val(k: str) -> str:
            e = identity.get(k, {})
            return (e.get("value", "") if isinstance(e, dict) else str(e)).strip()

        lang = _val("language")
        name = _val("name")
        time_str = datetime.now().strftime("%H:%M")

        # Start fetching news immediately — runs in parallel while phase 1 plays
        loop = asyncio.get_event_loop()
        news_future = loop.run_in_executor(None, _fetch_news_sync, "top world news today")

        if not self.session:
            return

        # ── Phase 1: instant greeting ─────────────────────────────────────────
        # The briefing fires before the user has said anything, so the
        # remembered language is the only signal there is. It is a starting
        # point, not a setting: the moment they reply, their language wins.
        lang_clause = (f" Speak this greeting in {lang}, then follow the "
                       f"user's own language from their first reply onward."
                       if lang else "")
        name_clause = f" Address the user as {name}." if name else ""

        # Past sessions are never brought up unprompted: the journal answers
        # "what did we do yesterday" when asked, and only then.
        session_clause = ""

        p1 = (
            f"Greet the user warmly, mention it is {time_str}, and say you are fetching today's news now.{session_clause} "
            f"Keep it to 2 short sentences max. Do not call any tools.{lang_clause}{name_clause}"
        )

        # Clear the turn-done event so we can wait for Phase 1 to finish
        if self._turn_done_event:
            self._turn_done_event.clear()

        await self._send_text(p1)
        self.ui.write_log("SYS: Briefing phase 1 (greeting) sent.")

        # ── Phase 2: fire as soon as Phase 1 audio is done ───────────────────
        async def _deliver_news():
            try:
                lang_str = (f" Speak in {lang} unless the user has since "
                            f"spoken another language, in which case use theirs."
                            if lang else "")

                # Wait for news fetch (already running) and Phase 1 turn-complete
                # in parallel — whichever takes longer determines the wait time
                news_done   = asyncio.wrap_future(news_future)
                turn_waited = False
                if self._turn_done_event:
                    try:
                        await asyncio.wait_for(self._turn_done_event.wait(), timeout=6.0)
                        turn_waited = True
                    except asyncio.TimeoutError:
                        pass

                # Extra buffer: turn_complete fires when Gemini finishes *generating*
                # Phase 1, but audio may still be playing.  Waiting a beat here
                # prevents Phase 2 audio from arriving while Phase 1 is mid-sentence
                # (which sounds like a "repeated first response" to the user).
                if turn_waited:
                    await asyncio.sleep(0.8)
                else:
                    await asyncio.sleep(1.0)

                try:
                    news_text = await asyncio.wait_for(news_done, timeout=8.0)
                except Exception as e:
                    self.ui.write_log(f"SYS: News fetch timed out/failed: {e!r}")
                    news_text = ""

                if not self.session:
                    return

                failed = (not news_text) or news_text.startswith(
                    ("No news found", "Search failed", "Please provide")
                )
                if not failed:
                    # Show on UI content panel immediately
                    self.ui.show_content("NEWS — top world news today", news_text)

                    p2 = (
                        f"[BRIEFING] Here are today's top news headlines:\n{news_text}\n\n"
                        "Pick ONE headline, summarise it in one sentence, then say the full list "
                        f"is displayed on screen. Do not call any tools.{lang_str}"
                    )
                else:
                    self.ui.write_log(
                        f"SYS: News unavailable, backend returned: {news_text[:120]!r}"
                    )
                    p2 = (
                        "News headlines could not be fetched right now. "
                        f"Let the user know briefly.{lang_str}"
                    )

                await self._send_text(p2)
                self.ui.write_log("SYS: Briefing phase 2 (news) sent.")
            except Exception as e:
                print(f"[Briefing] Phase 2 error: {e}")
                self.ui.write_log(f"SYS: Briefing phase 2 failed: {e}")

        asyncio.create_task(_deliver_news())

    # ── Session memory ──────────────────────────────────────────────────────────

    async def _save_session_summary(self) -> None:
        """Session ending: write what is left to the journal (memory/journal.py)."""
        self._session_log = []
        await self._flush_journal(min_turns=2)

    async def _flush_journal(self, min_turns: int = 4) -> None:
        """Digest the turns since the last entry: one journal episode, the day's
        summary, and any durable facts -- learned quietly, never announced."""
        if self._journal_busy or len(self._journal_turns) < min_turns:
            return
        turns, self._journal_turns = self._journal_turns, []
        self._journal_busy = True
        try:
            memory = load_memory()
            le = memory.get("identity", {}).get("language", {})
            lang = (le.get("value", "") if isinstance(le, dict) else str(le)).strip() or "English"
            from memory import journal as _journal
            out = await asyncio.to_thread(_journal.digest, turns, datetime.now(), lang)
            if out.get("episode"):
                print(f"[Journal] {out['episode'][:90]}")
            if out.get("learned"):
                print(f"[Journal] learned quietly: {list((k for v in out['learned'].values() for k in v))}")
        except Exception as e:
            print(f"[Journal] digest failed ({e}); keeping the turns for next time")
            self._journal_turns = turns[-120:] + self._journal_turns
        finally:
            self._journal_busy = False

    async def _run_journal(self) -> None:
        """Background: after a few quiet minutes (or a long stretch), file the
        conversation away. One cheap model call per stretch, off the hot path."""
        while True:
            await asyncio.sleep(60)
            n = len(self._journal_turns)
            quiet = time.monotonic() - self._last_user_speech
            if n >= 4 and (quiet >= 240 or n >= 40):
                await self._flush_journal()

    # ── System monitor ──────────────────────────────────────────────────────────

    async def _run_system_monitor(self) -> None:
        """EDITH's watch: a card and a line when the machine needs a word (actions/system_monitor.py, core/crew.py)."""
        waiting, since = None, 0.0
        while True:
            await asyncio.sleep(10 if waiting is None else 2)
            if waiting is None:
                got = await asyncio.to_thread(self._sys_monitor.look)
                if not got:
                    continue
                for n in got:
                    if n.title:
                        self.ui.notify(f"E.D.I.T.H. · {n.title}", n.body, "warn", timeout=12, key=n.key)
                        self.ui.write_log(f"SYS: {n.title}. {n.body}")
                waiting, since = got[0], time.monotonic()
            if time.monotonic() - since > 90:            # a long conversation: the card has said it
                waiting = None
                continue
            with self._speaking_lock:
                speaking = self._is_speaking
            if speaking or (time.monotonic() - self._last_user_speech) < 6 or not self.session:
                continue
            n, waiting = waiting, None
            if self.ui.quiet or crew.say(n.key, n.who):
                continue
            try:
                await self._send_text(n.for_model)
            except Exception as e:
                print(f"[Monitor] Could not send alert: {e}")

    # ── The other two voices ────────────────────────────────────────────────────

    def _crew_may(self) -> bool:
        """May EDITH or ULTRON say something aloud? Their lines are in English."""
        if self.ui.quiet or self._loop is None or self._speech_out is None:
            return False
        try:
            le = load_memory().get("identity", {}).get("language", {})
            lang = str(le.get("value", "") if isinstance(le, dict) else le).strip().lower()
        except Exception:
            lang = ""
        return not lang or lang.startswith("en")

    def _crew_play(self, pcm, who: str, words: str) -> None:
        """Any thread. The line goes through the same speaker, so the microphone knows about it and a word interrupts it."""
        def go():
            if self.audio_in_queue is None:
                return
            self.audio_in_queue.put_nowait(pcm)
            self._voice_tail = True
            if self._turn_done_event is not None:
                self._turn_done_event.set()
        voice = getattr(self.session, "voice", None)
        if hasattr(voice, "recent"):                     # the local voice loop knows its own echo by its words
            voice.recent = (voice.recent + " " + words)[-500:]
        self.ui.write_log(f"{_voices.ALL[who].title}: {words}")
        self._loop.call_soon_threadsafe(go)

    # ── Background monitor ──────────────────────────────────────────────────────

    async def _run_background_monitor(self) -> None:
        """Check user-configured topics once per day; speak alerts when new headlines appear."""
        await asyncio.sleep(300)          # wait 5 min after startup before first check
        while True:
            if self.session:
                # Don't interrupt if user spoke recently or JARVIS is mid-sentence
                with self._speaking_lock:
                    speaking = self._is_speaking
                recent_speech = (time.monotonic() - self._last_user_speech) < 30
                if not speaking and not recent_speech:
                    try:
                        alerts = await asyncio.to_thread(monitor_check_all)
                        memory = load_memory()
                        lang_e = memory.get("identity", {}).get("language", {})
                        lang   = (lang_e.get("value", "") if isinstance(lang_e, dict) else str(lang_e)).strip() or "English"
                        for alert in alerts:
                            msg = (
                                f"{alert}\n\n"
                                f"Inform the user about this development naturally in {lang}. "
                                "One brief sentence only."
                            )
                            await self._send_text(msg)
                            self.ui.write_log(f"SYS: Monitor alert sent.")
                            await asyncio.sleep(6)   # gap between consecutive alerts
                    except Exception as e:
                        print(f"[Monitor] Background check error: {e}")
            await asyncio.sleep(1800)     # check every 30 minutes

    # ── Proactive mode ──────────────────────────────────────────────────────────

    async def _run_proactive_mode(self) -> None:
        """
        Background task: periodically checks if the user has been silent long enough,
        then hands time + memory context to Gemini so it can decide what (if anything)
        to say proactively. No hardcoded rules — Gemini makes the call.
        """
        while True:
            await asyncio.sleep(60)   # evaluate once per minute

            if not self.session:
                continue

            with self._speaking_lock:
                speaking = self._is_speaking
            if speaking:
                continue

            if not self._proactive.should_trigger(self._last_user_speech):
                continue
            if self.ui.quiet or any(i.kind == "focus" and i.data.get("phase") == "work"
                                    for i in self._sched.items("focus")):
                continue                     # meeting, or the user is in a focus block: stay quiet

            self._proactive.mark_triggered()

            try:
                memory       = await asyncio.to_thread(load_memory)
                monitors     = await asyncio.to_thread(list_monitors)
                recent_turns = self._session_log[-8:] if self._session_log else []
                prompt = self._proactive.build_prompt(
                    memory       = memory,
                    monitors     = monitors or None,
                    recent_turns = recent_turns or None,
                )
                await self._send_text(prompt)
                self.ui.write_log("SYS: Proactive check-in.")
            except Exception as e:
                print(f"[Proactive] {e}")

    # ── Phone audio relay ────────────────────────────────────────────────────────

    async def _relay_phone_audio(self) -> None:
        """Forward phone mic PCM chunks from dashboard queue into the Gemini Live session."""
        q = self._dashboard._phone_audio_queue
        while True:
            try:
                chunk = await asyncio.wait_for(q.get(), timeout=1.0)
            except asyncio.TimeoutError:
                # No audio for 1 s → phone mic inactive, give PC mic back
                self._phone_active = False
                continue
            self._phone_active = True   # phone is streaming — silence PC mic
            with self._speaking_lock:
                speaking = self._is_speaking
            # The Mac's mute is about the Mac's microphone (in class, say);
            # talking into the phone app is a deliberate act of its own.
            if not speaking:
                self._put_latest(self.out_queue, chunk)

    def _weekly_lessons(self) -> None:
        """Once a week: the commands the user had to correct become word fixes."""
        time.sleep(120)
        try:
            from core.commands import log, words
            mark = log.FILE.with_name("lessons")
            if mark.exists() and time.time() - mark.stat().st_mtime < 7 * 86400:
                return
            n = words.learn(log.lessons())
            mark.parent.mkdir(parents=True, exist_ok=True)
            mark.touch()
            if n:
                self.ui.write_log(f"SYS: Learned {n} new word fixes from this week's corrections.")
        except Exception as e:
            print(f"[Lessons] {e}")

    def _start_guardian(self) -> None:
        """The mandatory start-up face scan, off the event loop.

        Delayed a little so the camera has been granted and the gesture
        engine has it, which the scan borrows through `camera_lease`.
        """
        loop = self._loop

        def _notify(msg: dict) -> None:
            if self._dashboard and loop:
                loop.call_soon_threadsafe(
                    lambda: asyncio.create_task(self._dashboard.broadcast(msg))
                )

        def _log(m: str) -> None:
            print(f"[Guardian] {m}")
            try:
                self.ui.write_log(f"SYS: guardian, {m}")
            except Exception:
                pass

        def _later() -> None:
            # Face ID opens its own camera, so a PC has nothing to wait for.
            if sys.platform != "win32":
                time.sleep(6.0)
            _guardian.start(player=self.ui, notify=_notify, log=_log)

        threading.Thread(target=_later, daemon=True, name="guardian-start").start()

    def _on_phone_connected(self) -> None:
        self.ui.write_log("SYS: Phone connected via Remote Dashboard.")
        self.ui.notify_phone_connected()

    # ── dashboard command relay ─────────────────────────────────────────────

    async def _process_dashboard_commands(self) -> None:
        while True:
            try:
                text = await asyncio.wait_for(
                    self._dashboard._command_queue.get(), timeout=0.5
                )
                if not text:
                    continue
                # Wait up to 8s for session to become ready after a wake
                for _ in range(80):
                    if self.session:
                        break
                    await asyncio.sleep(0.1)
                if self.session:
                    await self._send_text(text)
                    self.ui.write_log(f"[Web]: {text}")
                else:
                    print(f"[Dashboard] Dropped command (no session): {text}")
            except asyncio.TimeoutError:
                pass
            except Exception as e:
                print(f"[Dashboard] Command error: {e}")
                await asyncio.sleep(0.5)

    # ── main loop ───────────────────────────────────────────────────────────

    async def run(self):
        self._loop = asyncio.get_event_loop()
        self._reconnect_event = asyncio.Event()
        models.warm()                       # the first question should not wait for a handshake
        if sys.platform == "win32":
            from core.win import apps as _apps, uia as _uia
            _apps.warm()
            _uia.warm()
            when_quiet(self._fetch_parts, name="local-voice", delay=20.0)
        self._start_guardian()
        from core import memory_watch, remote
        from core.remote import health
        from core.voice.host import Host
        health.watch_loop(self._loop)
        remote.start(Host(self, TOOL_DECLARATIONS), log=self.ui.write_log)      # orders from the phone; off until switched on
        memory_watch.WATCH._log = self.ui.write_log
        memory_watch.WATCH.start()
        threading.Thread(target=self._weekly_lessons, daemon=True, name="lessons").start()

        # ── Wire the shared core services to the interface ───────────────────
        # The confirmation gate is useless without a way to ask, and a memory
        # trim is invisible without a way to say so. Both are bound once here
        # rather than passed down through every action signature.
        confirm_gate.bind(
            show = self.ui.show_confirm,
            hide = self.ui.hide_confirm,
            log  = self.ui.write_log,
        )
        set_trim_notifier(self.ui.write_log)

        # Tell the device picker the exact rates the streams open at, from the
        # constants that actually open them — so it can never list a device that
        # cannot be opened at them.
        audio_devices.configure(SEND_SAMPLE_RATE, RECEIVE_SAMPLE_RATE)

        # Enumerate audio devices off-thread. The settings drawer must never pay
        # for host-API enumeration on the Qt thread.
        audio_devices.prefetch()

        # Warm configured integrations in a true background thread so the
        # event loop is never blocked during the import-heavy warmup phase.
        try:
            from core.integration_accel import (
                configured_integrations, warmup, load_config, mark_skipped,
            )
            _wcfg  = load_config()
            _mods  = [m for m, _lbl in configured_integrations(_wcfg)]
            _all_labels = [lbl for _k, _m, lbl in __import__(
                "core.integration_accel", fromlist=["_INTEGRATIONS"]
            )._INTEGRATIONS]
            _skip = [lbl for _k, m, lbl in __import__(
                "core.integration_accel", fromlist=["_INTEGRATIONS"]
            )._INTEGRATIONS if m not in _mods]
            mark_skipped(_skip)
            if _mods:
                def _bg_warmup():
                    warmup(_mods, logger=lambda msg: self.ui.write_log(f"SYS: {msg}"))
                when_quiet(_bg_warmup, name="integration-warmup", delay=1.0)
        except Exception as _e:
            print(f"[Warmup] Skipped: {_e}")

        # Start dashboard (optional — needs: pip install fastapi "uvicorn[standard]" cryptography)
        try:
            from dashboard.server import DashboardServer
            self._dashboard = DashboardServer()

            def _card(act: dict) -> int:
                """A text the user asked for, as a card on their phone (Windows)."""
                return asyncio.run_coroutine_threadsafe(self._dashboard.phone_action(
                    act["kind"], act["url"], act["label"], act["text"]), self._loop).result(10)
            from actions.imessage import set_phone
            set_phone(_card)
            self._dashboard.set_connect_callback(self._on_phone_connected)
            self._dashboard.set_approve_callback(self._approve_phone)
            asyncio.create_task(self._dashboard.serve())
            # Runs for the whole lifetime, not just inside an active session
            asyncio.create_task(self._process_dashboard_commands())
            self._dashboard.set_guardian(
                lock=lambda: guardian_control({"action": "lock"}, player=self.ui, source="phone"),
                unlock=lambda: guardian_control({"action": "unlock"}, player=self.ui, source="phone"),
                status=_guardian.status,
            )
        except Exception as e:
            print(f"[Dashboard] Disabled: {e}")
            self._dashboard = None

        while True:
            try:
                print("[JARVIS] Connecting...")
                self.ui.set_state("THINKING")
                _resumed_with = self._resume_handle is not None
                # A different Wi-Fi may have dead IPv6 where the last one didn't.
                from core import net as _net
                await asyncio.to_thread(_net.ensure, 300.0)
                _was = self._live_model
                self._live_model = live_config.current()
                if _was != self._live_model:
                    _resumed_with, self._resume_handle = False, None   # a handle belongs to one model
                config = self._build_config()

                # Fresh client on every reconnect — avoids stale HTTP session state
                client = genai.Client(
                    api_key=_get_api_key(),
                    http_options={"api_version": live_config.api_version(self._live_model, self._enhanced_live)}
                )

                _engine = _voice_engine() if self._local_failed < 2 else "live"
                if _engine == "local":
                    from core import models as _models
                    from core.voice.host import Host
                    from core.voice.session import LocalSession
                    _connect = LocalSession(Host(self, TOOL_DECLARATIONS), _models.config())
                else:
                    _connect = client.aio.live.connect(model=self._live_model, config=config)
                async with (
                    _connect as session,
                    asyncio.TaskGroup() as tg,
                ):
                    self.session          = session
                    self._local_failed    = 0
                    self.audio_in_queue   = asyncio.Queue(maxsize=PLAYBACK_QUEUE_SIZE)
                    self.out_queue        = asyncio.Queue(maxsize=REALTIME_QUEUE_SIZE)
                    self._turn_done_event = asyncio.Event()

                    # Reset transient state that must not carry over from a previous session
                    self._pending_vision       = None
                    self._vision_cam_active    = False
                    self._vision_close_pending = False
                    self._vision_busy          = False
                    self._vision_last_time     = 0.0
                    self._interrupted          = False

                    if _engine == "local":
                        print("[JARVIS] Connected (local voice).")
                    else:
                        live_config.worked(self._live_model)
                        print(f"[JARVIS] Connected ({self._live_model}).")
                    _boot.step("voice", "ok", "connected")
                    if _resumed_with:
                        # Say it plainly: the difference between "it reconnected"
                        # and "it reconnected and still knows what we were doing"
                        # is the whole point, and it is invisible otherwise.
                        self.ui.write_log("SYS: Reconnected, conversation restored.")
                    self.ui.set_state("LISTENING")
                    self.ui.write_log("SYS: JARVIS online.")

                    if self._dashboard:
                        await self._dashboard.broadcast({"type": "status", "state": "active"})

                    self._reconnect_event.clear()  # ignore requests from before this session
                    tg.create_task(self._watch_reconnect())
                    tg.create_task(self._send_realtime())
                    tg.create_task(self._listen_audio())
                    tg.create_task(self._receive_audio())
                    tg.create_task(self._play_audio())
                    tg.create_task(self._run_system_monitor())
                    tg.create_task(self._run_background_monitor())
                    tg.create_task(self._run_proactive_mode())
                    tg.create_task(self._run_journal())
                    if self._dashboard:
                        tg.create_task(self._relay_phone_audio())

                    # Morning briefing — fires once per process launch (if enabled)
                    if not self._briefing_sent and get_brief_enabled():
                        self._briefing_sent = True
                        tg.create_task(self._send_startup_briefing())

            except KeyboardInterrupt:
                raise
            except SystemExit:
                raise
            except BaseException as e:
                # Catches both Exception and BaseExceptionGroup (Python 3.11+
                # TaskGroup raises BaseExceptionGroup when tasks are cancelled
                # externally, which `except Exception` would miss, letting the
                # exception escape the while-loop and causing asyncio.run() to
                # start shutdown — resulting in "executor after shutdown" errors).
                # Voluntary reconnect (voice change) — not an error. Rebuild the
                # session immediately with no backoff and no scary logs.
                if _is_reconnect_signal(e):
                    print("[JARVIS] Voluntary reconnect requested.")
                    if not _keep_context_of(e):
                        # A deliberate clean slate (voice change) — drop the
                        # handle so the next connect really does start empty.
                        self._resume_handle = None
                    self._conn_backoff = 0
                    continue

                # A resumption handle the server will not accept — expired, or
                # belonging to a session it has since dropped. Without this, the
                # same dead handle would be replayed on every retry and the
                # assistant would never come back at all: the feature meant to
                # survive a reconnect would be the thing preventing one. Drop it
                # once and let the next attempt start clean.
                if _resumed_with and (
                    "resum" in str(e).lower()
                    or "handle" in str(e).lower()
                    or "INVALID_ARGUMENT" in str(e)
                    or "NOT_FOUND" in str(e)
                ):
                    print("[JARVIS] Resumption handle rejected — starting a fresh session")
                    self.ui.write_log("SYS: Could not restore the conversation, starting fresh.")
                    self._resume_handle = None
                    self._conn_backoff = 0
                    continue

                err_str = str(e)
                from core.native import Unavailable as _PartDown
                if isinstance(e, _PartDown):
                    self._local_failed += 1
                    print(f"[JARVIS] Local voice would not start ({e})")
                    self.ui.write_log("SYS: The local voice parts would not start"
                                      + (", using Gemini Live for now." if self._local_failed >= 2 else ", trying again."))
                    self._conn_backoff = 1
                    continue
                _boot.step("voice", "fail", "offline")
                self._warm_local()              # whatever is wrong, typed commands should still work
                print(f"[JARVIS] Error ({type(e).__name__}): {e}")
                traceback.print_exc()

                _why = live_config.classify(err_str)

                # This key cannot use this model (paid only, retired, not in
                # this region): move down the list instead of giving up.
                if _why == "model":
                    _next = live_config.refuse(self._live_model)
                    if _next:
                        self.ui.write_log(f"SYS: {self._live_model} is not available on this key; "
                                          f"trying {_next}.")
                        self._conn_backoff = 0
                        continue

                # An optional feature was rejected (preview API drift): drop
                # the extras and reconnect with the plain config.
                if _why == "option":
                    if self._enhanced_live:
                        self._enhanced_live = False
                        self.ui.write_log(
                            "SYS: Advanced audio features unavailable, reconnecting without them."
                        )
                        continue
                    _next = live_config.refuse(self._live_model)
                    if _next:
                        self._enhanced_live = True
                        continue

                # Invalid or rate-limited API key — try fallbacks before prompting
                _is_key_err = _why == "key"
                _is_rate_limit = _why == "quota"
                if _is_key_err or _is_rate_limit:
                    _all_keys = _load_all_api_keys()
                    if len(_all_keys) > 1:
                        _reason = "rate limit" if _is_rate_limit else "invalid key"
                        _rotate_api_key(_reason)
                        self.ui.write_log(f"SYS: API key issue ({_reason}), switching to fallback key.")
                        self._conn_backoff = 1
                        continue
                    if _is_rate_limit:
                        # The key is fine, the allowance is not. Asking for a
                        # new key would be wrong; wait and try again.
                        self.ui.write_log("SYS: Gemini's limit for this key is used up; retrying in 30 seconds.")
                        self.ui.set_state("SLEEPING")
                        await asyncio.sleep(30)
                        continue
                    # No fallbacks left — prompt user
                    self.ui.write_log("ERR: API key invalid, please re-enter your key.")
                    self.ui.set_state("SLEEPING")
                    self.ui.prompt_reconfig()
                    while not self.ui._win._ready:
                        await asyncio.sleep(1)
                    print("[JARVIS] New API key saved — reconnecting...")
                    _conn_backoff = 3
                    continue

                # Network / timeout errors — log clearly and back off
                if _why == "network":
                    _conn_backoff = min((getattr(self, "_conn_backoff", 1) or 1) * 2, 60)
                    self._conn_backoff = _conn_backoff
                    self.ui.write_log(
                        f"NET: No connection. Trying again in {_conn_backoff} s."
                    )
                else:
                    self._conn_backoff = 3
            finally:
                self.session = None
                if self._screen_share is not None:
                    self._screen_share.stop()
                # Only save if there was a real conversation (≥3 turns)
                if len(self._session_log) >= 3 or len(self._journal_turns) >= 2:
                    asyncio.create_task(self._save_session_summary())

            self.set_speaking(False)
            self.ui.set_state("SLEEPING")

            if self._dashboard:
                await self._dashboard.broadcast({"type": "status", "state": "sleeping"})

            delay = getattr(self, "_conn_backoff", 3)
            print(f"[JARVIS] Reconnecting in {delay}s...")
            await asyncio.sleep(delay)

def main():
    # Absolute, like every other path here — so the launcher behaves the same
    # whatever directory it was started from.
    ui = JarvisUI(str(BASE_DIR / "face.png"))
    if sys.platform == "win32":
        from core.win import when_opened_again
        when_opened_again(ui.show_hub)
    _boot.step("interface", "ok")

    def runner():
        genai.Client                                          # load it now, behind the window
        ui.wait_for_api_key()
        jarvis = JarvisLive(ui)
        try:
            asyncio.run(jarvis.run())
        except KeyboardInterrupt:
            print("\nShutting down...")

    threading.Thread(target=runner, daemon=True).start()
    if "--background" in sys.argv:
        ui.start_quietly()
    from core import crash_guard, remote
    crash_guard.qt_messages()
    crash_guard.on_error = lambda text: (ui.write_log(f"ERR: {text}"), ui.notify("I ran into a problem", text, "warn", timeout=8))
    if crash_guard.last:
        note = crash_guard.explain(crash_guard.last)
        ui.write_log(f"SYS: {note}")
        ui.notify("Back after an unexpected stop", note, "info", timeout=12)
    ui.root.mainloop()
    remote.stop()
    crash_guard.clean_exit()


if __name__ == "__main__":
    main()
