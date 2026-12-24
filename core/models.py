"""Task-routed model selection, cached config, and pooled Gemini clients.

Before this module every call site picked its own model by hand, so the same
string ("gemini-flash-latest") appeared in a dozen files and a model swap meant
a dozen edits. Worse, the choice was uniform: a one-line "is this a click or a
scroll?" classification paid for the same model that writes a 600-line Blender
script.

`for_task()` is the single place that decision now lives. Each task maps to an
*ordered* tuple of candidates rather than one name, because Gemini model ids
come and go — a 404 on the first should fall through to the next instead of
failing the user's request. `call()` does that walk for you.

Everything is overridable from config/api_keys.json without touching code:

    "models": {
        "code":  "gemini-helium",
        "image": ["gemini-nano-banana-3", "gemini-3-pro-image"]
    }

A string or a list both work; a list is treated as the candidate order.
"""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
CONFIG_PATH = BASE_DIR / "config" / "api_keys.json"


# ── the registry ────────────────────────────────────────────────────────────
# Ordered by preference. A model the key cannot use is tried once and then
# skipped (see _dead below), so a paid-only name in front is cheap.
_REGISTRY: dict[str, tuple[str, ...]] = {
    # Conversation, summaries, rewriting: the default for anything textual.
    "text":   ("gemini-helium", "gemini-3.6-flash", "gemini-flash-latest", "gemini-flash-lite-latest"),

    # Writing and repairing code: Blender build scripts, dev_agent, code_helper.
    # A long chain on purpose. Writing a build script is the one task with no
    # graceful degradation, so if every candidate 503s the user gets nothing.
    # neon is the stronger model but needs a paid key; without one it answers
    # 403/404 once, is remembered as unavailable, and costs nothing after that.
    "code":   ("gemini-4-neon", "gemini-helium", "gemini-4-hydrogen",
               "gemini-3.6-flash", "gemini-flash-latest", "gemini-flash-lite-latest"),

    # Text -> picture, through generate_content; the picture comes back as an
    # inline_data part. Imagen is absent because it has been shut down.
    "image":  ("gemini-nano-banana-3", "gemini-nano-banana-2.1", "gemini-3-pro-image",
               "gemini-3.1-flash-lite-image"),

    # Looking at pixels: screenshots, renders, camera frames, PDFs.
    "vision": ("gemini-helium", "gemini-3.6-flash", "gemini-3.5-flash-lite", "gemini-flash-latest", "gemini-flash-lite-latest"),

    # Driving the computer. `operate` takes the ordinary step and has to be
    # quick; `operate_hard` is what the screen agent moves to when it is stuck.
    "operate":      ("gemini-3.5-flash-lite", "gemini-helium", "gemini-3.6-flash", "gemini-flash-latest"),
    "operate_hard": ("gemini-4-neon", "gemini-helium", "gemini-3.6-flash", "gemini-flash-latest"),

    # Short, high-volume, low-stakes classification: "is this a click or a
    # scroll?". The lite model answers these correctly and fast.
    "fast":   ("gemini-3.5-flash-lite", "gemini-3.1-flash-lite", "gemini-flash-lite-latest", "gemini-helium"),

    # Grounded web answers.
    "search": ("gemini-helium", "gemini-3.6-flash", "gemini-flash-latest", "gemini-flash-lite-latest"),

    # The realtime voice session. Not used through call(): main.py connects to
    # these in order and keeps the first one the key is allowed to use.
    # gemini-live-1 needs a paid key, gemini-4-live also works on the free
    # tier, and the 2.5 preview is retired on 2027-03-31.
    "live":   ("gemini-live-1", "gemini-4-live", "gemini-3.8-live",
               "gemini-2.5-flash-native-audio-preview-12-2025"),
}

# The thinking levels each family accepts. Asking for one it does not know is
# a 400, so shape() rounds up to the nearest level that exists.
_LEVELS = ("MINIMAL", "LOW", "MEDIUM", "HIGH", "XHIGH")
_LOWEST_LEVEL = (("gemini-4-", "LOW"),)


