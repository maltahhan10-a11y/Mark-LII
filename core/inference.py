"""Provider-independent inference layer (Phase 6).

One interface over every model backend, one queue in front of the shared
local model, and one switch — Local Only Mode — that makes cloud fallback
impossible rather than merely unlikely.

Providers
    lmstudio  OpenAI-compatible server (LM Studio default, GGUF models)
    ollama    Ollama native API (delegates to core.llm_client)
    mlx       In-process MLX router adapters (brain/) — classification only
    gemini    Cloud via core.models (task-routed candidate chains)

Every provider implements: healthy(), models(), complete(), stream().
complete() returns an InferenceResult{content, tool_calls, provider, model,
latency_ms}. Cancellation is a threading.Event checked before the request
and between streamed chunks; timeouts are enforced by the HTTP layer and,
for the shared local model, by the queue semaphore.

Routing (route_for):
    local_only=True   -> local provider only; tasks a local model cannot do
                         (e.g. vision on the text-only Qwen3-8B) raise
                         LocalOnlyError instead of silently calling cloud.
    prefer_local      -> local first for text/fast/code, cloud on failure.
    otherwise         -> cloud (existing behaviour, unchanged).

Config (config/api_keys.json, all optional):
    "local_only": false,
    "inference": {"lmstudio_url": "http://localhost:1234",
                  "lmstudio_model": "qwen3-8b-q4_k_m",
                  "prefer_local": true,
                  "parallel": 1,
                  "context_tokens": 8192}
Legacy keys llm_provider/llm_url/llm_model are honoured as fallbacks.
"""
from __future__ import annotations

import json
import os
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterator, Optional

BASE_DIR = Path(__file__).resolve().parent.parent
CONFIG_PATH = BASE_DIR / "config" / "api_keys.json"

LOCAL_TASKS = frozenset({"text", "fast", "code", "chat", "summary", "write",
                         "coding", "classify", "route", "intent"})
HEAVY_TASKS = frozenset({"heavy", "reasoning", "deep-reasoning", "code-heavy"})
_LMS_BIN = Path.home() / ".lmstudio" / "bin" / "lms"
VISION_TASKS = frozenset({"vision", "screen", "screenshot", "see", "image", "ocr"})


class InferenceUnavailable(RuntimeError):
    """A provider is unreachable or the requested model is not loaded."""


class LocalOnlyError(RuntimeError):
    """Local Only Mode is on and the task cannot be completed locally."""


class Cancelled(RuntimeError):
    """The caller cancelled (cancel_event set) before/during inference."""


@dataclass
class InferenceResult:
    content: str = ""
    tool_calls: list = field(default_factory=list)   # [{name, arguments}]
    provider: str = ""
    model: str = ""
    latency_ms: float = 0.0
    usage: dict = field(default_factory=dict)


def _config() -> dict:
    try:
        from core import models
        return models.config()
    except Exception:
        try:
            return json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        except Exception:
            return {}


def inference_cfg() -> dict:
    cfg = _config()
    out = dict(cfg.get("inference") or {})
    out.setdefault("lmstudio_url", cfg.get("llm_url") or "http://localhost:1234")
    out.setdefault("lmstudio_model", cfg.get("llm_model") or "qwen3-8b")
    out.setdefault("prefer_local", bool(cfg.get("local_first", False)))
    out.setdefault("heavy_model", "qwen3-14b")
    out.setdefault("parallel", 1)
    out.setdefault("context_tokens", 8192)
    return out


def local_only() -> bool:
    return bool(_config().get("local_only", False))


def set_local_only(on: bool) -> bool:
    """Persist Local Only Mode. Preserves every other config key."""
    cfg = _config()
    cfg["local_only"] = bool(on)
    CONFIG_PATH.write_text(json.dumps(cfg, indent=4), encoding="utf-8")
    try:
        from core import models
        models.invalidate()
    except Exception:
        pass
    return local_only()


def _check_cancel(ev: Optional[threading.Event]) -> None:
    if ev is not None and ev.is_set():
        raise Cancelled("inference cancelled by caller")


def _normalise_messages(messages) -> list[dict]:
    """str / [str] / genai Content (text parts only) -> chat messages."""
    if isinstance(messages, str):
        return [{"role": "user", "content": messages}]
    out = []
    for m in messages or []:
        if isinstance(m, dict):
            out.append({"role": m.get("role", "user"),
                        "content": str(m.get("content") or "")})
        elif isinstance(m, str):
            out.append({"role": "user", "content": m})
        else:  # genai Content-like
            bits = []
            for p in getattr(m, "parts", None) or []:
                if getattr(p, "text", None):
                    bits.append(p.text)
                elif getattr(p, "function_call", None) or getattr(p, "function_response", None):
                    raise InferenceUnavailable(
                        "tool-call history is not portable to a local provider yet")
                elif getattr(p, "inline_data", None):
                    raise LocalOnlyError(
                        "image input cannot be served by the local text model")
            role = getattr(m, "role", "user") or "user"
            out.append({"role": "model" if role == "model" else "user",
                        "content": "\n".join(bits)})
    return [m for m in out if m["content"]]


