"""core/pet_bridge.py -- lets the pet panel (Qt thread pool) run JARVIS's tools.

main.JarvisLive owns the tool executor (`_execute_tool`, async, on its event
loop). The panel lives in ui.py and must not import main.py (it runs as
__main__; importing "main" would execute the whole module a second time). So
JarvisLive registers itself here once with install(), and the panel's worker
threads call declarations() / execute() from any thread.

Pet mode keeps the voice session silent, so tools that answer by *speaking*
(screen_process opens its own audio session) are swapped for look_at_screen,
which returns text to the agent instead.
"""
from __future__ import annotations

import asyncio
import sys
import time

_live = None

# Not offered to the panel's agent: they speak aloud, end the session, or only
# make sense for the voice loop.
HIDDEN = {"screen_process", "close_camera", "shutdown_jarvis", "voice_lock", "face_id", "gesture_learn", "my_gestures",
          "guardian", "save_memory", "sleep_mode", "reconfigure", "make_call", "self_dev", "improvise"}

LOOK_DECL = {
    "name": "look_at_screen",
    "description": ("Take a fresh screenshot of the user's main display (JARVIS's own windows hidden) and get a "
                    "precise description of what is on it, focused on `question`. Use it to find things before "
                    "acting and to verify that an action worked."),
    "parameters": {"type": "OBJECT", "properties": {
        "question": {"type": "STRING", "description": "What to look for or check on the screen."}},
        "required": ["question"]},
}


def install(live) -> None:
    global _live
    _live = live


def available() -> bool:
    return _live is not None and getattr(_live, "_loop", None) is not None


def declarations() -> list[dict]:
    if _live is None:
        return [LOOK_DECL]
    mod = sys.modules.get(type(_live).__module__)
    decls = list(getattr(mod, "TOOL_DECLARATIONS", []) or [])
    try:
        decls += _live._plugin_registry.get_tool_declarations()
    except Exception:
        pass
    seen, out = set(), []
    for d in decls:
        n = d.get("name")
        if n and n not in HIDDEN and n not in seen:
            seen.add(n)
            out.append(d)
    return out + [LOOK_DECL]


def look_at_screen(question: str) -> str:
    from core import models
    from core.pet_agent import attach_screen
    from google.genai import types as gt
    shot = attach_screen()
    r = models.call("vision", [gt.Content(role="user", parts=[
        gt.Part.from_bytes(data=shot.data, mime_type=shot.mime),
        gt.Part(text=("Describe exactly what is on this screenshot that matters for: "
                      f"{question or 'what is on screen'}. Name visible apps, windows, buttons, text and their "
                      "rough positions. Be factual and brief; say if something is not visible."))])])
    return (getattr(r, "text", "") or "").strip() or "The screenshot could not be described."


def execute(name: str, args: dict, timeout: float = 180.0) -> str:
    """Run one tool through the live session's executor. Any thread. Raises on failure."""
    if name == "look_at_screen":
        return look_at_screen(str(args.get("question") or ""))
    live = _live
    if live is None or getattr(live, "_loop", None) is None:
        raise RuntimeError("JARVIS's tool runner is not up yet.")

    class _FC:
        pass
    fc = _FC()
    fc.id = f"pet-{int(time.time() * 1000)}"
    fc.name = name
    fc.args = dict(args or {})
    try:
        live.ui.task_started(name, fc.args, call_id=fc.id)
    except Exception:
        pass
    fut = asyncio.run_coroutine_threadsafe(live._execute_tool(fc), live._loop)
    try:
        fr = fut.result(timeout)
    except TimeoutError:
        fut.cancel()
        raise RuntimeError(f"{name} took longer than {int(timeout)} s and was stopped.")
    try:
        live._report_done(name, fr, fc.id)
    except Exception:
        pass
    resp = getattr(fr, "response", None) or {}
    out = str(resp.get("result", resp) if isinstance(resp, dict) else resp)
    if out.startswith(("Unknown tool", f"Tool '{name}' failed")):
        raise RuntimeError(out)                 # a failure the panel should show as one
    return out
