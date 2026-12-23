"""Plugin creator: JARVIS writes its own plugins -- with you holding the switch.

"Make yourself a plugin that tells me the moon phase", "make a plugin that
pulses the orb red when my battery is low", "change the moon plugin to also
say sunrise".

What keeps this safe (enforced here in code, not in a prompt):
  * The self-dev rails screen every line: no killing processes, deleting
    trees, sudo, screen locking, credential/keychain/API-key access,
    persistence (launchd/cron), eval/exec -- refused outright. Shell, file
    deletion and raw sockets are allowed only if the idea needs them, and are
    named to you before you approve.
  * It can't import JARVIS's guardian, Touch ID, confirmation gate, voice
    lock, self-dev, the plugin loader or the settings writer, and can't reach
    into JARVIS's own folder. Page scripts can't use the network or eval.
  * A new plugin is saved as plugins/_pending_<name>.py -- a name the loader
    never imports -- and tried once in a separate, isolated Python process.
  * It goes live only when you approve it (Touch ID / the on-screen banner):
    then it's renamed, loaded into the running JARVIS, and the voice session
    refreshes so its tool exists. You can turn it off any time in Plugins.
  * It can only remove plugins it made, and keeps them in a trash folder.
"""
import ast
import json
import re
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

from config import OWNER_CHECK

try:
    from plugins import _studio as S
except ImportError:
    import importlib.util as _u
    _s = _u.spec_from_file_location("plugins._studio", Path(__file__).with_name("_studio.py"))
    S = _u.module_from_spec(_s); _s.loader.exec_module(S)

PLUGINS = Path(__file__).resolve().parent
BASE = PLUGINS.parent
NAME_RE = re.compile(r"^[a-z][a-z0-9_]{2,40}$")
BANNED_IMPORTS = ("core.guardian", "core.touch_id", "core.face_unlock", "core.win", "core.telegram", "core.mailbox", "core.confirm", "core.voice_gate", "core.undo", "core.plugin_loader",
                  "core.plugin_host", "actions.self_dev", "actions.guardian_control", "actions.voice_lock",
                  "memory.config_manager", "plugins.plugin_creator", "keyring")
JS_BANNED = (r"\bfetch\(", r"XMLHttpRequest", r"WebSocket", r"\beval\(", r"new\s+Function\(", r"import\(")

PLUGIN = {
    "name": "plugin_creator",
    "description": (
        "Let JARVIS write a NEW PLUGIN for itself (a new skill, voice tool, orb/hub visual or background service): "
        "action='create' with idea; 'approve' (name) to turn a made plugin on -- needs the user's confirmation; "
        "'revise' (name, idea = the change); 'list'; 'remove' (name, only plugins it made). Use when the user asks you "
        "to make/build/give yourself a plugin, skill or ability that doesn't exist yet."),
    "parameters": {"type": "OBJECT", "properties": {
        "action": {"type": "STRING", "description": "create | approve | revise | list | remove"},
        "idea": {"type": "STRING", "description": "what the plugin should do (or the change, for revise)"},
        "name": {"type": "STRING", "description": "the plugin's name (approve / revise / remove)"},
    }},
}
_CTX = None

GUIDE = """You write plugins for JARVIS, a Python 3.14 / PyQt6 desktop assistant (""" + ("Windows 11" if sys.platform == "win32" else "macOS") + """). A plugin is ONE Python file:
  PLUGIN = {"name": "snake_case", "description": "when the voice model should call it (and when NOT)",
            "parameters": {"type": "OBJECT", "properties": {"arg": {"type": "STRING", "description": "..."}}}}
  def run(parameters, player=None) -> str        # optional: a voice tool; return a short sentence to speak; never raise
Optional hooks (module level):
  PAGES = {"orb": "<name>.js"} or {"hub": ...}   # a page script (you supply it as page_js)
  def start(ctx) / def stop(ctx)                 # a service while enabled; GUI thread -- start threads for slow work
  def on_event(ctx, kind, *args)                 # kind "transcript": args (who "user"|"jarvis", text)
ctx: ctx.say(text) asks JARVIS to speak; ctx.log(text); ctx.data_dir (a Path for your files); ctx.state (dict);
ctx.gui(fn) runs fn on the GUI thread; ctx.call(page, fn, *args) calls fn(ctx, ...args) in your page script; ctx.win.orb
is the floating orb. Keep `ctx` from start(ctx) in a module global if run() needs it.
Page script: JP.register("<name>", {enable(ctx){}, disable(ctx){}, frame(ctx, t, dt, s){ return busy }, <fn>(ctx, ...){}});
page ctx has THREE, scene, rig, R (the reactor; R.parts: core, heart, shield, spin, vringU...), cam, renderer; s has
color, energy, level, amp, mode. Clean up everything you add in disable().
Rules: stdlib + numpy + PyQt6 + urllib only; keyless public APIs only; store data under ctx.data_dir or
~/Documents/JARVIS; NEVER touch JARVIS's own files, settings or keys; no subprocess/shell unless the idea truly needs it
(e.g. """ + ("powershell" if sys.platform == "win32" else "osascript") + """); no eval/exec; handle every error and return a friendly sentence; under 300 lines; clean, commented."""


