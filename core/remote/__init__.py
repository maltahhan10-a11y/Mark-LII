"""Orders from the phone: a private Telegram bot and a Siri endpoint, one queue, one worker.

    desk.py       puts the pieces together
    power.py      stay awake with the lid shut, and know when that is unsafe (battery, heat)
    health.py     "am I alive" for the keeper, which restarts a frozen JARVIS
    keeper.py     runs JARVIS in the background and starts him again; the login item
    orders.py     the queue (SQLite) and the single worker
    rules.py      what an order from the phone may do: go, ask first, or never
    telegram.py   the bot
    siri.py       POST /order, on the Tailscale address only
    settings.py   the few settings, and the secrets in the Keychain

Off until it is switched on in the hub (Phone page). docs/operations/PHONE_ORDERS.md has the set-up.
"""
from __future__ import annotations

import threading

_lock = threading.Lock()
_remote = None


def get():
    return _remote


def start(host, log=print):
    """Once JARVIS's loop runs. Cheap when it is switched off: nothing is opened or asked for."""
    global _remote
    with _lock:
        if _remote is None:
            from core.remote.desk import Desk
            _remote = Desk(host, log)
            _remote.start()
    return _remote


def stop() -> None:
    global _remote
    with _lock:
        r, _remote = _remote, None
    if r is not None:
        r.stop()