class Provider:
    name = "base"
    supports_tools = False
    supports_vision = False

    def healthy(self, timeout: float = 3.0) -> bool:
        return False

    def models(self, timeout: float = 3.0) -> list[str]:
        return []

    def complete(self, messages, tools=None, timeout: float = 120.0,
                 max_tokens: int = 600, cancel_event=None) -> InferenceResult:
        raise NotImplementedError

    def stream(self, messages, tools=None, timeout: float = 120.0,
               max_tokens: int = 600, cancel_event=None) -> Iterator[dict]:
        raise NotImplementedError
        yield {}  # pragma: no cover


class LMStudioProvider(Provider):
    """OpenAI-compatible endpoint (LM Studio / llama.cpp / LocalAI / vLLM)."""
    name = "lmstudio"
    supports_tools = True

    def __init__(self, url: str = "", model: str = ""):
        cfg = inference_cfg()
        self.url = (url or cfg["lmstudio_url"]).rstrip("/")
        self.model = model or cfg["lmstudio_model"]

    def healthy(self, timeout: float = 3.0) -> bool:
        # 5 s TTL cache: diversion checks health per call without doubling
        # every request when the server is up (localhost GET is ~1 ms).
        now = time.monotonic()
        if now - getattr(self, "_health_at", 0.0) < 5.0:
            return bool(getattr(self, "_health_ok", False))
        import requests
        try:
            ok = requests.get(f"{self.url}/v1/models", timeout=timeout).status_code == 200
        except Exception:
            ok = False
        self._health_at, self._health_ok = now, ok
        return ok

    def models(self, timeout: float = 3.0) -> list[str]:
        import requests
        try:
            resp = requests.get(f"{self.url}/v1/models", timeout=timeout)
            resp.raise_for_status()
            return [m.get("id", "") for m in resp.json().get("data", []) if m.get("id")]
        except Exception:
            return []

    def _payload(self, messages, tools, max_tokens, stream=False):
        msgs = _normalise_messages(messages)
        # Qwen3 thinking models burn the whole token budget in
        # reasoning_content and return empty content (measured 2026-12-06:
        # 300/300 tokens were reasoning). LM Studio ignores
        # chat_template_kwargs, but the template honours a trailing
        # /no_think control token — verified live. Apply to qwen3 only.
        if "qwen3" in self.model.lower():
            for m in reversed(msgs):
                if m["role"] == "user":
                    if "/no_think" not in m["content"]:
                        m["content"] += " /no_think"
                    break
        p: dict = {"model": self.model, "messages": msgs,
                   "stream": stream, "max_tokens": max_tokens}
        if tools:
            p["tools"] = tools
            p["tool_choice"] = "auto"
        return p

    @staticmethod
    def _tool_calls(msg: dict) -> list:
        out = []
        for t in msg.get("tool_calls") or []:
            fn = t.get("function") or {}
            args = fn.get("arguments") or {}
            if isinstance(args, str):
                try:
                    args = json.loads(args)
                except Exception:
                    args = {"_raw": args}
            out.append({"id": t.get("id", ""), "name": fn.get("name", ""),
                        "arguments": args})
        return out

    def complete(self, messages, tools=None, timeout=120.0, max_tokens=600,
                 cancel_event=None) -> InferenceResult:
        _check_cancel(cancel_event)
        import requests
        t0 = time.perf_counter()
        try:
            resp = requests.post(f"{self.url}/v1/chat/completions",
                                 json=self._payload(messages, tools, max_tokens),
                                 timeout=timeout)
            resp.raise_for_status()
        except Exception as e:
            raise InferenceUnavailable(
                f"LM Studio at {self.url} unreachable or '{self.model}' not loaded: {e}") from e
        data = resp.json()
        msg = (data.get("choices") or [{}])[0].get("message", {})
        return InferenceResult(content=(msg.get("content") or "").strip(),
                               tool_calls=self._tool_calls(msg), provider=self.name,
                               model=self.model,
                               latency_ms=(time.perf_counter() - t0) * 1000,
                               usage=data.get("usage") or {})

    def stream(self, messages, tools=None, timeout=120.0, max_tokens=600,
               cancel_event=None) -> Iterator[dict]:
        _check_cancel(cancel_event)
        import requests
        t0 = time.perf_counter()
        full, frags = "", {}
        try:
            with requests.post(f"{self.url}/v1/chat/completions",
                               json=self._payload(messages, tools, max_tokens, stream=True),
                               timeout=timeout, stream=True) as resp:
                resp.raise_for_status()
                for raw in resp.iter_lines():
                    _check_cancel(cancel_event)
                    if not raw:
                        continue
                    line = raw.decode("utf-8", "replace") if isinstance(raw, bytes) else raw
                    if not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        break
                    try:
                        chunk = json.loads(data)
                    except json.JSONDecodeError:
                        continue
                    delta = (chunk.get("choices") or [{}])[0].get("delta", {})
                    text = delta.get("content") or ""
                    full += text
                    if text:
                        yield {"type": "token", "text": text}
                    for tc in delta.get("tool_calls") or []:
                        i = tc.get("index", 0)
                        f = frags.setdefault(i, {"id": "", "name": "", "arguments": ""})
                        f["id"] = f["id"] or tc.get("id", "")
                        fn = tc.get("function") or {}
                        f["name"] += fn.get("name") or ""
                        f["arguments"] += fn.get("arguments") or ""
        except Cancelled:
            raise
        except Exception as e:
            raise InferenceUnavailable(f"LM Studio stream failed: {e}") from e
        calls = []
        for i in sorted(frags):
            f = frags[i]
            try:
                args = json.loads(f["arguments"])
            except Exception:
                args = {"_raw": f["arguments"]}
            calls.append({"id": f["id"], "name": f["name"], "arguments": args})
        yield {"type": "done", "content": full.strip(), "tool_calls": calls,
               "provider": self.name, "model": self.model,
               "latency_ms": (time.perf_counter() - t0) * 1000}