def thinking(model: str, level: str) -> dict | None:
    """The `thinking_config` for `model` at (about) `level`, or None to omit it.

    Current models take a level, the 2.5 family took a token budget.
    """
    name = str(model or "").removeprefix("models/")
    level = str(level or "").upper()
    if level not in _LEVELS:
        return None
    if name.startswith(("gemini-2.", "gemini-1.")):
        return {"thinking_budget": 0} if level == "MINIMAL" and "pro" not in name else None
    for prefix, lowest in _LOWEST_LEVEL:
        if name.startswith(prefix) and _LEVELS.index(level) < _LEVELS.index(lowest):
            level = lowest
    if level == "XHIGH" and name.startswith(("gemini-3", "gemini-4-carbon")):
        level = "HIGH"
    return {"thinking_level": level}

DEFAULT_TASK = "text"

def _safe_local_only() -> bool:
    try:
        from core import inference
        return inference.local_only()
    except Exception:
        return False


# Aliases, so a caller can say what it is doing rather than look up a key.
_ALIASES = {
    "chat": "text", "summary": "text", "summarize": "text", "write": "text",
    "coding": "code", "script": "code", "build": "code", "fix": "code",
    "picture": "image", "img": "image", "render": "image", "draw": "image",
    "see": "vision", "screen": "vision", "screenshot": "vision", "ocr": "vision",
    "classify": "fast", "route": "fast", "intent": "fast", "cheap": "fast",
    "web": "search", "grounded": "search",
    "voice": "live", "audio": "live", "realtime": "live",
}


# ── cached config ───────────────────────────────────────────────────────────
# api_keys.json was being opened and parsed on every API key lookup and every
# model lookup — 52 call sites across the project, several of them per request.
# The file changes only when the user edits settings, so cache on mtime: a
# stat() is roughly two orders of magnitude cheaper than an open+parse, and an
# edit is still picked up on the next call with no restart.
_cfg_cache: dict = {}
_cfg_stamp: tuple[float, int] | None = None
_cfg_lock = threading.Lock()


def config(force: bool = False) -> dict:
    """config/api_keys.json, reparsed only when the file actually changes."""
    global _cfg_cache, _cfg_stamp
    try:
        st = CONFIG_PATH.stat()
        stamp = (st.st_mtime, st.st_size)
    except OSError:
        return _cfg_cache

    if not force and stamp == _cfg_stamp and _cfg_cache:
        return _cfg_cache

    with _cfg_lock:
        try:
            _cfg_cache = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
            _cfg_stamp = stamp
        except Exception:
            pass          # keep whatever we had; a half-written file is transient
    return _cfg_cache


def invalidate() -> None:
    """Force the next config() to re-read. Call after writing the file."""
    global _cfg_stamp
    _cfg_stamp = None


# ── task -> model ───────────────────────────────────────────────────────────

def _normalise(task: str) -> str:
    key = (task or "").strip().lower().replace("-", "_").replace(" ", "_")
    key = _ALIASES.get(key, key)
    return key if key in _REGISTRY else DEFAULT_TASK


def candidates(task: str) -> tuple[str, ...]:
    """Every model to try for `task`, best first. Config overrides win."""
    key = _normalise(task)
    override = (config().get("models") or {}).get(key)
    if isinstance(override, str) and override.strip():
        # Keep the built-ins behind the override so a stale pin still degrades
        # to something that works instead of failing outright.
        rest = tuple(m for m in _REGISTRY[key] if m != override.strip())
        return (override.strip(),) + rest
    if isinstance(override, (list, tuple)):
        picked = tuple(str(m).strip() for m in override if str(m).strip())
        if picked:
            return picked
    return _REGISTRY[key]


def for_task(task: str = DEFAULT_TASK) -> str:
    """The single best model id for `task` — what most call sites want."""
    return candidates(task)[0]


