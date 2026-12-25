"""Open, close, hide and list Mac apps, and run Apple Shortcuts."""
import re
import subprocess
import sys

PLUGIN = {
    "name": "mac_app",
    "description": ("Mac apps by name, instantly: open, close (quits it like Cmd-Q), hide, list (what is open), shortcut (run one of "
                    "the user's Apple Shortcuts by name), shortcuts (list them). Use close here to quit a NAMED app."),
    "parameters": {"type": "OBJECT", "properties": {
        "action": {"type": "STRING", "description": "open | close | hide | place (on one half of the screen, with side) | list | shortcut | shortcuts"},
        "side": {"type": "STRING", "description": "For place: left | right"},
        "name": {"type": "STRING", "description": "The app or Shortcut. Several apps at once: names with commas"}}, "required": ["action"]},
}


def _shortcuts() -> list[str]:
    r = subprocess.run(["shortcuts", "list"], capture_output=True, text=True, timeout=10)
    return [s for s in r.stdout.splitlines() if s.strip()]


WINDOWS = sys.platform == "win32"
if WINDOWS:
    PLUGIN["description"] = ("Windows programs by name, instantly: open, close (as its X does, so unsaved work still asks), hide (minimise), "
                             "list (what is open). Use close here to quit a NAMED app.")
    PLUGIN["parameters"]["properties"]["action"]["description"] = "open | close | hide | place (on one half of the screen, with side) | list"
    PLUGIN["parameters"]["properties"]["name"]["description"] = "The app. Several apps at once: names with commas"


def run(parameters: dict, player=None) -> str:
    from core.fast import apps
    act, name = str(parameters.get("action") or "open").lower(), str(parameters.get("name") or "").strip()
    if act == "list":
        return "Open now: " + ", ".join(apps.open_apps()) + "."
    if WINDOWS and act.startswith("shortcut"):
        return "Shortcuts are an Apple thing. On this PC make a routine and I'll run that by name."
    if act == "shortcuts":
        return "Your Shortcuts: " + (", ".join(_shortcuts()[:40]) or "none yet") + "."
    if not name:
        return "Which one?"
    if act == "shortcut":
        from rapidfuzz import fuzz, process
        hit = process.extractOne(name, _shortcuts(), scorer=fuzz.WRatio, score_cutoff=80)
        if not hit:
            return f"There is no Shortcut called {name}."
        r = subprocess.run(["shortcuts", "run", hit[0]], capture_output=True, text=True, timeout=60)
        return f"Ran {hit[0]}." if r.returncode == 0 else f"{hit[0]} failed: {r.stderr.strip()[:120]}"
    if act == "place":
        return apps.place_app(name, "right" if str(parameters.get("side") or "").lower() == "right" else "left")
    do = {"open": apps.open_app, "close": apps.quit_app, "quit": apps.quit_app, "hide": apps.hide_app}.get(act, apps.open_app)
    many = [n.strip() for n in re.split(r"\s*[,;\n]\s*(?:and\s+)?|\s+and\s+|\s+&\s+", name) if n.strip()]
    if len(many) > 1 and apps.find(name, 95) is None:     # "Safari, Notes and Mail": a model put them all in one call
        return " ".join(do(n) for n in many[:12])
    return do(name)
