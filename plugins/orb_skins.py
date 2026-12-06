"""Orb skins: alternate looks for the reactor, on the orb and in the hub.

Voice: "switch the orb to nebula", "orb skin ferrofluid", "next orb skin".
The look lives in plugins/web/orb_skins.js; this file keeps the choice.
"""
import json

SKINS = {
    "mark1": "the classic Mark I arc reactor",
    "plasma": "a plasma star ringed by tilted currents",
    "nebula": "a spiral galaxy turning round a white-hot heart",
    "ferro": "a black ferrofluid drop that spikes with the voice",
    "mk3": "the Mark III triangular core",
}
_ALIASES = {"classic": "mark1", "default": "mark1", "mark 1": "mark1", "mk1": "mark1", "galaxy": "nebula", "star": "plasma",
            "sun": "plasma", "ferrofluid": "ferro", "liquid metal": "ferro", "triangle": "mk3", "mark 3": "mk3",
            "mark3": "mk3", "mark iii": "mk3"}

PLUGIN = {
    "name": "orb_skin",
    "description": (
        "Change the LOOK of JARVIS's orb / reactor (orb and hub): " + "; ".join(f"{k} = {v}" for k, v in SKINS.items())
        + ". skin='next' cycles, skin='list' names them. Use for 'change the orb skin/style/look'. "
        "NOT for colours (that's the theme/customise settings) or hiding the orb (orb_control)."),
    "parameters": {"type": "OBJECT", "properties": {
        "skin": {"type": "STRING", "description": "mark1 | plasma | nebula | ferro | mk3 | next | list"}}},
}
PAGES = {"orb": "orb_skins.js", "hub": "orb_skins.js"}
_CTX = None


def _file(ctx):
    return ctx.data_dir / "skin.json"


def current(ctx) -> str:
    try:
        s = json.loads(_file(ctx).read_text()).get("skin", "mark1")
        return s if s in SKINS else "mark1"
    except (OSError, ValueError):
        return "mark1"


def resolve(word: str, now: str = "mark1") -> str | None:
    w = " ".join(str(word or "").lower().replace("-", " ").split())
    if w in ("next", "another", "cycle"):
        keys = list(SKINS)
        return keys[(keys.index(now) + 1) % len(keys)]
    w = _ALIASES.get(w, w.replace(" ", ""))
    return w if w in SKINS else next((k for k in SKINS if k in w), None)


def start(ctx):
    global _CTX
    _CTX = ctx


def on_page(ctx, page):
    ctx.call(page, "set", current(ctx))


def run(parameters, player=None):
    ctx = _CTX
    if ctx is None:
        return "The orb skins plugin isn't running yet."
    word = str((parameters or {}).get("skin") or "next")
    if word.strip().lower() == "list":
        return "Orb skins: " + "; ".join(f"{k} — {v}" for k, v in SKINS.items()) + f". Current: {current(ctx)}."
    skin = resolve(word, current(ctx))
    if skin is None:
        return f"I don't have a '{word}' skin. Try: {', '.join(SKINS)}."
    _file(ctx).write_text(json.dumps({"skin": skin}))
    ctx.call("all", "set", skin)
    return f"Orb skin: {skin} — {SKINS[skin]}."
