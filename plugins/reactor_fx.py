"""The reactor opened up: on the orb and in the hub.

"Show me the core" opens it into its twelve layers and leaves it open until "close the
core" (or the button in the hub, or the orb's menu). "Transform" plays the short show
instead: apart, a word, together again. That also plays by itself when JARVIS wakes
from standby ("ONLINE"), when start-up lands, and when an agent mission finishes.
"""
PLUGIN = {
    "name": "reactor_show",
    "description": (
        "JARVIS's reactor core on the orb and hub. action=open: open it into its labelled layers and leave it open ('show me the "
        "core', 'explode the reactor'). action=close: put it back together ('close the core'). action=play: the short "
        "assembly show: it breaks apart, shows a short word, and reassembles ('transform', 'do the animation', 'show me the "
        "reactor', or to celebrate something); text = the word(s) to show (max ~20 chars; default 'J.A.R.V.I.S')."),
    "parameters": {"type": "OBJECT", "properties": {
        "action": {"type": "STRING", "enum": ["open", "close", "play"], "description": "default play"},
        "text": {"type": "STRING", "description": "play: word(s) to show"}}},
}
_CTX = None


def _both(ctx, name: str, *args) -> None:
    def go():
        win = ctx.win
        for view in (getattr(win, "orb", None), getattr(win, "hud", None)):
            if hasattr(view, name):
                try:
                    getattr(view, name)(*args)
                except Exception as exc:
                    print(f"[Reactor] {name}: {exc}")
    ctx.gui(go)


def show(ctx, text: str) -> None:
    _both(ctx, "assemble", text)


def start(ctx):
    global _CTX
    _CTX = ctx


def on_event(ctx, kind, *args):
    if kind == "reactor" and args:
        show(ctx, str(args[0]))


def run(parameters, player=None):
    if _CTX is None:
        return "The reactor isn't ready."
    p = parameters or {}
    action = str(p.get("action") or "play").lower()
    if action in ("open", "close"):
        _both(_CTX, "explode", action == "open")
        return "The core is open." if action == "open" else "The core is back together."
    text = " ".join(str(p.get("text") or "J.A.R.V.I.S").split())[:24]
    show(_CTX, text)
    return f"Showing “{text.upper()}” on the reactor. Say nothing more than a word or two."
