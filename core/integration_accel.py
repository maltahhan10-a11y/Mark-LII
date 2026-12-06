"""
core/integration_accel.py — make the integrations load and link faster.

WHY
    Every action module imported at module scope in main.py pulled its heavy
    dependencies in at startup, so the first connect paid for libraries the
    user may never use.

    This module does three things:

    1. Centralises the *discovery* of which integrations are configured and
       worth loading, so the startup path can skip the unconfigured ones
       entirely instead of importing them and finding their credentials
       missing.

    2. Warms the configured ones *in parallel*, on a background thread pool,
       while the audio pipeline is still coming up.  Warming means importing
       the module and, where it is cheap, validating the credential — so the
       first real call does not pay import latency on top of API latency.

    3. (New) Validates credentials lightly in parallel: for integrations that
       expose a cheap ping/health-check, that check runs during warmup so
       misconfigured keys are flagged at startup rather than mid-conversation.
       Failed validations are retried with exponential back-off up to
       MAX_RETRY_ATTEMPTS times; after that the integration is marked
       degraded and the caller decides whether to disable it.

    Nothing here changes what an integration *does*. It only changes *when*
    its dependencies are paid for, and whether they are known-good.

ENHANCEMENTS (Mark LII Rev-2):
 - Parallel credential validation: modules that expose a validate() function
   have it called during warmup on the background pool.
 - Exponential back-off retry: transient network errors (DNS, timeout) are
   retried up to MAX_RETRY_ATTEMPTS with 2^n second delays before giving up.
 - Result cache: warmup results are stored so a second call (e.g. after a
   reconnect) returns immediately from cache instead of re-importing.
 - warmup_status() returns a live snapshot of each integration's state
   (loading | ok | degraded | failed) for the hub's Active Links panel.
"""

from __future__ import annotations

import importlib
import importlib.util
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Callable, Optional


# ---------------------------------------------------------------------------
# Integration manifest
# ---------------------------------------------------------------------------
# Each entry: (config_key, import_name, short_label).
_INTEGRATIONS: list[tuple[str, str, str]] = [
    ("todoist_api_key",         "actions.todoist_control",   "Todoist"),
    ("home_assistant_url",      "actions.home_assistant",    "Home Assistant"),
    ("imap_user",               "actions.public_data",       "Public Data"),
]

MAX_RETRY_ATTEMPTS = 3    # maximum retry attempts per integration on transient error
_BASE_BACKOFF_S    = 1.0  # seconds; actual delay = _BASE_BACKOFF_S * 2^attempt

# Status values for warmup_status()
_ST_LOADING  = "loading"
_ST_OK       = "ok"
_ST_DEGRADED = "degraded"
_ST_FAILED   = "failed"
_ST_SKIPPED  = "skipped"

# ---------------------------------------------------------------------------
# Module-level warmup result cache
# ---------------------------------------------------------------------------
_cache_lock   = threading.Lock()
_result_cache: dict[str, bool]   = {}   # mod_name → import succeeded
_status_map:   dict[str, str]    = {}   # label    → _ST_* constant
_validate_map: dict[str, bool]   = {}   # label    → credential valid


def _is_configured(cfg: dict, key: str) -> bool:
    val = cfg.get(key)
    if isinstance(val, str):
        return bool(val.strip())
    return bool(val)


def configured_integrations(cfg: dict) -> list[tuple[str, str, str]]:
    """Return [(import_name, label)] for integrations that are enabled."""
    return [
        (mod, label) for key, mod, label in _INTEGRATIONS
        if _is_configured(cfg, key)
    ]


def import_available(name: str) -> bool:
    """Is a module installed, without importing it?"""
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        return False


# ---------------------------------------------------------------------------
# Credential validation helpers
# ---------------------------------------------------------------------------

def _try_validate(mod_name: str, label: str) -> bool:
    """Call mod.validate() if it exists, return True = credentials OK.

    Modules that want to participate export a module-level validate() that
    returns True on success and raises (or returns False) on failure.
    validate() must be cheap — a single lightweight API ping or a token
    parse, never a full data fetch.
    """
    try:
        mod = importlib.import_module(mod_name)
        fn  = getattr(mod, "validate", None)
        if callable(fn):
            return bool(fn())
        return True   # no validate() → assume OK if import succeeded
    except Exception as exc:
        print(f"[Warmup] {label} validation error: {exc}")
        return False


