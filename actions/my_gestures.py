"""Speak a gesture into being: "when I give a thumbs up, play my music". And switch between the three voices.

The gestures live in core/my_gestures.py and the Gestures panel; the voices in core/voices.py.
"""
from __future__ import annotations

from core import gesture_actions
from core import my_gestures as mg


def my_gestures(parameters: dict, player=None) -> str:
    p = parameters or {}
    do = str(p.get("action") or "list").strip().lower()
    sign, command = str(p.get("gesture") or "").strip(), str(p.get("command") or "").strip()
    st = mg.store()
    if do == "list":
        if not st.items:
            return "You haven't added any gestures of your own yet. The signs I know are: " + ", ".join(mg.FREE.values()).lower() + "."
        return "Your gestures: " + "; ".join(f"{g.name}: {g.command}" + ("" if g.on else " (off)") for g in st.items) + "."
    if do in ("record", "open"):
        if player is not None and hasattr(player, "show_hub"):
            player.show_hub("gestures")
        return "The Gestures panel is open. Press Add gesture, then Record my own."
    if do in ("mouse_on", "mouse_off", "mouse"):
        if player is None or not hasattr(player, "hand_mouse"):
            return "Error: the hand mouse needs Jarvis's window."
        if not player.hand_mouse({"mouse_on": True, "mouse_off": False}.get(do)):
            return "Error: the hand mouse needs hand gestures to be on, and a Windows PC. Gestures are switched on under Settings, Controls and shortcuts."
        from core import crew
        out = {"mouse_on": "The hand mouse is on. Pinch to click.", "mouse_off": "The hand mouse is off."}.get(do, "Done.")
        words = crew.say({"mouse_on": "hand.on", "mouse_off": "hand.off"}.get(do, ""))
        return crew.answered(words, out) if words else out
    if do == "add":
        if not command:
            return "Error: say what the gesture should do."
        key = mg.known_as(sign)
        act, value = gesture_actions.meant(command) or ("", "")        # a direct action is faster than words, where one is plainly meant
        if act:
            command = gesture_actions.title(act, value)
        if gesture_actions.is_live(act) and key in mg.moves.NAMES:
            return f"Error: {command.lower()} follows the hand, so it needs a sign that can be held, like three fingers. {mg.FREE[key]} is a movement."
        if key:
            old = next((g for g in st.items if g.known == key and not g.where), None)
            st.put(mg.Gesture(mg.FREE[key], command, known=key, action=act, value=value))
            return f"{mg.FREE[key]} now does this: {command}." + (f" Before, it did: {old.command}." if old and old.command != command else "")
        mine = st.find(sign)
        if mine is not None:
            if gesture_actions.is_live(act) and mine.kind == "move":
                return f"Error: {command.lower()} follows the hand, so it needs a sign that can be held. {mine.name} is a movement."
            mine.command, mine.action, mine.value = command, act, value
            st.put(mine)
            return f"{mine.name} now does this: {command}."
        taken = next((f"{n} is built in: it {d[0].lower() + d[1:]}. " for n, _h, d in mg.BUILT_IN if sign and n.lower() == sign.lower()), "")
        return (f"Error: {taken or f'I do not know a sign called {sign}. ' if sign else 'which gesture? '}"
                "I know: " + ", ".join(mg.FREE.values()).lower() + ". Any other one can be recorded in the Gestures panel.")
    g = st.find(sign) or next((x for x in st.items if x.known and x.known == mg.known_as(sign)), None)
    if g is None:
        return f"Error: you have no gesture called {sign or 'that'}."
    if do == "remove":
        st.remove(g.id)
        return f"Removed the gesture {g.name}."
    if do in ("on", "off"):
        g.on = do == "on"
        st.put(g)
        return f"{g.name} is {do}."
    return f"Error: unknown action {do}."


def change_voice(parameters: dict, player=None) -> str:
    from core import voices
    said = str((parameters or {}).get("voice") or "").strip()
    key = "".join(c for c in said.lower() if c.isalpha()).removesuffix("voice")
    key = {"edeth": "edith", "ediths": "edith", "ultrons": "ultron", "jarviss": "jarvis", "normal": "jarvis", "default": "jarvis"}.get(key, key)
    if key not in voices.ALL:
        return "Error: there are three voices: J.A.R.V.I.S., E.D.I.T.H. and Ultron."
    from memory.config_manager import get_voice, save_voice
    p = voices.ALL[key]
    if get_voice() == key:
        return f"This is the {p.title} voice already."
    save_voice(key)
    if player is not None and callable(getattr(player, "on_voice_change", None)):
        import threading
        threading.Timer(3.0, player.on_voice_change).start()       # after this answer: the change starts a new session
    return f"Switching to the {p.title} voice."
