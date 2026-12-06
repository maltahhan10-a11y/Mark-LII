"""Touch ID as the confirmation of last resort.

An on-screen "confirm?" banner can be clicked by whoever is at the Mac, and
an iMessage to the owner's own number comes straight back into the same
chat.db as an incoming message, where it read as the answer to itself. The
fingerprint on the sensor is neither: it is the owner, and it is the owner
now. Falls back to the account password when biometrics are unavailable
(closed lid, external keyboard), which is still the owner.

    if touch_id.verify("send this message to Sarah"): ...

Runs the prompt on a helper thread; the caller blocks up to `timeout`.
"""
from __future__ import annotations

import sys
import threading

DEFAULT_TIMEOUT = 45.0


def available() -> bool:
    if sys.platform != "darwin":
        return False
    try:
        import LocalAuthentication as LA
        ctx = LA.LAContext.alloc().init()
        ok, _ = ctx.canEvaluatePolicy_error_(LA.LAPolicyDeviceOwnerAuthentication, None)
        return bool(ok)
    except Exception:
        return False


def verify(reason: str, timeout: float = DEFAULT_TIMEOUT, biometrics_only: bool = False) -> bool:
    """True only when the owner authenticated. Never raises."""
    if sys.platform != "darwin":
        return False
    try:
        import LocalAuthentication as LA
    except Exception:
        return False
    policy = (LA.LAPolicyDeviceOwnerAuthenticationWithBiometrics if biometrics_only
              else LA.LAPolicyDeviceOwnerAuthentication)
    ctx = LA.LAContext.alloc().init()
    ok, _ = ctx.canEvaluatePolicy_error_(policy, None)
    if not ok:
        return False
    done = threading.Event()
    result = {"ok": False}

    def _reply(success, error):
        result["ok"] = bool(success)
        done.set()

    try:
        ctx.evaluatePolicy_localizedReason_reply_(policy, (reason or "confirm")[:120], _reply)
    except Exception:
        return False
    done.wait(timeout)
    if not done.is_set():
        try:
            ctx.invalidate()
        except Exception:
            pass
        return False
    return result["ok"]
