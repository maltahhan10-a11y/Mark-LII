"""Global hotkeys and the control switches: what exists, the defaults, and the
config that overrides them. Pure data and validation -- no Qt, no Quartz --
so the settings page, the window and the tests all read one definition.

Config keys (all optional; missing means default):
    hotkeys          {action: "ctrl+alt+o" | "" (disabled)}
    hotkeys_enabled  master switch for every global hotkey
    mute_mode        toggle | hold_mute | hold_talk
    orb_enabled, glow_enabled, gestures_enabled, start_muted
"""
from __future__ import annotations

import sys

from core.hotkey import KEYCODES, parse

# (id, label, default combo, group). Defaults sit on Control+Option so they
# never collide with typing or with the usual Cmd shortcuts in other apps.
ACTIONS: tuple[tuple[str, str, str, str], ...] = (
    ("ask",       "Ask about highlighted text",   "alt+space",        "Assistant"),
    ("mute",      "Microphone (see mute mode)",   "ctrl+alt+m",       "Assistant"),
    ("interrupt", "Stop talking",                 "ctrl+alt+.",       "Assistant"),
    ("look",      "Look at my screen",            "",                 "Assistant"),
    ("focus",     "Focus session on / off",       "ctrl+alt+f",       "Assistant"),
    ("agenda",    "Timers & alarms",              "ctrl+alt+t",       "Assistant"),
    ("stop_tasks", "Stop running tasks",          "ctrl+alt+delete",  "Assistant"),
    ("palette",   "Command palette",              "ctrl+alt+k",       "Windows"),
    ("hub",       "Show / hide the hub",          "ctrl+alt+j",       "Windows"),
    ("orb",       "Show / hide the floating orb", "ctrl+alt+o",       "Windows"),
    ("sketch",    "Open Sketchlab",               "",                 "Windows"),
    ("globe",     "Open the globe",               "",                 "Windows"),
    ("glow",      "Border glow on / off",         "ctrl+alt+g",       "Visuals"),
    ("graphics",  "Graphics: auto / eco / full",  "",                 "Visuals"),
    ("camera",    "Camera + gestures on / off",   "ctrl+alt+c",       "Camera"),
    ("meeting",   "Meeting mode",                 "ctrl+alt+shift+m", "Camera"),
    ("pet",       "Pet mode on / off",            "ctrl+alt+p",       "Assistant"),
    ("pet_chat",  "Pet chat panel",               "ctrl+alt+space",   "Assistant"),
)
IDS = tuple(a[0] for a in ACTIONS)
DEFAULTS = {a[0]: a[2] for a in ACTIONS}
WINDOWS = sys.platform == "win32"
if WINDOWS:
    DEFAULTS["ask"] = "ctrl+alt+space"               # Alt+Space opens the window menu there
    DEFAULTS["pet_chat"] = "ctrl+alt+shift+space"
LABELS = {a[0]: a[1] for a in ACTIONS}

MUTE_MODES = (("toggle", "Toggle", "Press once to mute, again to unmute"),
              ("hold_mute", "Hold to mute", "Muted only while the key is held"),
              ("hold_talk", "Push to talk", "Always muted; hold the key to speak"))

SWITCHES = {"hotkeys_enabled": True, "orb_enabled": True, "glow_enabled": True,
            "gestures_enabled": True, "start_muted": False, "welcome_back": True,
            "prefer_builtin_mic": True, "mic_autogain": True, "clipboard_panel": True,
            "wake_word": False, "command_only": True, "reply_sounds": True,
            "captions": True}
# Settings that only take effect when the microphone is reopened.
AUDIO_KEYS = ("prefer_builtin_mic", "mic_autogain", "barge_in", "wake_word", "voice_engine", "command_only", "reply_sounds")

_MOD_ORDER = ("ctrl", "alt", "shift", "cmd")
_MOD_NAME = {"Control": "ctrl", "Alternate": "alt", "Shift": "shift", "Command": "cmd"}
_GLYPH = {"ctrl": "⌃", "alt": "⌥", "shift": "⇧", "cmd": "⌘"}
_KEY_GLYPH = {"space": "Space", "return": "↩", "tab": "⇥", "escape": "⎋", "delete": "⌫",
              "left": "←", "right": "→", "up": "↑", "down": "↓", "minus": "-", "equal": "="}
# On a PC keys are written out, and "delete" is the key marked Backspace.
_WIN_MOD = {"ctrl": "Ctrl", "alt": "Alt", "shift": "Shift", "cmd": "Win"}
_WIN_KEY = {"return": "Enter", "escape": "Esc", "delete": "Backspace", "minus": "-", "equal": "="}
_FKEYS = {f"f{i}" for i in range(1, 13)}