class OllamaProvider(Provider):
    name = "ollama"
    supports_tools = True

    def healthy(self, timeout: float = 3.0) -> bool:
        from core import llm_client
        return llm_client.ensure_ollama_running(timeout=int(timeout))

    def models(self, timeout: float = 3.0) -> list[str]:
        try:
            from core import llm_client
            url, _ = llm_client.get_llm_settings()
            import requests
            r = requests.get(f"{url}/api/tags", timeout=timeout)
            return [m.get("name", "") for m in r.json().get("models", [])]
        except Exception:
            return []

    def complete(self, messages, tools=None, timeout=120.0, max_tokens=600,
                 cancel_event=None) -> InferenceResult:
        _check_cancel(cancel_event)
        from core import llm_client
        t0 = time.perf_counter()
        msgs = _normalise_messages(messages)
        r = llm_client.call_llm(msgs, tools=tools, timeout=int(timeout))
        calls = [{"name": (t.get("function") or {}).get("name", ""),
                  "arguments": (t.get("function") or {}).get("arguments", {})}
                 for t in r.get("tool_calls") or []]
        return InferenceResult(content=r.get("content", ""), tool_calls=calls,
                               provider=self.name, model=llm_client.get_llm_settings()[1],
                               latency_ms=(time.perf_counter() - t0) * 1000)

    def stream(self, messages, tools=None, timeout=120.0, max_tokens=600,
               cancel_event=None) -> Iterator[dict]:
        _check_cancel(cancel_event)
        from core import llm_client
        for ev in llm_client.call_llm_stream(_normalise_messages(messages),
                                             tools=tools, timeout=int(timeout)):
            _check_cancel(cancel_event)
            yield ev


class MLXRouterProvider(Provider):
    """Trained tool router (brain/). Classification only — no generation.

    complete() raises InferenceUnavailable so routing falls through to a
    generation provider; route_text() is the real capability here.
    """
    name = "mlx"
    supports_tools = False

    def healthy(self, timeout: float = 3.0) -> bool:
        try:
            from brain.local_brain import get
            return get().load()
        except Exception:
            return False

    def models(self, timeout: float = 3.0) -> list[str]:
        return ["qwen3-4b-router"] if self.healthy(timeout) else []

    def route_text(self, text: str, safe_only: bool = True) -> Optional[dict]:
        from brain.local_brain import get
        return get().route(text, safe_only=safe_only)

    def complete(self, messages, tools=None, timeout=120.0, max_tokens=600,
                 cancel_event=None) -> InferenceResult:
        raise InferenceUnavailable(
            "the MLX router classifies tool calls; it does not generate text")


