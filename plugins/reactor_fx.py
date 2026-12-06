"""Reactor assembly: the arc reactor comes apart into its layers, turns, says
a word in the middle, and snaps back together -- on the orb and in the hub.

It plays by itself when JARVIS wakes from standby ("ONLINE"), when the boot
cinematic lands, and when an agent mission finishes; and on request:
"show me the reactor", "transform", "say HELLO on the reactor".
"""
PLUGIN = {
    "name": "reactor_show",
    "description": (
        "Play the reactor ASSEMBLY animation on the orb and hub: it breaks apart, shows a short word in the middle, "
        "and reassembles. text = the word(s) to show (max ~20 chars; default 'J.A.R.V.I.S'). Use for 'show me the "
        "reactor', 'transform', 'do the animation', or to celebrate something."),
    "parameters": {"type": "OBJECT", "properties": {"text": {"type": "STRING", "description": "word(s) to show"}}},
}
_CTX = None


def show(ctx, text: str) -> None:
    def go():
        win = ctx.win
        if win is None:
            return
        try:
            win.orb.assemble(text)
        except Exception:
            pass
        hud = getattr(win, "hud", None)
        if hud is not None and hasattr(hud, "assemble"):
            hud.assemble(text)
    ctx.gui(go)


def start(ctx):
    global _CTX
    _CTX = ctx


def on_event(ctx, kind, *args):
    if kind == "reactor" and args:
        show(ctx, str(args[0]))


def run(parameters, player=None):
    if _CTX is None:
        return "The reactor isn't ready."
    text = " ".join(str((parameters or {}).get("text") or "J.A.R.V.I.S").split())[:24]
    show(_CTX, text)
    return f"Showing “{text.upper()}” on the reactor. Say nothing more than a word or two."