_WIN_RESERVED = {"alt+tab", "alt+f4", "alt+space", "alt+escape", "ctrl+escape", "ctrl+shift+escape", "f12",
                 "cmd+l", "cmd+d", "cmd+e", "cmd+r", "cmd+tab", "cmd+space", "cmd+v", "cmd+i"}


def hint(glyphs: str) -> str:
    """A Mac shortcut hint ('⌘⇧M') as this machine writes it ('Ctrl+Shift+M').
    In-window shortcuts use Command on a Mac and Ctrl on a PC."""
    if not WINDOWS or not glyphs:
        return glyphs
    names = {"⌘": "Ctrl", "⌃": "Ctrl", "⌥": "Alt", "⇧": "Shift"}
    mods = [names[ch] for ch in glyphs if ch in names]
    key = "".join(ch for ch in glyphs if ch not in names)
    return "+".join(dict.fromkeys(mods + [{"⌫": "Backspace", "space": "Space"}.get(key, key)]))


def normalise(combo: str) -> str:
    """Canonical spelling ('Cmd+Shift+J' -> 'shift+cmd+j'); '' if invalid or empty."""
    spec = parse(combo)
    if spec is None:
        return ""
    code, mods = spec
    key = next(k for k, v in KEYCODES.items() if v == code and k not in ("opt",))
    names = {_MOD_NAME[m] for m in mods}
    return "+".join([m for m in _MOD_ORDER if m in names] + [key])


def pretty(combo: str) -> str:
    """'ctrl+alt+o' -> '⌃⌥O' for display; '' stays ''."""
    c = normalise(combo)
    if not c:
        return ""
    *mods, key = c.split("+")
    if WINDOWS:
        return "+".join([_WIN_MOD[m] for m in mods] + [_WIN_KEY.get(key, key.capitalize())])
    return "".join(_GLYPH[m] for m in mods) + _KEY_GLYPH.get(key, key.upper())


def validate(combo: str) -> str:
    """'' if the combo is usable as a global hotkey, else why not."""
    if not str(combo or "").strip():
        return ""                                   # empty = disabled, always fine
    c = normalise(combo)
    if not c:
        return "Not a key JARVIS can bind."
    *mods, key = c.split("+")
    if not mods and key not in _FKEYS:
        return f"Add a modifier ({'Ctrl, Alt, Shift or Win' if WINDOWS else '⌃ ⌥ ⇧ ⌘'}) so normal typing is never captured."
    if mods == ["shift"] and key not in _FKEYS:
        return f"Shift alone just types capitals -- add {'Ctrl, Alt or Win' if WINDOWS else '⌃, ⌥ or ⌘'}."
    if WINDOWS:
        if c in _WIN_RESERVED or (mods == ["ctrl"] and key in "cvxzaswfnpt"):
            return "That one is reserved by Windows / every app."
        return ""
    if c in ("cmd+c", "cmd+v", "cmd+x", "cmd+z", "cmd+a", "cmd+q", "cmd+w", "cmd+tab", "cmd+space"):
        return "That one is reserved by macOS / every app."
    return ""


def bindings(cfg: dict) -> dict[str, str]:
    """action -> canonical combo ('' = disabled), defaults filled in."""
    saved = cfg.get("hotkeys") if isinstance(cfg.get("hotkeys"), dict) else {}
    out = {}
    for aid in IDS:
        if aid in saved:
            raw = saved[aid]
        elif aid == "ask" and cfg.get("ask_hotkey"):
            raw = cfg["ask_hotkey"]                 # the older single-key setting
        else:
            raw = DEFAULTS[aid]
        out[aid] = normalise(raw) if raw and not validate(raw) else ""
    return out


def conflicts(binds: dict[str, str]) -> dict[str, list[str]]:
    """combo -> actions sharing it (only combos used more than once)."""
    seen: dict[str, list[str]] = {}
    for aid, c in binds.items():
        if c:
            seen.setdefault(c, []).append(aid)
    return {c: ids for c, ids in seen.items() if len(ids) > 1}


def switch(cfg: dict, key: str) -> bool:
    v = cfg.get(key, SWITCHES[key])
    return bool(v) if isinstance(v, bool) else str(v).lower() not in ("0", "false", "off", "no")


def mute_mode(cfg: dict) -> str:
    m = str(cfg.get("mute_mode") or "toggle")
    return m if m in {k for k, _l, _d in MUTE_MODES} else "toggle"