class GeminiProvider(Provider):
    name = "gemini"

    def healthy(self, timeout: float = 3.0) -> bool:
        from core import models
        return bool(models.api_keys())

    def models(self, timeout: float = 3.0) -> list[str]:
        from core import models
        return list(models.candidates("text"))

    def complete(self, messages, tools=None, timeout=120.0, max_tokens=600,
                 cancel_event=None) -> InferenceResult:
        _check_cancel(cancel_event)
        if local_only():
            raise LocalOnlyError("Local Only Mode: cloud inference is disabled")
        from core import models
        t0 = time.perf_counter()
        msgs = _normalise_messages(messages)
        prompt = "\n".join(f"{m['role']}: {m['content']}" for m in msgs)
        r = models.call("text", prompt, config_overrides={"max_output_tokens": max_tokens})
        return InferenceResult(content=(getattr(r, "text", "") or "").strip(),
                               provider=self.name, model=models.for_task("text"),
                               latency_ms=(time.perf_counter() - t0) * 1000)

    def stream(self, messages, tools=None, timeout=120.0, max_tokens=600,
               cancel_event=None) -> Iterator[dict]:
        r = self.complete(messages, tools=tools, timeout=timeout,
                          max_tokens=max_tokens, cancel_event=cancel_event)
        yield {"type": "token", "text": r.content}
        yield {"type": "done", "content": r.content, "tool_calls": r.tool_calls,
               "provider": self.name, "model": r.model, "latency_ms": r.latency_ms}


_PROVIDERS: dict[str, Provider] = {}
_PROVIDERS_LOCK = threading.Lock()


def provider(name: str) -> Provider:
    with _PROVIDERS_LOCK:
        p = _PROVIDERS.get(name)
        if p is None:
            if name == "lmstudio-heavy":
                p = LMStudioProvider(model=inference_cfg()["heavy_model"])
                p.name = "lmstudio-heavy"
            else:
                p = {"lmstudio": LMStudioProvider, "ollama": OllamaProvider,
                     "mlx": MLXRouterProvider, "gemini": GeminiProvider}[name]()
            _PROVIDERS[name] = p
        return p


def route_for(task: str) -> str:
    """Provider name for a task under current config. Pure; no I/O."""
    t = (task or "text").strip().lower()
    if local_only():
        if t in VISION_TASKS:
            raise LocalOnlyError(
                f"vision task '{task}' cannot be completed locally: no local "
                "vision model is configured (Qwen3-8B is text-only)")
        return "lmstudio-heavy" if t in HEAVY_TASKS else "lmstudio"
    if inference_cfg().get("prefer_local"):
        if t in HEAVY_TASKS:
            return "lmstudio-heavy"
        if t in LOCAL_TASKS:
            return "lmstudio"
    return "gemini"


