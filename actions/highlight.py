"""The voice side of highlight-to-ask: "explain what I highlighted".

read  hands the highlighted text (and which app it is in) back to the live
      model, which answers out loud -- the fastest path, no second model call.
open  raises the Ask bubble by the cursor, the same as Option+Space.
"""
from __future__ import annotations

MAX_CHARS = 8000


def highlight(parameters: dict | None = None, player=None) -> str:
    args = parameters or {}
    action = str(args.get("action") or "read").strip().lower()

    if action == "open":
        win = getattr(player, "_win", None)
        if win is None or not hasattr(win, "ask_about_selection"):
            return "The Ask bubble isn't available right now."
        win.ask_about_selection()
        return "Opened the Ask bubble by the cursor. Say nothing more; the user will type or pick an action."

    from core.selection import read_selection
    text, app = read_selection()
    if not text:
        return ("Nothing is highlighted in the front app. Ask the user to highlight the text first "
                "(or press Option+Space to open the Ask bubble).")
    clipped = text[:MAX_CHARS]
    more = f" (first {MAX_CHARS} of {len(text)} characters)" if len(text) > MAX_CHARS else ""
    src = f" in {app}" if app else ""
    question = str(args.get("question") or "").strip()
    ask = f"Do what they asked: {question}" if question else "Explain it briefly."
    return (f"The user highlighted this text{src}{more}:\n<<<\n{clipped}\n>>>\n"
            f"{ask} Answer out loud, concisely; don't read the whole text back unless asked.")