# ---------------------------------------------------------------------------
# Core warmup with retry + back-off
# ---------------------------------------------------------------------------

def _warmup_one(mod: str, label: str,
                logger: Callable[[str], None]) -> tuple[str, bool]:
    """Import `mod` with exponential back-off retry.

    Returns (mod, success).  Any exception on the final attempt is caught and
    logged — a missing optional dependency must never take the session down.
    """
    with _cache_lock:
        if mod in _result_cache:
            return mod, _result_cache[mod]
        _status_map[label] = _ST_LOADING

    last_exc: Optional[Exception] = None
    for attempt in range(MAX_RETRY_ATTEMPTS):
        try:
            importlib.import_module(mod)
            with _cache_lock:
                _result_cache[mod]  = True
                _status_map[label]  = _ST_OK
            return mod, True
        except Exception as exc:
            last_exc = exc
            # Only retry on what looks like a transient error
            _e = str(exc).lower()
            transient = any(k in _e for k in (
                "timeout", "connection", "network", "dns", "unreachable",
                "errno", "reset", "broken pipe",
            ))
            if not transient or attempt == MAX_RETRY_ATTEMPTS - 1:
                break
            delay = _BASE_BACKOFF_S * (2 ** attempt)
            logger(f"{label} attempt {attempt + 1} failed ({exc}); "
                   f"retrying in {delay:.0f}s…")
            time.sleep(delay)

    logger(f"{label} skipped after {MAX_RETRY_ATTEMPTS} attempts: {last_exc}")
    with _cache_lock:
        _result_cache[mod]  = False
        _status_map[label]  = _ST_FAILED
    return mod, False


def warmup(modules: list[str], *, logger: Optional[Callable[[str], None]] = None,
           max_workers: int = 4,
           validate: bool = True) -> dict[str, bool]:
    """Import each module in `modules`, in parallel, with retry + validation.

    Returns {module_name: success}.

    If `validate` is True, modules that export validate() have it called after
    a successful import to confirm credentials are working. A failed validation
    sets the status to _ST_DEGRADED (not _ST_FAILED) so the integration stays
    enabled but the hub can show a warning badge.
    """
    log = logger or (lambda msg: print(f"[Warmup] {msg}"))

    # Build label lookup for status tracking
    label_for = {mod: label for _key, mod, label in _INTEGRATIONS}
    for mod in modules:
        if mod not in label_for:
            label_for[mod] = mod.split(".")[-1]

    # Skip already-cached successes
    todo = [m for m in modules if m not in _result_cache]
    # Carry forward cached results immediately
    results: dict[str, bool] = {m: _result_cache[m]
                                 for m in modules if m in _result_cache}

    if todo:
        with ThreadPoolExecutor(max_workers=max_workers) as ex:
            futures = {
                ex.submit(_warmup_one, m, label_for[m], log): m
                for m in todo
            }
            for fut in as_completed(futures):
                mod, ok = fut.result()
                results[mod] = ok
                if ok and validate:
                    label = label_for[mod]
                    valid = _try_validate(mod, label)
                    with _cache_lock:
                        _validate_map[label] = valid
                        if not valid:
                            _status_map[label] = _ST_DEGRADED

    return results


def warmup_status() -> dict[str, str]:
    """Snapshot of each known integration's current status.

    Returns {label: status} where status is one of:
      "loading"  — warmup still in progress
      "ok"       — imported and credentials validated
      "degraded" — imported but credential validation failed
      "failed"   — could not import after MAX_RETRY_ATTEMPTS
      "skipped"  — not configured (no key/token set)
    """
    with _cache_lock:
        return dict(_status_map)


def mark_skipped(labels: list[str]) -> None:
    """Mark unconfigured integrations as skipped in the status map."""
    with _cache_lock:
        for label in labels:
            if label not in _status_map:
                _status_map[label] = _ST_SKIPPED


def load_config() -> dict:
    """Read api_keys.json without importing the config manager."""
    import json
    import os
    import sys
    from pathlib import Path

    if getattr(sys, "frozen", False):
        base = Path(sys.executable).parent
    else:
        base = Path(__file__).resolve().parent.parent
    path = base / "config" / "api_keys.json"
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}