import json
import sys
from pathlib import Path

def get_base_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parent.parent

BASE_DIR    = get_base_dir()
CONFIG_DIR  = BASE_DIR / "config"
CONFIG_FILE = CONFIG_DIR / "api_keys.json"

def ensure_config_dir() -> None:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)

def config_exists() -> bool:
    return CONFIG_FILE.exists()

def save_api_keys(gemini_api_key: str) -> None:
    ensure_config_dir()

    data: dict = {}
    if CONFIG_FILE.exists():
        try:
            data = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        except Exception:
            data = {}

    data["gemini_api_key"] = gemini_api_key.strip()

    CONFIG_FILE.write_text(
        json.dumps(data, indent=2),
        encoding="utf-8"
    )

def load_api_keys() -> dict:
    if not CONFIG_FILE.exists():
        return {}
    try:
        return json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
    except Exception as e:
        print(f"Failed to load api_keys.json: {e}")
        return {}

def get_gemini_key() -> str | None:
    return load_api_keys().get("gemini_api_key")

def is_configured() -> bool:
    key = get_gemini_key()
    return bool(key and len(key) > 15)


def get_assistant_name() -> str:
    """Return the configured assistant name, or 'JARVIS' if not set."""
    return load_api_keys().get("assistant_name", "JARVIS") or "JARVIS"


def get_user_name() -> str:
    """Return the configured user name for addressing."""
    return load_api_keys().get("user_name", "")


def save_assistant_config(assistant_name: str, user_name: str) -> None:
    """Persist assistant name and user name to config."""
    ensure_config_dir()
    data: dict = {}
    if CONFIG_FILE.exists():
        try:
            data = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        except Exception:
            data = {}
    data["assistant_name"] = assistant_name.strip() or "JARVIS"
    data["user_name"] = user_name.strip()
    CONFIG_FILE.write_text(json.dumps(data, indent=4), encoding="utf-8")


# ── Assistant voice ──────────────────────────────────────────────────────────
# Gemini Live prebuilt voices. Names are proper nouns — identical in every
# language, so this list is safe to show verbatim in any locale.
#
# The first row is the set that suits the JARVIS delivery: calm, male,
# unhurried, and willing to hold a Received Pronunciation accent when the
# system instruction asks for one (see JARVIS_DELIVERY in main.py — the
# accent comes from the direction, the timbre comes from the voice). The
# second row is the original general-purpose set, kept so nothing that was
# selectable before stops being selectable.
JARVIS_VOICES    = ["Algieba", "Iapetus", "Umbriel", "Schedar",
                    "Rasalgethi", "Sadaltager", "Charon"]
OTHER_VOICES     = ["Puck", "Kore", "Fenrir", "Aoede"]
AVAILABLE_VOICES = JARVIS_VOICES + OTHER_VOICES

# Smooth and even — the closest prebuilt timbre to the unhurried, level
# delivery the character is written for. Change it in Customise Assistant.
DEFAULT_VOICE    = "Algieba"


def get_voice() -> str:
    """Return the configured Live voice, falling back to the default if unset
    or if the stored value is not a voice we recognise."""
    v = load_api_keys().get("voice_name", DEFAULT_VOICE) or DEFAULT_VOICE
    return v if v in AVAILABLE_VOICES else DEFAULT_VOICE


def save_voice(voice_name: str) -> None:
    """Persist the chosen Live voice. Unknown names collapse to the default so a
    bad value can never reach the API and break the session."""
    ensure_config_dir()
    data: dict = {}
    if CONFIG_FILE.exists():
        try:
            data = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        except Exception:
            data = {}
    v = (voice_name or "").strip()
    data["voice_name"] = v if v in AVAILABLE_VOICES else DEFAULT_VOICE
    CONFIG_FILE.write_text(json.dumps(data, indent=4), encoding="utf-8")


def get_brief_enabled() -> bool:
    return load_api_keys().get("morning_brief_enabled", True)


def save_brief_enabled(enabled: bool) -> None:
    ensure_config_dir()
    data: dict = {}
    if CONFIG_FILE.exists():
        try:
            data = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        except Exception:
            data = {}
    data["morning_brief_enabled"] = enabled
    CONFIG_FILE.write_text(json.dumps(data, indent=4), encoding="utf-8")


# ── Audio devices ────────────────────────────────────────────────────────────
# Stored as device NAMES, not sounddevice indices. Indices shift every time a
# USB device is plugged in or removed, so a saved index silently starts pointing
# at a different microphone. The empty string means "system default", which is
# both the factory setting and what an unresolvable saved device falls back to —
# so unplugging a headset degrades to the built-in speakers instead of crashing.