# ── pooled clients ──────────────────────────────────────────────────────────
# genai.Client() builds an HTTP session and reads credentials. Constructing one
# per request threw away connection reuse and added a TLS handshake to every
# call; keying a cache on the API key gives all of it back.
_clients: dict[str, object] = {}
_client_lock = threading.Lock()


def api_keys() -> list[str]:
    """Every configured Gemini key: the primary, then the fallbacks.

    The fallbacks exist because a free-tier key exhausts per-model, not per
    account -- an image request can 429 while text still works fine on the
    same key. call() walks them so a spent quota degrades to the next key
    instead of failing the user's request.
    """
    cfg = config()
    keys = [cfg.get("gemini_api_key", "")]
    keys.extend(cfg.get("gemini_api_key_fallbacks", []) or [])
    seen, out = set(), []
    for k in keys:
        k = (k or "").strip()
        if k and k not in seen:
            seen.add(k)
            out.append(k)
    return out


def _http_options() -> dict | None:
    """Keep connections open between questions. httpx drops an idle one after
    five seconds, which put a new handshake in front of almost every request."""
    try:
        import httpx
        limits = httpx.Limits(max_connections=20, max_keepalive_connections=10, keepalive_expiry=240)
        return {"client_args": {"limits": limits}}
    except Exception:
        return None


def client(api_key: str = ""):
    """A cached genai.Client for `api_key` (falls back to the configured key)."""
    from google import genai

    key = (api_key or config().get("gemini_api_key") or "").strip()
    if not key:
        raise RuntimeError("No Gemini API key is configured.")
    got = _clients.get(key)
    if got is None:
        with _client_lock:
            got = _clients.get(key)
            if got is None:
                # A request with no deadline can stall forever; call() falls back by
                # itself, so a stall now moves on to the next model.
                got = genai.Client(api_key=key, http_options={
                    **(_http_options() or {}), "timeout": REQUEST_TIMEOUT_MS})
                _clients[key] = got
    return got


# ── route cool-down ─────────────────────────────────────────────────────────
# A free-tier key that has spent a model's DAILY allowance answers 429 for the
# rest of the day, and an overloaded model 503s/504s for minutes. Without a
# memory of that, every call paid for the same failures again before reaching
# a route that works (measured 2026-12-09: 3 x 429 + a 40-60 s 504 before
# flash-lite answered in 0.6 s). Shared by call() and core.pet_agent.
REQUEST_TIMEOUT_MS = 300_000
_cool: dict[tuple[str, int | None], float] = {}


def cooling(model: str, key_index: int) -> bool:
    now = time.monotonic()
    return _cool.get((model, key_index), 0) > now or _cool.get((model, None), 0) > now


def penalise(model: str, key_index: int, error: str) -> None:
    """Remember a failure that will not clear in seconds."""
    now = time.monotonic()
    if _QUOTA in error or "RESOURCE_EXHAUSTED" in error:
        _cool[(model, key_index)] = now + (3600 if "PerDay" in error else 60)
    elif any(t in error for t in ("503", "504", "UNAVAILABLE", "DEADLINE", "timed out", "Timeout")):
        _cool[(model, None)] = now + 90         # overloaded for everyone: skip it on every key


def reset_cooldowns() -> None:
    _cool.clear()
    _dead.clear()




# ── the convenience path ────────────────────────────────────────────────────
# A spike is worth waiting out; a 404 or an exhausted allowance is not.
_TRANSIENT = ("503", "UNAVAILABLE", "overloaded", "500", "INTERNAL")
_QUOTA = "429"
_GONE = ("404", "NOT_FOUND", "403", "PERMISSION_DENIED")

# (model, key) pairs that answered "not for you", with the time to ask again.
_dead: dict[tuple[str, str], float] = {}
_DEAD_FOR_S = 6 * 3600.0


def _rest(model: str, key: str, seconds: float) -> None:
    _dead[(model, key)] = time.monotonic() + seconds


def _resting(model: str, key: str) -> bool:
    until = _dead.get((model, key))
    if until is None:
        return False
    if time.monotonic() >= until:
        _dead.pop((model, key), None)
        return False
    return True


