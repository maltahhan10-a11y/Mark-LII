"""HuggingFace access, from the same config file as every other key.

Public datasets on the Hub need a login even to read -- the API returned
401 here without one -- and the standard way to supply it is the HF_TOKEN
environment variable. Keeping it in config/api_keys.json (gitignored) beside
the Gemini keys means one place holds every credential, and `apply()` hands
it to the environment before any Hub call is made.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
CONFIG = BASE_DIR / "config" / "api_keys.json"


def token() -> str:
    try:
        return (json.loads(CONFIG.read_text(encoding="utf-8")).get("hf_token") or "").strip()
    except Exception:
        return ""


def apply() -> bool:
    """Export the token for the `datasets` / `huggingface_hub` libraries."""
    t = token()
    if t:
        os.environ.setdefault("HF_TOKEN", t)
        os.environ.setdefault("HUGGING_FACE_HUB_TOKEN", t)
    return bool(t)


def check() -> str:
    if not apply():
        return "no hf_token in config/api_keys.json"
    try:
        from huggingface_hub import whoami
        who = whoami(token=token())
        return f"logged in as {who.get('name') or who.get('fullname')}"
    except Exception as exc:
        return f"token rejected: {str(exc)[:80]}"


if __name__ == "__main__":
    print(check())
