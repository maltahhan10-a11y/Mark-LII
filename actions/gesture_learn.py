"""Learn my gestures: teach Jarvis your hands, the way the voice lock learns
your voice.

The work is done by `core.gesture_enroll`, which borrows frames from the
running gesture engine. This is the spoken interface to it: "learn my
gestures", "learn my pinch again", "which gestures do you know", "forget my
gestures".
"""
from __future__ import annotations

from core.gesture_poses import BY_LABEL, COMMAND_LABELS

# Things people say for each command, so "learn my fist" and "re-learn the
# volume knob" both land on a label.
_ALIASES = {
    "pinch": ("pinch", "tap", "drag", "resize"),
    "fist": ("fist", "mute", "closed hand"),
    "open_palm": ("palm", "open palm", "open hand", "swipe", "clap", "thrust", "halt", "stop"),
    "dial_volume": ("volume", "knob", "volume knob"),
    "dial_brightness": ("brightness", "slider", "brightness slider"),
}


def _resolve(names) -> list[str]:
    out: list[str] = []
    for raw in names or []:
        key = str(raw).strip().lower().replace("-", " ").replace("_", " ")
        for article in ("the ", "my ", "a ", "an "):
            if key.startswith(article):
                key = key[len(article):]
        key = key.removesuffix(" gesture").strip()
        if not key or key in ("all", "everything", "all of them"):
            return list(COMMAND_LABELS)
        for label, words in _ALIASES.items():
            if key == label.replace("_", " ") or key in words:
                if label not in out:
                    out.append(label)
                break
    return out


def gesture_learn(parameters: dict, player=None, engine=None) -> str:
    from core import gesture_enroll as ge

    params = parameters or {}
    action = (params.get("action") or "status").strip().lower().replace("-", "_")
    gestures = params.get("gestures")
    if isinstance(gestures, str):
        gestures = [g for g in gestures.replace(";", ",").split(",") if g.strip()]

    def log(msg: str) -> None:
        print(f"[GestureLearn] {msg}")
        if player is not None:
            try:
                player.write_log(f"SYS: gestures — {msg}")
            except Exception:
                pass

    if action in ("status", "list", "which"):
        return ge.describe_status()

    if action in ("forget", "reset", "delete"):
        wanted = _resolve(gestures) if gestures else None
        result = ge.forget(wanted)
        if wanted:
            names = ", ".join(BY_LABEL[c].title.lower() for c in wanted)
            return (f"Forgotten {names} and the examples recorded against "
                    f"{'it' if len(wanted) == 1 else 'them'} "
                    f"({result['dropped']} frames). The model is rebuilt next time "
                    "you learn a gesture.")
        return (f"Forgotten all {result['dropped']} recorded frames and the model. "
                "Gestures run on geometry alone until you learn them again.")

    if action in ("retrain", "train"):
        if engine is None or not getattr(engine, "running", False):
            return "Gesture control isn't running, so there's nothing to load the model into."
        enroller = ge.GestureEnroller(ge.EngineSource(engine), say_fn=lambda t: None, log=log)
        result = enroller.fit()
        if not result.get("trained"):
            return f"I couldn't retrain: {result.get('error')}"
        return (f"Retrained on {result['vectors']} reference frames across "
                f"{result['classes']} poses and reloaded it.")

    if action in ("learn", "enroll", "enrol", "train_gestures", "record", "teach"):
        if engine is None or not getattr(engine, "running", False):
            return ("The camera isn't running, so I can't watch your hands. Turn "
                    "gesture control on and try again.")
        if getattr(engine, "paused", False):
            return "Something else is using the camera right now. Try again in a moment."
        if getattr(engine, "capturing", False):
            return "I'm already in the middle of learning your gestures."

        wanted = _resolve(gestures) if gestures else list(COMMAND_LABELS)
        if not wanted:
            return ("I don't know which gesture you mean. I can learn: "
                    + ", ".join(BY_LABEL[c].title.lower() for c in COMMAND_LABELS) + ".")
        seconds = float(params.get("seconds") or ge.CLIP_SECONDS)
        seconds = max(6.0, min(seconds, 40.0))
        with_distractors = params.get("distractors", True)
        if isinstance(with_distractors, str):
            with_distractors = with_distractors.strip().lower() not in ("false", "no", "0", "off")

        # Adding is the default: another take is more variety, not a
        # correction. "start over" / "replace" throws the old frames away.
        replace = params.get("replace", False)
        if isinstance(replace, str):
            replace = replace.strip().lower() in ("true", "yes", "1", "replace", "start over")

        source = ge.EngineSource(engine)
        enroller = ge.GestureEnroller(source, log=log, replace=bool(replace))
        try:
            result = enroller.run(wanted, seconds=seconds, distractors=with_distractors)
        finally:
            source.close()

        if not result.get("ok"):
            return f"I couldn't learn your gestures: {result.get('error')}"

        names = ", ".join(BY_LABEL[c].title.lower() for c in wanted)
        n_dis = sum(1 for c in result["clips"] if c.label.startswith("not_"))
        verb = "Re-learned" if replace else "Added to"
        parts = [f"{verb} {names}: {result['frames']} new frames"
                 + (f", with {n_dis} don't-fire clips" if n_dis else "") + "."]
        if result.get("thin"):
            parts.append("I barely saw your hand for: "
                         + ", ".join(result["thin"]) + " -- worth doing those again.")
        if result.get("trained"):
            parts.append(f"The model is live: {result['classes']} poses, "
                         f"{result['vectors']} reference frames.")
            if result.get("weak"):
                pairs = "; ".join(f"{a} reads as {b or 'unknown'}" for a, b in result["weak"][:3])
                parts.append(f"Still shaky: {pairs}. Learning those again would help.")
        elif result.get("error"):
            parts.append(f"Training didn't run: {result['error']}")
        if result.get("cancelled"):
            parts.append("The session was cut short.")
        return " ".join(parts)

    return ge.describe_status()
