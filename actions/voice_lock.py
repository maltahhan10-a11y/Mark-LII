"""Voice lock: teach Jarvis whose voice to listen to, and switch it on or off.

The work is done by `core.voice_gate`, which sits on the microphone. This is
the spoken interface to it: "learn my voice", "only listen to me", "listen to
everyone again", "whose voice are you locked to".
"""
from __future__ import annotations

def voice_lock(parameters: dict, player=None, gate=None) -> str:
    params = parameters or {}
    action = (params.get("action") or "status").strip().lower().replace("-", "_")
    name = (params.get("name") or "").strip() or "you"

    if player is not None:
        try:
            player.write_log(f"[VoiceLock] {action}")
        except Exception:
            pass

    if gate is None:
        return ("The voice lock is not running in this session. Set "
                "\"voice_lock_enabled\": true in config/api_keys.json and restart.")

    if action in ("enroll", "enrol", "learn", "train", "register"):
        seconds = float(params.get("seconds") or 15)
        result = gate.enroll(name=name, speech_seconds=max(8.0, min(seconds, 40.0)))
        if not result.get("ok"):
            return f"I couldn't learn your voice: {result.get('error')}"
        gate.enabled = True
        return (f"Learned {name}'s voice from {result['seconds']} seconds of speech. "
                f"From now on I only respond to that voice; say 'listen to everyone' "
                f"to switch it off.")

    if action in ("on", "enable", "lock", "only_me"):
        if gate.print is None:
            return "I haven't learned a voice yet. Say 'learn my voice' first."
        gate.enabled = True
        return f"Voice lock on. Only {gate.print.name}'s voice reaches me now."

    if action in ("off", "disable", "unlock", "everyone"):
        gate.enabled = False
        return "Voice lock off. I'm listening to everyone again."

    if action in ("forget", "reset", "delete"):
        gate.forget()
        return "Forgotten. I'll listen to everyone until a voice is learned again."

    return gate.status()