def _made(ctx) -> dict:
    try:
        return json.loads((ctx.data_dir / "made.json").read_text())
    except (OSError, ValueError):
        return {}


def _save_made(ctx, d: dict) -> None:
    (ctx.data_dir / "made.json").write_text(json.dumps(d, indent=1))


def screen(code: str, js: str = "") -> tuple[list[str], list[str]]:
    """-> (refusals, capabilities to disclose). Refusals block the plugin."""
    from actions.self_dev import forbidden_in
    hard = list(forbidden_in(code, hard_only=True))
    soft = sorted(set(forbidden_in(code)) - set(hard))
    try:
        tree = ast.parse(code)
    except SyntaxError as exc:
        return [f"syntax error: {exc}"], soft
    for node in ast.walk(tree):
        mods = [a.name for a in node.names] if isinstance(node, ast.Import) else \
               [node.module or ""] if isinstance(node, ast.ImportFrom) else []
        for m in mods:
            if any(m == b or m.startswith(b + ".") for b in BANNED_IMPORTS):
                hard.append(f"importing {m}")
    if re.search(r"__file__\)?\.(resolve\(\)\.)?parent\.parent|['\"]Mark-LII|config/|api_keys", code):
        hard.append("reaching into JARVIS's own files")
    for pat in JS_BANNED:
        if js and re.search(pat, js):
            hard.append(f"page script uses {pat.strip(chr(92)).split('(')[0]}")
    if re.search(r"urllib|requests|http\.client", code):
        soft.append("internet access")
    return sorted(set(hard)), sorted(set(soft))


def trial(path: Path) -> tuple[bool, str]:
    """Import it once in an isolated interpreter and validate it like the loader."""
    probe = ("import sys; sys.path.insert(0, %r)\nimport importlib.util as u\nfrom core.plugin_loader import _validate\n"
             "s = u.spec_from_file_location('plugins.trial', %r); m = u.module_from_spec(s); s.loader.exec_module(m)\n"
             "r = _validate(m, %r); print('OK' if r.valid else 'BAD', r.name, r.error)") % (str(BASE), str(path), path.name)
    try:
        r = subprocess.run([sys.executable, "-I", "-c", probe], capture_output=True, text=True, timeout=25, cwd=str(BASE))
    except subprocess.TimeoutExpired:
        return False, "it hung while loading"
    out = (r.stdout or "").strip().splitlines()
    if r.returncode == 0 and out and out[-1].startswith("OK"):
        return True, ""
    return False, ((out[-1] if out else "") + " " + (r.stderr or "")[-300:]).strip()


def generate(idea: str, taken: set[str], previous: str = "", fix: str = "") -> dict:
    d = S.llm_json(GUIDE + "\n\nReturn JSON only: {\"name\": \"snake_case\", \"summary\": \"one line\", \"code\": \"<the .py>\", "
                   "\"page\": \"orb|hub|\" , \"page_js\": \"<script or empty>\"}.\n"
                   f"Names already taken: {', '.join(sorted(taken))}.\n"
                   + (f"Current version to change:\n{previous}\n" if previous else "")
                   + (f"The last attempt was rejected: {fix}\nFix that.\n" if fix else "")
                   + f"Plugin idea: {idea}", "code", max_tokens=16000)
    d["code"] = S.strip_fences(str(d.get("code") or ""))
    d["page_js"] = S.strip_fences(str(d.get("page_js") or "")) if d.get("page_js") else ""
    return d


def _taken() -> set[str]:
    core = set(re.findall(r'"name":\s*"([a-z_]+)"', (BASE / "main.py").read_text()))
    return core | {p.stem for p in PLUGINS.glob("*.py")}