def _patch_config(**fields) -> None:
    """Read-modify-write one or more keys in api_keys.json.

    Every setter in this file open-coded this. Collapsing it here means a new
    setting is one line, and there is one place where a corrupt config file is
    handled instead of nine."""
    ensure_config_dir()
    data: dict = {}
    if CONFIG_FILE.exists():
        try:
            data = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        except Exception:
            data = {}
    data.update(fields)
    # Written beside the file and swapped in, so a crash halfway through can
    # never leave an empty config with every key gone.
    part = CONFIG_FILE.with_suffix(".part")
    part.write_text(json.dumps(data, indent=4), encoding="utf-8")
    part.replace(CONFIG_FILE)


def get_input_device() -> str:
    """Microphone device name, or '' for the system default."""
    return (load_api_keys().get("input_device", "") or "").strip()


def save_input_device(name: str) -> None:
    _patch_config(input_device=(name or "").strip())


def get_output_device() -> str:
    """Speaker device name, or '' for the system default."""
    return (load_api_keys().get("output_device", "") or "").strip()


def save_output_device(name: str) -> None:
    _patch_config(output_device=(name or "").strip())


def get_plugin_enabled(plugin_name: str) -> bool:
    """Plugins are enabled by default the moment they're discovered (opt-out model)."""
    return load_api_keys().get("plugins_enabled", {}).get(plugin_name, True)


def save_plugin_enabled(plugin_name: str, enabled: bool) -> None:
    ensure_config_dir()
    data: dict = {}
    if CONFIG_FILE.exists():
        try:
            data = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        except Exception:
            data = {}
    plugins_cfg = data.get("plugins_enabled")
    if not isinstance(plugins_cfg, dict):
        plugins_cfg = {}
    plugins_cfg[plugin_name] = enabled
    data["plugins_enabled"] = plugins_cfg
    CONFIG_FILE.write_text(json.dumps(data, indent=4), encoding="utf-8")

# The reactor's parts, each its own colour. The glow follows the UI accent;
# these are the metal and the acrylic. Missing keys mean the defaults.
REACTOR_PARTS = ("copper", "brass", "steel", "drum")
REACTOR_DEFAULTS = {"copper": "#e08a4e", "brass": "#b08a4a", "steel": "#8d98a6", "drum": "#2a313b"}
# what the reactor before this one was made of: a saved copy of those was never a choice
_REACTOR_BEFORE = {"copper": "#c46a30", "brass": "#4a3614", "steel": "#1c2229", "drum": "#3a4a55"}
# What the Helix Core's cells are wound with. It is a choice of its own: the colours above were picked for the
# two older looks, and a yellow "copper" chosen for those would turn the new reactor yellow.
WINDINGS = ("copper", "titanium")


def _winding(v) -> str:
    return v if v in WINDINGS else WINDINGS[0]


_reactor_cache: tuple = (None, {})


def _chosen_parts(cfg: dict) -> dict:
    return cfg.get("reactor_colors") or {}


def get_reactor_colors() -> dict:
    """Asked for up to 20 times a second by the orb and the hub, on the GUI
    thread: the file is only read again when it has changed."""
    global _reactor_cache
    try:
        st = CONFIG_FILE.stat()
        stamp = (str(CONFIG_FILE), st.st_mtime_ns, st.st_size)
    except OSError:
        stamp = object()                             # nothing to remember it by: worked out afresh each time
    if _reactor_cache[0] != stamp:
        cfg = load_api_keys()
        _reactor_cache = (stamp, {**_parse_reactor_colors(_chosen_parts(cfg)), "winding": _winding(cfg.get("helix_winding"))})
    return dict(_reactor_cache[1])


def _parse_reactor_colors(raw: dict) -> dict:
    out = dict(REACTOR_DEFAULTS)
    for k in REACTOR_PARTS:
        v = str(raw.get(k, "") or "").strip().lower()
        if len(v) == 7 and v[0] == "#" and v != _REACTOR_BEFORE[k]:
            out[k] = v
    return out


def save_reactor_colors(colors: dict) -> None:
    ensure_config_dir()
    data: dict = {}
    if CONFIG_FILE.exists():
        try:
            data = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        except Exception:
            data = {}
    data["reactor_colors"] = {k: colors[k] for k in REACTOR_PARTS if k in colors}
    data["reactor_parts_chosen"] = True
    data["helix_winding"] = _winding(colors.get("winding"))
    CONFIG_FILE.write_text(json.dumps(data, indent=4), encoding="utf-8")
