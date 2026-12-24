# config/__init__.py
import json, os, platform
from pathlib import Path

_CONFIG_PATH = Path(__file__).parent / "api_keys.json"

def _platform_os() -> str:
    """Auto-detect OS when config file is absent."""
    return {"Windows": "windows", "Darwin": "mac", "Linux": "linux"}.get(
        platform.system(), "linux"
    )

def get_config() -> dict:
    try:
        with open(_CONFIG_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}

def get_os() -> str:
    """Returns: 'windows' | 'mac' | 'linux'

    The machine itself decides. The config's `os_system` used to win, so a
    config copied over from a Mac made a PC run AppleScript."""
    return _platform_os()

def is_windows() -> bool: return get_os() == "windows"
def is_mac()     -> bool: return get_os() == "mac"
def is_linux()   -> bool: return get_os() == "linux"

# How this machine and its "it's you" prompt are called in what the user reads.
MACHINE = "PC" if is_windows() else "Mac"
OWNER_CHECK = "Windows Hello" if is_windows() else "Touch ID"


def for_this_machine(text: str) -> str:
    """Wording written for a Mac, as it should read here."""
    if not is_windows():
        return text
    import re
    text = text.replace("Touch ID", OWNER_CHECK).replace("the macOS Keychain", "the Credential Manager").replace("Keychain", "Credential Manager")
    return re.sub(r"\bM(?:ac|AC)\b", "PC", text.replace("macOS", "Windows"))