def create(ctx, idea: str, name: str = "", previous: str = "") -> str:
    taken = _taken() - ({name} if name else set())
    fix, d = "", {}
    for _ in range(3):                                  # the model gets two chances to fix a rejection
        d = generate(idea, taken, previous, fix)
        n = str(d.get("name") or "").lower()
        if name:
            n = name
        if not NAME_RE.match(n) or n in taken:
            fix = f"the name '{n}' is invalid or taken"
            continue
        d["name"] = n
        d["code"] = re.sub(r'("name"\s*:\s*")[^"]+(")', rf'\g<1>{n}\2', d["code"], count=1)
        hard, soft = screen(d["code"], d["page_js"])
        if hard:
            fix = "it used things plugins may not: " + "; ".join(hard)
            continue
        pend = PLUGINS / f"_pending_{n}.py"
        pend.write_text(f"# Made by JARVIS (plugin_creator), {datetime.now():%Y-%m-%d %H:%M}: {d.get('summary', '')}\n" + d["code"])
        if d["page_js"]:
            page = d.get("page") if d.get("page") in ("orb", "hub") else "orb"
            js = PLUGINS / "web" / f"{n}.js"
            js.write_text(d["page_js"])
            if "PAGES" not in d["code"]:
                pend.write_text(pend.read_text() + f'\n\nPAGES = {{"{page}": "{n}.js"}}\n')
        ok, err = trial(pend)
        if not ok:
            fix = f"it failed to load: {err[:300]}"
            pend.unlink(missing_ok=True)
            continue
        made = _made(ctx)
        made[n] = {"summary": str(d.get("summary") or ""), "capabilities": soft, "idea": idea, "approved": False,
                   "created": datetime.now().isoformat(timespec="minutes")}
        _save_made(ctx, made)
        caps = f" It needs: {', '.join(soft)}." if soft else ""
        return (f"I wrote the plugin '{n}': {d.get('summary', '')}.{caps} It's OFF until you approve it -- tell the user "
                f"to say 'approve the {n} plugin' (they'll confirm with {OWNER_CHECK}).")
    return f"I couldn't write a safe, working plugin for that ({fix[:160]})."


def _activate(ctx, name: str) -> str:
    from core import plugin_host
    from memory.config_manager import save_plugin_enabled
    pend, live = PLUGINS / f"_pending_{name}.py", PLUGINS / f"{name}.py"
    if pend.exists():
        hard, _soft = screen(pend.read_text())                # re-check: the file could have been edited since
        if hard:
            return f"Refused: the plugin now contains {', '.join(hard)}."
        if live.exists():
            shutil.copy2(live, ctx.data_dir / f"{name}.previous.py")
        pend.replace(live)
    if not live.exists():
        return f"There's no plugin called {name}."
    save_plugin_enabled(name, True)
    made = _made(ctx)
    made.setdefault(name, {})["approved"] = True
    _save_made(ctx, made)
    host = plugin_host.HOST
    rec = host.adopt(live) if host is not None else None
    if rec is not None and not rec.valid:
        return f"The plugin didn't load: {rec.error}"
    return f"The {name} plugin is live."


def start(ctx):
    global _CTX
    _CTX = ctx


def run(parameters, player=None):
    ctx = _CTX
    if ctx is None:
        return "The plugin creator isn't running."
    p = parameters or {}
    action = str(p.get("action") or "create").lower()
    name = str(p.get("name") or "").strip().lower().replace(" ", "_")
    made = _made(ctx)
    if action == "list":
        if not made:
            return "I haven't made any plugins yet."
        return "Plugins I made: " + "; ".join(f"{n} -- {m.get('summary', '')} ({'on' if m.get('approved') else 'waiting for approval'})"
                                              for n, m in made.items()) + "."
    if action == "approve":
        name = name or next((n for n, m in reversed(list(made.items())) if not m.get("approved")), "")
        if name not in made:
            return "Which plugin? I can only approve plugins I made."
        from core import confirm
        caps = made[name].get("capabilities") or []
        return confirm.request(f"plugin:{name}", f"Turn on the new '{name}' plugin",
                               (made[name].get("summary", "") + (f" · needs: {', '.join(caps)}" if caps else "")),
                               lambda: _activate(ctx, name))
    if action == "remove":
        if name not in made:
            return "I can only remove plugins I made."
        trash = ctx.data_dir / "trash"
        trash.mkdir(exist_ok=True)
        from memory.config_manager import save_plugin_enabled
        save_plugin_enabled(name, False)
        for f in (PLUGINS / f"{name}.py", PLUGINS / f"_pending_{name}.py", PLUGINS / "web" / f"{name}.js"):
            if f.exists():
                shutil.move(str(f), str(trash / f"{datetime.now():%Y%m%d%H%M%S}-{f.name}"))
        made.pop(name)
        _save_made(ctx, made)
        try:
            from core import plugin_host
            plugin_host.HOST and plugin_host.HOST.set_enabled(name, False)
        except Exception:
            pass
        return f"Removed the {name} plugin (kept a copy in its trash folder)."
    idea = str(p.get("idea") or "").strip()
    if not idea:
        return "What should the plugin do?"
    try:
        if action == "revise":
            if name not in made:
                return "I can only revise plugins I made."
            src = PLUGINS / f"_pending_{name}.py"
            src = src if src.exists() else PLUGINS / f"{name}.py"
            out = create(ctx, idea, name, src.read_text() if src.exists() else "")
            return out.replace("I wrote the plugin", "I rewrote the plugin")
        return create(ctx, idea)
    except Exception as exc:
        return f"The plugin creator hit a problem: {str(exc)[:160]}"
