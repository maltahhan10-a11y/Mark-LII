"""Broken-IPv6 guard.

Measured on this Mac (2026-12-09): an IPv6 default route exists but carries
no traffic. curl copes (happy eyeballs), Python does not: getaddrinfo lists
the IPv6 address first, every new connection waits out its connect timeout
on it, and a Gemini call that should take 1.5 s sat for minutes.

ensure() probes IPv6 once (1.5 s TCP connect to a well-known address). If it
fails, getaddrinfo is wrapped to return IPv4 addresses FIRST -- IPv6 stays in
the list, so nothing that only has IPv6 breaks. If IPv6 works, nothing is
touched. Process-wide by nature; idempotent. A laptop changes networks, so
ensure(max_age=...) probes again once the last answer is that many seconds old.
"""
from __future__ import annotations

import socket
import threading
import time

_DONE = threading.Event()
_LOCK = threading.Lock()
STATE = {"ipv6_ok": None, "patched": False, "at": 0.0}
PROBE = ("2001:4860:4860::8888", 53)        # Google public DNS over TCP


def ipv6_works(timeout: float = 1.5) -> bool:
    try:
        s = socket.socket(socket.AF_INET6, socket.SOCK_STREAM)
    except OSError:
        return False
    s.settimeout(timeout)
    try:
        s.connect(PROBE)
        return True
    except OSError:
        return False
    finally:
        s.close()


def _v4_first(fn):
    def wrapped(host, port, family=0, *a, **k):
        res = fn(host, port, family, *a, **k)
        return sorted(res, key=lambda r: 0 if r[0] == socket.AF_INET else 1)
    wrapped.__jarvis_v4_first__ = True
    return wrapped


def ensure(max_age: float | None = None) -> dict:
    """Probe once; with max_age, again when the last probe is older than that.

    Once the order is patched it stays: IPv4 first is harmless where IPv6
    works, and every IPv6 address is still there to fall back to."""
    with _LOCK:
        fresh = max_age is None or time.monotonic() - STATE["at"] < max_age
        if STATE["patched"] or (_DONE.is_set() and fresh):
            return STATE
        ok = ipv6_works()
        STATE["ipv6_ok"], STATE["at"] = ok, time.monotonic()
        if not ok and not getattr(socket.getaddrinfo, "__jarvis_v4_first__", False):
            socket.getaddrinfo = _v4_first(socket.getaddrinfo)
            STATE["patched"] = True
            print("[Net] IPv6 is not carrying traffic here; using IPv4 first.")
        _DONE.set()
    return STATE