def _routes(task: str, api_key: str = "") -> list[tuple[str, str, int]]:
    """(model, key, key number) in the order to try them.

    Model is the outer loop: a better model on a spare key beats a worse model
    on the primary one. Pairs known to be unusable go last, not away, so that a
    changed plan or a wrong guess can never leave a task with nothing to try.
    """
    keys = [api_key.strip()] if api_key and api_key.strip() else api_keys()
    if not keys:
        raise RuntimeError("No Gemini API key is configured.")
    routes = [(m, k, n) for m in candidates(task) for n, k in enumerate(keys, 1)]
    return sorted(routes, key=lambda r: _resting(r[0], r[1]) or cooling(r[0], r[2] - 1))


def _shape(model: str, overrides: dict | None, level: str | None) -> dict | None:
    cfg = dict(overrides or {})
    if level is None:
        # Callers that predate levels ask for "no thinking" as a budget of 0.
        given = cfg.get("thinking_config")
        if isinstance(given, dict) and given.get("thinking_budget") == 0:
            level = "MINIMAL"
    if level is not None:
        cfg.pop("thinking_config", None)
        think = thinking(model, level)
        if think:
            cfg["thinking_config"] = think
    return cfg or None


def _refused_option(text: str) -> bool:
    return "400" in text or "INVALID_ARGUMENT" in text


def _without_thinking(cfg: dict | None) -> dict | None:
    """Drop only the knob models disagree about. The system instruction, tools
    and output format are part of the question and must survive the retry."""
    left = {k: v for k, v in (cfg or {}).items() if k != "thinking_config"}
    return left or None


def call(task: str, contents, config_overrides: dict | None = None,
         api_key: str = "", retries: int = 1, level: str | None = None):
    """Run `contents` against the best available model for `task`.

    Walks the candidate list on failure, so a retired model id degrades to the
    next one instead of surfacing as an error. `level` is a thinking level
    (MINIMAL to HIGH) translated for whichever model answers. Returns the raw
    genai response; raises RuntimeError only when every candidate has failed.

    Plain-text tasks may go to the local model (core/inference.py) when it is
    preferred, and must when Local Only Mode is on: there a local failure is an
    error, never a silent trip to the cloud.
    """
    try:
        from core import inference as _inf
        if _inf.should_use_local(task, contents):
            try:
                return _inf.local_response(task, contents, config_overrides)
            except _inf.LocalOnlyError:
                raise
            except Exception:
                if _inf.local_only():
                    raise
                # prefer_local only: local failed, fall through to cloud.
    except RuntimeError:
        raise
    except Exception:
        pass  # inference layer unavailable — behave exactly as before
    if _safe_local_only():
        raise RuntimeError(
            "Local Only Mode is on and this task cannot be completed locally "
            "(tool history or images require a cloud model). Disable Local "
            "Only Mode in config to allow it.")
    from core import budget
    failures: list[str] = []
    for model, key, number in _routes(task, api_key):
        cl = client(key)
        cfg = _shape(model, config_overrides, level)
        attempt = 0
        while True:
            try:
                budget.spend(model)
                return cl.models.generate_content(model=model, contents=contents, config=cfg)
            except Exception as exc:
                text = str(exc)
                if _refused_option(text) and cfg and "thinking_config" in cfg:
                    cfg = _without_thinking(cfg)
                    continue
                if _QUOTA in text or "RESOURCE_EXHAUSTED" in text:
                    penalise(model, number - 1, text)
                    failures.append(f"{model}/key{number}: quota")
                    break
                if any(t in text for t in _GONE):
                    _rest(model, key, _DEAD_FOR_S)
                elif any(t in text for t in _TRANSIENT) and attempt < retries:
                    attempt += 1
                    time.sleep(1.5 * attempt)
                    continue
                else:
                    penalise(model, number - 1, text)
                failures.append(f"{model}/key{number}: {(text.splitlines() or ['no detail'])[0][:90]}")
                break

    raise RuntimeError(
        f"Every model for task '{_normalise(task)}' failed: " + "; ".join(failures)
    )


