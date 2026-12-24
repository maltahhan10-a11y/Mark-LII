"""Model and plugin access for pipelines, kept in one place so tests can swap them.

Every call goes through core.models (route fallbacks, bounded requests). The
helpers raise on failure; pipelines decide whether that is fatal or a
degraded stage.
"""
from __future__ import annotations

import importlib.util
import json
import re
import sys
from pathlib import Path

PLUGINS = Path(__file__).resolve().parent.parent.parent / "plugins"
CALL_LIMIT_S = 120.0          # a pipeline never waits longer than this on one model call


def bounded(fn, *args, limit: float = CALL_LIMIT_S, **kw):
    """Run fn on a daemon thread; raise TimeoutError if it outlives `limit`.

    The SDK's own timeout is generous (5 min) and a stalled connection can sit
    on it; a pipeline stage would then look "running" forever. The abandoned
    thread finishes or dies on its own; its result is discarded.
    """
    import threading
    box: dict = {}

    def work():
        try:
            box["v"] = fn(*args, **kw)
        except BaseException as exc:          # noqa: BLE001 -- re-raised below
            box["e"] = exc
    t = threading.Thread(target=work, daemon=True, name="pipeline-model-call")
    t.start()
    t.join(limit)
    if t.is_alive():
        raise TimeoutError(f"model call gave no answer within {int(limit)} s")
    if "e" in box:
        raise box["e"]
    return box.get("v")


def llm_text(prompt: str, task: str = "text", max_tokens: int | None = None) -> str:
    from core import models
    r = bounded(models.call, task, prompt, config_overrides={"max_output_tokens": max_tokens} if max_tokens else None)
    return (getattr(r, "text", "") or "").strip()


def llm_json(prompt: str, task: str = "fast", max_tokens: int | None = 3000) -> dict:
    from core import models
    cfg = {"response_mime_type": "application/json"}
    if max_tokens:
        cfg["max_output_tokens"] = max_tokens
    r = bounded(models.call, task, prompt, config_overrides=cfg)
    txt = (getattr(r, "text", "") or "").strip()
    m = re.search(r"\{.*\}|\[.*\]", txt, re.S)
    return json.loads(m.group(0) if m else txt)


def image_bytes(prompt: str) -> bytes:
    """One generated image as PNG/JPEG bytes. Raises with the real reason."""
    import base64
    from core import models
    r = bounded(models.call, "image", prompt, config_overrides={"response_modalities": ["IMAGE", "TEXT"]}, limit=180)
    for cand in getattr(r, "candidates", None) or []:
        for part in getattr(getattr(cand, "content", None), "parts", None) or []:
            inline = getattr(part, "inline_data", None)
            if inline is not None and getattr(inline, "data", None):
                data = inline.data
                return base64.b64decode(data) if isinstance(data, str) else bytes(data)
    raise RuntimeError("the image model answered without a picture")


def plugin(name: str):
    """Load plugins/<name>.py once (same module object the plugin loader uses)."""
    mod = sys.modules.get(f"plugins.{name}")
    if mod is None:
        spec = importlib.util.spec_from_file_location(f"plugins.{name}", PLUGINS / f"{name}.py")
        mod = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = mod
        spec.loader.exec_module(mod)
    return mod


def studio():
    return plugin("_studio")
