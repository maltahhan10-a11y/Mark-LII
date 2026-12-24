"""Guardian: the spoken (and phoned-in) interface to `core.guardian`.

"Lock my Mac", "unlock my Mac", "who's at my computer", "is it locked",
"scan for me". While the Mac is locked the local microphone is dropped, so
an unlock can only arrive from the owner's phone (the remote dashboard,
which is logged in) -- that, not the words, is what authorises it.
"""
from __future__ import annotations

from core import guardian


def guardian_control(parameters: dict, player=None, source: str = "local") -> str:
    params = parameters or {}
    action = (params.get("action") or "status").strip().lower().replace("-", "_")

    if player is not None:
        try:
            player.write_log(f"[Guardian] {action} ({source})")
        except Exception:
            pass

    if action in ("status", "state"):
        return guardian.status()
    if action in ("scan", "look", "who"):
        try:
            return guardian.scan_now()
        except Exception as exc:
            return f"I couldn't use the camera: {exc}"
    if action in ("learn", "learn_face", "enroll", "remember_me"):
        from core.gesture_enroll import say as _speak
        try:
            return guardian.learn_owner(say=lambda t: _speak(t), name=str(params.get("name") or ""))
        except Exception as exc:
            return f"I couldn't use the camera: {exc}"
    if action in ("connect_telegram", "telegram", "connect_phone"):
        from core import telegram

        def show(code: str) -> None:
            if player is not None:
                player.write_log(f"SYS: Send {code} to your Telegram bot to connect it.")
                player.notify("Connect Telegram", f"Send {code} to your bot.", key="telegram", timeout=120)
        return telegram.pair(show)
    if action in ("lock", "lock_screen"):
        return guardian.lock_screen(params.get("reason") or f"asked ({source})")
    if action in ("unlock", "allow", "let_them_in", "open"):
        if not guardian.state.locked:
            return f"The {guardian.MACHINE} isn't locked."
        return guardian.unlock_screen(f"owner ({source})")
    if action in ("deny", "keep_locked"):
        if not guardian.state.locked:
            guardian.lock_screen("denied by owner")
        return "Staying locked."
    return guardian.status()