def stream(task: str, contents, config_overrides: dict | None = None,
           level: str | None = None, hedge: float | None = None):
    """Like call(), but yields text as it is written.

    The screen agent acts on the first complete step of a reply while the
    model is still writing the rest. A failure before the first piece of text
    moves on to the next model; after that it is raised, because the caller may
    already have acted on what it was given.

    `hedge` is how many seconds to give the first model before the next one is
    asked as well; whichever starts to answer first is used. It costs nothing
    when the first is on time, and saves the wait when it is having a bad day.
    """
    routes = _routes(task)
    others = [r for r in routes if r[0] != routes[0][0] and not _resting(r[0], r[1])
              and not cooling(r[0], r[2] - 1)]
    if hedge is None or not others:
        yield from _walk(task, routes, contents, config_overrides, level)
        return
    import queue
    inbox: queue.Queue = queue.Queue()
    dropped: set[int] = set()

    def run(who: int, those) -> None:
        try:
            for piece in _walk(task, those, contents, config_overrides, level):
                if who in dropped:
                    return
                inbox.put((who, piece, None))
            inbox.put((who, None, None))
        except Exception as exc:
            inbox.put((who, None, exc))

    def start(who: int, those) -> None:
        threading.Thread(target=run, args=(who, those), daemon=True, name=f"model-{who}").start()
    start(0, routes)
    running, winner, wait = 1, None, hedge
    try:
        while True:
            try:
                who, piece, error = inbox.get(timeout=wait)
            except queue.Empty:
                start(1, others)
                running, wait = running + 1, None
                continue
            if winner is None and piece is not None:
                winner, wait = who, None
                dropped.add(1 - who)
            if winner is not None and who != winner:
                continue
            if piece is not None:
                yield piece
                continue
            running -= 1
            if winner is not None or not running:
                if error is not None:
                    raise error
                return
            wait = None                              # one of two gave up: wait for the other
    finally:
        dropped.update((0, 1))


def _walk(task: str, routes, contents, config_overrides: dict | None, level: str | None):
    """Stream from the first of `routes` that answers."""
    from core import budget
    failures: list[str] = []
    for model, key, number in routes:
        cfg = _shape(model, config_overrides, level)
        while True:
            started = False
            try:
                budget.spend(model)
                for chunk in client(key).models.generate_content_stream(
                        model=model, contents=contents, config=cfg):
                    piece = getattr(chunk, "text", None)
                    if piece:
                        started = True
                        yield piece
                if started:
                    return
                failures.append(f"{model}/key{number}: empty reply")
                break
            except Exception as exc:
                if started:
                    raise
                text = str(exc)
                if _refused_option(text) and cfg and "thinking_config" in cfg:
                    cfg = _without_thinking(cfg)
                    continue
                if _QUOTA in text or "RESOURCE_EXHAUSTED" in text:
                    penalise(model, number - 1, text)
                elif any(t in text for t in _GONE):
                    _rest(model, key, _DEAD_FOR_S)
                else:
                    penalise(model, number - 1, text)
                failures.append(f"{model}/key{number}: {(text.splitlines() or ['no detail'])[0][:90]}")
                break
    raise RuntimeError(
        f"Every model for task '{_normalise(task)}' failed: " + "; ".join(failures)
    )


def warm() -> None:
    """Open the connection ahead of the first request, off the caller's thread.

    The TLS handshake is the slowest avoidable part of a first answer.
    """
    def _go():
        try:
            next(iter(client().models.list(config={"page_size": 1})), None)
        except Exception:
            pass
    threading.Thread(target=_go, daemon=True, name="models-warm").start()


def describe() -> str:
    """A human-readable dump of the live routing table (for status/debug)."""
    rows = [f"  {k:<12} -> {', '.join(candidates(k))}" for k in _REGISTRY]
    return "Model routing:\n" + "\n".join(rows)