class InferenceService:
    """Shared, resource-aware front door to the local model.

    Local generation is serialised through a semaphore (parallel=1 by
    default): N agents queue against ONE loaded model instead of each
    loading a copy. Cloud calls are not queued. Stats/state are readable
    for the command center (Phase 4) without exposing chain-of-thought.
    """

    def __init__(self, parallel: Optional[int] = None):
        n = parallel or int(inference_cfg().get("parallel", 1))
        self._sem = threading.BoundedSemaphore(max(1, n))
        self._swap_runner = None  # injectable for tests; defaults to subprocess.run
        self._lock = threading.Lock()
        self.state = {"active_provider": "", "active_model": "", "active": 0,
                      "queued": 0, "requests": 0, "errors": 0,
                      "last_latency_ms": 0.0, "local_only": local_only()}

    def ensure_heavy_loaded(self) -> None:
        """Swap the resident LM Studio model to the heavy one (one at a time).

        8B (4.68 GiB) + 14B (8.38 GiB) + OS/app cannot co-reside in 16 GB,
        so a heavy request unloads the primary first. Uses the `lms` CLI;
        failures raise InferenceUnavailable with the manual commands.
        """
        import subprocess
        cfg = inference_cfg()
        runner = self._swap_runner or subprocess.run
        lms = str(_LMS_BIN)
        try:
            runner([lms, "unload", cfg["lmstudio_model"]],
                   capture_output=True, timeout=120)
            r = runner([lms, "load", cfg["heavy_model"], "-c",
                        str(cfg["context_tokens"]), "--parallel", "1",
                        "--gpu", "max"], capture_output=True, timeout=600)
            if getattr(r, "returncode", 0) != 0:
                raise RuntimeError(f"lms load failed rc={r.returncode}")
        except Exception as e:
            raise InferenceUnavailable(
                f"could not load heavy model '{cfg['heavy_model']}' automatically "
                f"({e}); run manually: {lms} unload {cfg['lmstudio_model']} && "
                f"{lms} load {cfg['heavy_model']} -c {cfg['context_tokens']}") from e

    def _begin(self, p: Provider, local: bool):
        if local:
            with self._lock:
                self.state["queued"] += 1
            self._sem.acquire()
            with self._lock:
                self.state["queued"] -= 1
        with self._lock:
            self.state["active"] += 1
            self.state["active_provider"] = p.name
            self.state["active_model"] = getattr(p, "model", "") or p.name
            self.state["requests"] += 1
            self.state["local_only"] = local_only()

    def _end(self, p: Provider, local: bool, result: Optional[InferenceResult], failed: bool):
        with self._lock:
            self.state["active"] = max(0, self.state["active"] - 1)
            if failed:
                self.state["errors"] += 1
            if result is not None:
                self.state["last_latency_ms"] = round(result.latency_ms, 1)
            if self.state["active"] == 0:
                self.state["active_provider"] = ""
                self.state["active_model"] = ""
        if local:
            self._sem.release()

    def complete(self, task: str, messages, tools=None, timeout: float = 120.0,
                 max_tokens: int = 600, cancel_event=None) -> InferenceResult:
        name = route_for(task)
        if name == "lmstudio-heavy":
            self.ensure_heavy_loaded()
        p = provider(name)
        local = name in ("lmstudio", "lmstudio-heavy", "ollama", "mlx")
        self._begin(p, local)
        try:
            r = p.complete(messages, tools=tools, timeout=timeout,
                           max_tokens=max_tokens, cancel_event=cancel_event)
        except BaseException:
            self._end(p, local, None, failed=True)
            raise
        self._end(p, local, r, failed=False)
        return r

    def status(self) -> dict:
        cfg = inference_cfg()
        out = dict(self.state)
        out["local_only"] = local_only()
        out["lmstudio"] = {"url": cfg["lmstudio_url"], "model": cfg["lmstudio_model"],
                           "healthy": provider("lmstudio").healthy(),
                           "models": provider("lmstudio").models()}
        out["ollama_healthy"] = provider("ollama").healthy()
        out["context_tokens"] = cfg["context_tokens"]
        return out


SERVICE = InferenceService()


def _has_tool_history(contents) -> bool:
    if isinstance(contents, (str, dict)):
        return False
    for m in contents or []:
        if isinstance(m, dict):
            continue
        for part in getattr(m, "parts", None) or []:
            if getattr(part, "function_call", None) or getattr(part, "function_response", None):
                return True
            if getattr(part, "inline_data", None):
                return True
    return False


def should_use_local(task: str, contents) -> bool:
    """True when core.models.call should divert to the local provider.

    Only plain-text contents divert: tool-call history and images stay on
    the cloud path (their part types/signatures are Gemini-specific).
    Vision tasks never divert to the text-only local model.
    """
    t = (task or "").strip().lower()
    if t in VISION_TASKS or _has_tool_history(contents):
        return False
    if os.environ.get("MARKLII_NO_LOCAL") == "1":
        return False  # hermetic tests / emergency kill-switch
    if route_for(t) != "lmstudio":
        return False
    # Health-gated: server down -> caller keeps the cloud path instead of
    # paying a connection failure inside the request.
    return provider("lmstudio").healthy()


class _FakeResponse:
    """Minimal genai-response stand-in: .text + .candidates[0].content.parts."""

    def __init__(self, text: str):
        self.text = text
        part = type("P", (), {"text": text, "function_call": None})()
        content = type("C", (), {"parts": [part], "role": "model"})()
        cand = type("Cand", (), {"content": content})()
        self.candidates = [cand]


def local_response(task: str, contents, config_overrides: Optional[dict] = None):
    """Run a plain-text task locally; return a genai-shaped response.

    Raises InferenceUnavailable/LocalOnlyError for the caller to handle.
    """
    cfg = dict(config_overrides or {})
    msgs = _normalise_messages(contents)
    if cfg.get("response_mime_type") == "application/json":
        msgs = [{"role": "system",
                 "content": "Reply with a single valid JSON object only. No prose, no code fences."}] + msgs
    max_tokens = int(cfg.get("max_output_tokens") or 600)
    p = provider("lmstudio")
    local = True
    SERVICE._begin(p, local)
    try:
        r = p.complete(msgs, timeout=180.0, max_tokens=max_tokens)
    except BaseException:
        SERVICE._end(p, local, None, failed=True)
        raise
    SERVICE._end(p, local, r, failed=False)
    return _FakeResponse(r.content)
