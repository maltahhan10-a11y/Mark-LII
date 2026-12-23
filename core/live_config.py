"""The realtime voice session: which model, which options, and how to talk to it.

Live models differ in what they accept. The 2.5 preview wanted a thinking
budget and typed turns through send_client_content; the current ones want a
thinking level, reject affective dialog, and take typed text and images on the
realtime channel. All of that lives here, so main.py connects, speaks and
listens the same way whichever model answers.

Order of preference comes from core/models.py ("live"). gemini-live-1 needs a
paid key, so a refusal moves on to the next name, and the one that worked is
remembered for the following launch.
"""
from __future__ import annotations

import json
import threading
from pathlib import Path

from core import models

STATE_PATH = Path(__file__).resolve().parent.parent / "config" / "live_model.json"

_lock = threading.Lock()
_skipped: set[str] = set()
_remembered: str | None = None


def bare(model: str) -> str:
    return str(model or "").removeprefix("models/")


def is_legacy(model: str) -> bool:
    """The 2.x previews: blocking tools, thinking budgets, client-content turns."""
    return bare(model).startswith(("gemini-2", "gemini-live-2"))


# ── choosing ────────────────────────────────────────────────────────────────

def _recall() -> str:
    global _remembered
    if _remembered is None:
        try:
            _remembered = str(json.loads(STATE_PATH.read_text(encoding="utf-8")).get("model") or "")
        except Exception:
            _remembered = ""
    return _remembered


def current() -> str:
    """The model to connect to now."""
    with _lock:
        names = [bare(m) for m in models.candidates("live")]
        left = [m for m in names if m not in _skipped]
        if not left:                       # all refused: start over, the plan may have changed
            _skipped.clear()
            left = names
        last = _recall()
        return last if last in left else left[0]


def worked(model: str) -> None:
    """Remember a model that connected, so the next launch goes straight to it."""
    global _remembered
    model = bare(model)
    if _recall() == model:
        return
    _remembered = model
    try:
        STATE_PATH.write_text(json.dumps({"model": model}), encoding="utf-8")
    except OSError:
        pass


def refuse(model: str) -> str | None:
    """`model` is not available to this key. Returns the next one, or None."""
    global _remembered
    with _lock:
        _skipped.add(bare(model))
        if _recall() == bare(model):
            _remembered = ""
        exhausted = all(bare(m) in _skipped for m in models.candidates("live"))
    return None if exhausted else current()


# ── shaping the config ──────────────────────────────────────────────────────

def api_version(model: str, enhanced: bool = True) -> str:
    return "v1alpha" if is_legacy(model) and enhanced else "v1beta"


def options(model: str, cfg: dict, enhanced: bool = True) -> dict:
    """The model-specific part of LiveConnectConfig, as keyword arguments."""
    from google.genai import types
    out: dict = {}
    if not enhanced:
        return out
    if is_legacy(model):
        out["enable_affective_dialog"] = True
        if cfg.get("live_proactive", False):
            out["proactivity"] = types.ProactivityConfig(proactive_audio=True)
        budget = int(cfg.get("live_thinking_budget", 0))
        if budget >= 0:
            out["thinking_config"] = types.ThinkingConfig(thinking_budget=budget)
        return out
    if bare(model) == "gemini-3.8-live":
        return out                          # no thinking knob on this one
    level = str(cfg.get("live_thinking_level") or "MINIMAL").upper()
    if level not in ("MINIMAL", "LOW", "MEDIUM", "HIGH"):
        level = "MINIMAL"
    out["thinking_config"] = types.ThinkingConfig(thinking_level=level)
    return out


def can_schedule(model: str, cfg: dict) -> bool:
    """May a tool response carry `scheduling`? Only in the fast mode."""
    return (not is_legacy(model)
            and str(cfg.get("live_thinking_level") or "MINIMAL").upper() == "MINIMAL")


# ── talking to it ───────────────────────────────────────────────────────────

async def send_text(session, model: str, text: str, image: bytes | None = None,
                    mime: str = "image/jpeg") -> None:
    """One typed turn, optionally with a picture, that expects an answer."""
    from google.genai import types
    if is_legacy(model):
        parts = [{"text": text}]
        if image:
            parts.insert(0, {"inline_data": {"mime_type": mime, "data": image}})
        await session.send_client_content(turns={"role": "user", "parts": parts}, turn_complete=True)
        return
    if image:
        await session.send_realtime_input(video=types.Blob(data=image, mime_type=mime))
    await session.send_realtime_input(text=text)


async def send_frame(session, jpeg: bytes) -> None:
    """A picture the model should see but not necessarily answer."""
    from google.genai import types
    await session.send_realtime_input(video=types.Blob(data=jpeg, mime_type="image/jpeg"))


# ── reading failures ────────────────────────────────────────────────────────

def classify(text: str) -> str:
    """What went wrong with a connection: key, quota, model, option, network, other."""
    low = str(text or "").lower()
    if "api key not valid" in low or "api_key_invalid" in low or "api key expired" in low:
        return "key"
    if "429" in low or "resource_exhausted" in low or "quota" in low or "rate limit" in low:
        return "quota"
    if any(t in low for t in ("not_found", "404", "is not found", "not supported for bidi",
                              "permission_denied", "403", "paid tier", "billing")):
        return "model"
    if any(t in low for t in ("invalid_argument", "1007", "unknown name", "unexpected keyword",
                              "affective", "proactiv", "thinking", "google_search")):
        return "option"
    if any(t in low for t in ("timeouterror", "timed out", "getaddrinfo", "cancellederror",
                              "connectionrefused", "oserror", "cannot connect", "name resolution",
                              "network is unreachable")):
        return "network"
    return "other"
