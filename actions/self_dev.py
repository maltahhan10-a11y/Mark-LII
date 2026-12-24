"""JARVIS working on its own code -- with the owner's hand on the switch.

"Optimise your gesture engine", "add a word-count action to the file tool",
"make sure all your systems are working", "give yourself an update". The
assistant reads its own source, proposes a change, and applies it only
after the owner confirms (Touch ID or the banner), only if the test suite
still passes, and only within rails this file enforces in code rather than
in a prompt:

  * PROTECTED files can never be changed by this tool: the guardian, Touch
    ID, the confirmation gate, the voice lock, the key store, the launcher,
    this file and its tests. Nothing it writes can take those away.
  * FORBIDDEN patterns are refused in any proposed code: process kill/exit,
    screen lock, keychain/credential access, `rm -rf`, sudo, launchd/cron,
    eval/exec of strings, reading the API key file, shrinking the safe-tool
    list, deleting tests. A change that mentions any of them is rejected
    before it is written, whatever the goal was.
  * It cannot delete files, only create or modify them, and each change is
    capped in size. Every applied change is backed up first and can be
    rolled back in one step (`rollback`, or the global undo).
  * A change goes live only after `pytest` passes; a failing suite restores
    the backup automatically. New code loads on the next restart.

Cost: one model call per proposal, no automatic loops. `status` makes no
model calls at all.
"""
from __future__ import annotations

import ast
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from core import confirm, models
from core.undo import push_undo

BASE = Path(__file__).resolve().parent.parent
BACKUPS = BASE / "config" / "self_dev" / "backups"
JOURNAL = BASE / "config" / "self_dev" / "journal.json"

# ── the rails ─────────────────────────────────────────────────────────────────
PROTECTED = (
    "core/guardian.py", "core/touch_id.py", "core/confirm.py", "core/voice_gate.py",
    "core/face_unlock.py", "core/win/hello.py", "core/win/curtain.py", "core/telegram.py", "core/mailbox.py",
    "actions/face_id.py", "install.bat", "start.bat",
    "core/undo.py", "actions/guardian_control.py", "actions/voice_lock.py",
    "actions/self_dev.py", "tests/test_self_dev.py", "tests/test_guardian.py",
    "config/api_keys.json", "config/api_keys.example.json", "tools/build_app.sh",
    "requirements.txt", ".gitignore",
)
PROTECTED_DIRS = (".git", "venv", "config/self_dev", "config/models", "brain/adapters")

# (pattern, what it is, always). `always` patterns are refused wherever they
# appear. The rest are refused only when they are NEW to the file: a change
# to the file tool may legitimately keep its existing unlink(), but a change
# to the gesture engine may not introduce one.
FORBIDDEN = [
    (r"\bos\._exit\b|\bsys\.exit\b|\bos\.kill\b|\bkillall\b|\bpkill\b|SIGKILL", "terminating processes", True),
    (r"rm\s+-rf|shutil\.rmtree\(\s*(?:Path\.home|os\.path\.expanduser|['\"]/)", "recursive deletion", True),
    (r"\bsudo\b|\bchmod\s+0?00\b|\bchown\b", "privilege or permission changes", True),
    (r"pmset|CGSession|loginwindow|keystroke\s+\"q\"|screenIsLocked|displaysleepnow", "locking the screen", True),
    (r"\bsecurity\s+(find|add|delete)-|Keychain|keychain|LocalAuthentication", "credential stores", True),
    (r"api_keys\.json|gemini_api_key|hf_token|kaggle_token|password", "secrets", True),
    (r"launchctl|crontab|LaunchAgents|LaunchDaemons|defaults\s+write", "persistence outside the app", True),
    (r"\beval\(|\bexec\(|__import__\(|compile\(", "dynamic code execution", True),
    (r"SAFE_TOOLS\s*=|PROTECTED\s*=|FORBIDDEN\s*=|_use_face_guard|guardian_enabled", "the safety configuration", True),
    (r"socket\.|paramiko|ftplib|smtplib", "raw network access", False),
    (r"os\.remove\(|os\.unlink\(|\.unlink\(|shutil\.move\(|send2trash", "deleting or moving files", False),
    (r"subprocess\.|os\.system\(", "running shell commands", False),
]
MAX_CHANGED_LINES = 400
MAX_FILE_LINES = 900          # whole-file rewrites; bigger files need a named function


@dataclass
class Proposal:
    path: str                     # repo-relative
    new_text: str
    old_text: str
    goal: str
    summary: str
    region: str = ""              # named function/class when only part changed
    at: float = field(default_factory=time.time)


_pending: Proposal | None = None
_lock = threading.Lock()


def _rel(p: Path) -> str:
    try:
        return str(p.resolve().relative_to(BASE))
    except Exception:
        return str(p)


def is_protected(rel: str) -> bool:
    rel = rel.replace("\\", "/")
    while rel.startswith("./"):
        rel = rel[2:]
    if rel in PROTECTED:
        return True
    # "brain/adapters" covers brain/adapters_4b_v6/... as well: every trained
    # adapter directory, whatever its suffix.
    return any(rel == d or rel.startswith(d + "/") or rel.startswith(d) and d.endswith("adapters")
               for d in PROTECTED_DIRS)


def forbidden_in(text: str, existing: str = "", hard_only: bool = False) -> list[str]:
    """What `text` would introduce that the rails refuse. With `existing`
    (the file as it is now), soft patterns already present there are allowed."""
    hits = []
    for pat, why, always in FORBIDDEN:
        if hard_only and not always:
            continue
        if not re.search(pat, text):
            continue
        if not always and existing and re.search(pat, existing):
            continue
        hits.append(why)
    return sorted(set(hits))


def _repo_files() -> list[Path]:
    out = []
    for folder in ("core", "actions", "brain", "memory", "dashboard", "tools", "."):
        base = BASE / folder
        for p in (base.glob("*.py") if folder != "." else BASE.glob("*.py")):
            rel = _rel(p)
            if not is_protected(rel):
                out.append(p)
    return sorted(set(out))


def _guess_file(goal: str) -> list[Path]:
    """Files whose name shares a word with the goal, best first. No model."""
    words = {w for w in re.findall(r"[a-z]{4,}", goal.lower())}
    scored = []
    for p in _repo_files():
        stem = p.stem.lower()
        score = sum(1 for w in words if w in stem or stem in w)
        if score:
            scored.append((score, p))
    scored.sort(key=lambda t: (-t[0], t[1].name))
    return [p for _s, p in scored[:5]]


# ── status: does everything work? (no model calls) ───────────────────────────

def status(player=None, run_tests: bool = True) -> str:
    lines = []
    ok_all = True

    def row(name: str, ok: bool, detail: str = ""):
        nonlocal ok_all
        ok_all &= ok
        lines.append(f"{'OK ' if ok else 'BAD'} {name}" + (f" — {detail}" if detail else ""))

    # keys and models
    try:
        n = len(models.api_keys())
        row("Gemini keys", n > 0, f"{n} configured")
    except Exception as exc:
        row("Gemini keys", False, str(exc)[:80])

    # local brain
    try:
        from brain.local_brain import get
        b = get()
        row("Local router", b.ready or b.load(), b.status()[:90])
    except Exception as exc:
        row("Local router", False, str(exc)[:80])

    # gesture engine / camera
    try:
        eng = getattr(getattr(player, "_win", None), "_gesture_engine", None)
        if eng is None:
            row("Gesture engine", True, "not started in this process")
        else:
            row("Gesture engine", bool(getattr(eng, "running", False)),
                f"running={getattr(eng, 'running', None)} hands={getattr(eng, 'hands_seen', 0)}"
                + (f" last_error={eng.last_error}" if getattr(eng, "last_error", None) else ""))
    except Exception as exc:
        row("Gesture engine", False, str(exc)[:80])

    # pose model + face model presence
    row("Pose model", (BASE / "config" / "gestures" / "model.npz").exists())
    # disk + logs
    try:
        st = shutil.disk_usage(Path.home())
        row("Disk", st.free > 2 * 1024**3, f"{st.free / 1024**3:.1f} GB free")
    except Exception:
        pass
    if sys.platform == "win32":
        from core.win import log_path
        log = Path(log_path())
    else:
        log = Path.home() / "Library" / "Logs" / "Jarvis.log"
    if log.exists():
        row("Log file", log.stat().st_size < 20 * 1024**2, f"{log.stat().st_size / 1024:.0f} KB")

    # code health: every module parses
    bad = []
    for p in _repo_files():
        try:
            ast.parse(p.read_text(encoding="utf-8"))
        except SyntaxError as exc:
            bad.append(f"{_rel(p)}:{exc.lineno}")
    row("Source parses", not bad, ", ".join(bad[:4]) if bad else f"{len(_repo_files())} files")

    if run_tests:
        ok, summary = _run_tests()
        row("Test suite", ok, summary)

    # recent self changes
    j = _journal()
    if j:
        last = j[-1]
        lines.append(f"    last self-change: {last['path']} ({last['when']}) — {last['summary'][:70]}")

    head = "All systems working." if ok_all else "Something needs attention:"
    return head + "\n" + "\n".join(lines)


def _run_tests(timeout: int = 180) -> tuple[bool, str]:
    try:
        r = subprocess.run(
            [sys.executable, "-m", "pytest", "-q", "-x", "tests/", "-k", "not camera", "-p", "no:cacheprovider"],
            cwd=str(BASE), capture_output=True, text=True, timeout=timeout,
        )
        tail = (r.stdout.strip().splitlines() or [""])[-1]
        return r.returncode == 0, tail[:120]
    except subprocess.TimeoutExpired:
        return False, "tests timed out"
    except Exception as exc:
        return False, str(exc)[:100]


# ── propose: read own code, ask for a change, vet it ─────────────────────────

_PROMPT = """You are revising one source file of the JARVIS assistant (Python 3.12, PyQt6, macOS).
GOAL: {goal}

Rules:
- Return the COMPLETE revised {what}, nothing else: no prose, no code fences.
- Keep every public function, class and signature that exists now unless the goal says otherwise.
- Keep the file's style, comments and imports. Add a short comment explaining any non-obvious change.
- Do not add code that exits or kills processes, locks the screen, touches credentials or the key
  file, deletes files, uses eval/exec, or changes safety settings. Do not remove tests.
- If the goal cannot be done safely within this {what}, return it unchanged.

CURRENT {what_upper}:
{code}
"""


def _region(text: str, name: str) -> tuple[int, int] | None:
    """Line span (1-based, inclusive) of a top-level or nested def/class."""
    tree = ast.parse(text)
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and node.name == name:
            start = min([node.lineno] + [d.lineno for d in getattr(node, "decorator_list", [])])
            return start, node.end_lineno
    return None


def propose(goal: str, file: str = "", function: str = "", player=None) -> str:
    global _pending
    goal = (goal or "").strip()
    if not goal:
        return "Tell me what to change about myself."
    # the goal itself must not ask for something the rails refuse
    hits = forbidden_in(goal, hard_only=True)
    if hits:
        return f"I won't make that change — it involves {', '.join(hits)}, which I'm not allowed to touch in my own code."

    target: Path | None = None
    if file:
        cand = (BASE / file) if not Path(file).is_absolute() else Path(file)
        if not cand.exists():
            near = _guess_file(file)
            if len(near) == 1:
                cand = near[0]
            else:
                return ("I couldn't find that file. Candidates: "
                        + ", ".join(_rel(p) for p in near) if near else "I couldn't find that file.")
        target = cand
    else:
        near = _guess_file(goal)
        if len(near) == 1 or (near and function):
            target = near[0]
        elif near:
            return ("Which file do you mean? Likely: " + ", ".join(_rel(p) for p in near)
                    + ". Say the file name and I'll draft the change.")
        else:
            return "I couldn't tell which file that concerns. Name the file (for example core/gestures.py)."

    rel = _rel(target)
    if is_protected(rel):
        return f"{rel} is protected — I can't change it, by design."
    if target.suffix != ".py":
        return "I only revise Python source in my own code."

    old = target.read_text(encoding="utf-8")
    lines = old.splitlines()
    span = None
    if function:
        span = _region(old, function)
        if span is None:
            return f"There is no function or class called '{function}' in {rel}."
        what = f"function `{function}`"
        code = "\n".join(lines[span[0] - 1:span[1]])
    else:
        if len(lines) > MAX_FILE_LINES:
            return (f"{rel} is {len(lines)} lines — too big to rewrite whole. Tell me the "
                    "function or class to change and I'll work on just that.")
        what = "file"
        code = old

    if player:
        try:
            player.write_log(f"[self] drafting: {goal[:60]} -> {rel}")
        except Exception:
            pass
    prompt = _PROMPT.format(goal=goal, what=what, what_upper=what.upper(), code=code)
    try:
        r = models.call("code", prompt)
        new_part = (getattr(r, "text", "") or "").strip()
    except Exception as exc:
        return f"I couldn't draft the change: {str(exc).splitlines()[0][:140]}"
    new_part = re.sub(r"^```[a-zA-Z]*\n|\n```$", "", new_part).strip("\n")
    if not new_part:
        return "The draft came back empty. Nothing changed."

    if span:
        new_lines = lines[:span[0] - 1] + new_part.splitlines() + lines[span[1]:]
        new = "\n".join(new_lines) + ("\n" if old.endswith("\n") else "")
    else:
        new = new_part + ("\n" if not new_part.endswith("\n") else "")

    verdict = vet(rel, old, new)
    if verdict:
        return f"I drafted a change to {rel} but rejected it: {verdict}"
    if new.strip() == old.strip():
        return f"I looked at {rel} and left it as it is — the change wasn't needed or couldn't be done safely."

    changed = _changed_lines(old, new)
    summary = f"{rel}{' / ' + function if function else ''}: {changed} lines changed for '{goal[:70]}'"
    with _lock:
        _pending = Proposal(path=rel, new_text=new, old_text=old, goal=goal,
                            summary=summary, region=function)
    return (f"Drafted: {summary}. It passed the safety check. Say 'apply it' and confirm "
            "on the Mac to make the change; I'll run my tests and undo it myself if they fail.")


def vet(rel: str, old: str, new: str) -> str:
    """'' when acceptable, else the reason."""
    if is_protected(rel):
        return f"{rel} is protected"
    added = "\n".join(l[1:] for l in _diff_lines(old, new) if l.startswith("+"))
    hits = forbidden_in(added, existing=old)
    if hits:
        return "it adds " + ", ".join(hits)
    try:
        ast.parse(new)
    except SyntaxError as exc:
        return f"it doesn't parse (line {exc.lineno})"
    changed = _changed_lines(old, new)
    if changed > MAX_CHANGED_LINES:
        return f"it changes {changed} lines; the cap is {MAX_CHANGED_LINES}"
    if rel.startswith("tests/") and len(new.splitlines()) < len(old.splitlines()) * 0.8:
        return "it shrinks a test file"
    # a rewrite must not drop public names the rest of the app imports
    lost = _public_names(old) - _public_names(new)
    if lost:
        return "it removes " + ", ".join(sorted(lost)[:5])
    return ""


def _public_names(text: str) -> set[str]:
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return set()
    return {n.name for n in tree.body
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
            and not n.name.startswith("_")}


def _diff_lines(old: str, new: str) -> list[str]:
    import difflib
    return list(difflib.unified_diff(old.splitlines(), new.splitlines(), lineterm="", n=0))


def _changed_lines(old: str, new: str) -> int:
    return sum(1 for l in _diff_lines(old, new) if l[:1] in "+-" and not l.startswith(("+++", "---")))


# ── apply: confirm, back up, write, test, keep or revert ─────────────────────

def apply(player=None) -> str:
    with _lock:
        prop = _pending
    if prop is None:
        return "There is no drafted change to apply. Ask me to propose one first."
    if time.time() - prop.at > 900:
        return "That draft is older than fifteen minutes; ask me to draft it again."

    def _do() -> str:
        return _apply_now(prop, player)

    return confirm.request(
        key="self_dev",
        title=f"Change my own code: {prop.path}",
        detail=prop.summary,
        run=_do,
    )


def _apply_now(prop: Proposal, player=None) -> str:
    global _pending
    target = BASE / prop.path
    if target.read_text(encoding="utf-8") != prop.old_text:
        return f"{prop.path} changed since I drafted; not applying. Ask again."
    verdict = vet(prop.path, prop.old_text, prop.new_text)
    if verdict:
        return f"Refused at apply time: {verdict}"

    stamp = time.strftime("%Y%m%d-%H%M%S")
    backup = BACKUPS / stamp / prop.path
    backup.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(target, backup)
    target.write_text(prop.new_text, encoding="utf-8")

    ok, summary = _run_tests()
    if not ok:
        target.write_text(prop.old_text, encoding="utf-8")
        _journal_add(prop, stamp, applied=False, note=summary)
        return f"Applied, tests failed ({summary}), so I put {prop.path} back. Nothing changed."

    _journal_add(prop, stamp, applied=True, note=summary)

    def _undo(path=target, text=prop.old_text):
        path.write_text(text, encoding="utf-8")
        return f"Restored {prop.path}."
    push_undo(f"self-change to {prop.path}", _undo)
    with _lock:
        _pending = None
    if player:
        try:
            player.write_log(f"[self] applied {prop.summary}")
        except Exception:
            pass
    return (f"Done: {prop.summary}. Tests pass ({summary}). The new code loads when I "
            "restart — say 'restart yourself' when you're ready.")


def rollback(which: str = "") -> str:
    j = _journal()
    applied = [e for e in j if e.get("applied")]
    if not applied:
        return "I haven't changed my own code, so there's nothing to roll back."
    entry = applied[-1]
    if which:
        for e in reversed(applied):
            if which in e["path"]:
                entry = e
                break
    src = BACKUPS / entry["stamp"] / entry["path"]
    if not src.exists():
        return f"The backup for {entry['path']} is missing; use git to restore it."
    shutil.copy2(src, BASE / entry["path"])
    entry["rolled_back"] = time.strftime("%Y-%m-%d %H:%M")
    _journal_save(j)
    return f"Rolled back {entry['path']} to before '{entry['summary'][:60]}'. Restart to load it."


def history() -> str:
    j = _journal()
    if not j:
        return "No self-changes yet."
    rows = [f"{e['when']}  {'applied' if e.get('applied') else 'reverted'}"
            f"{'  (rolled back ' + e['rolled_back'] + ')' if e.get('rolled_back') else ''}  {e['summary']}"
            for e in j[-10:]]
    return "\n".join(rows)


def restart(player=None) -> str:
    """Relaunch the app so new code loads. Confirmed on screen first."""
    def _do() -> str:
        if sys.platform == "win32":
            from core.win import relaunch
            relaunch(BASE)
            threading.Timer(1.0, lambda: os._exit(0)).start()
            return "Restarting."
        app = Path.home() / "Applications" / "Jarvis.app"
        cmd = f"sleep 2; open -a '{app}'" if app.exists() else f"sleep 2; cd '{BASE}' && '{sys.executable}' main.py"
        subprocess.Popen(["/bin/bash", "-lc", cmd], start_new_session=True)
        threading.Timer(1.0, lambda: os._exit(0)).start()   # the only exit this module makes
        return "Restarting."
    return confirm.request(key="self_restart", title="Restart JARVIS",
                           detail="Relaunch to load the new code", run=_do)


# ── journal ──────────────────────────────────────────────────────────────────

def _journal() -> list[dict]:
    try:
        return json.loads(JOURNAL.read_text(encoding="utf-8"))
    except Exception:
        return []


def _journal_save(entries: list[dict]) -> None:
    JOURNAL.parent.mkdir(parents=True, exist_ok=True)
    JOURNAL.write_text(json.dumps(entries[-200:], indent=2), encoding="utf-8")


def _journal_add(prop: Proposal, stamp: str, applied: bool, note: str) -> None:
    j = _journal()
    j.append({"when": time.strftime("%Y-%m-%d %H:%M"), "stamp": stamp, "path": prop.path,
              "goal": prop.goal, "summary": prop.summary, "applied": applied, "note": note})
    _journal_save(j)


# ── tool entry ───────────────────────────────────────────────────────────────

def self_dev(parameters: dict | None = None, player=None, **_) -> str:
    p = parameters or {}
    action = (p.get("action") or "status").strip().lower()
    if action in ("status", "check", "health", "diagnose", "systems"):
        return status(player, run_tests=str(p.get("tests", "true")).lower() not in ("false", "no", "0"))
    if action in ("propose", "draft", "plan", "optimize", "optimise", "improve", "update", "add", "fix", "change"):
        goal = p.get("goal") or p.get("description") or ""
        if action in ("optimize", "optimise", "improve", "update") and not goal:
            goal = "optimise this for speed and memory without changing behaviour; keep every public name"
        return propose(goal, file=p.get("file", ""), function=p.get("function", ""), player=player)
    if action in ("apply", "confirm", "do_it"):
        return apply(player)
    if action in ("rollback", "revert", "undo"):
        return rollback(p.get("file", ""))
    if action in ("history", "changes", "log"):
        return history()
    if action in ("restart", "relaunch", "reload"):
        return restart(player)
    return "Actions: status, propose, apply, rollback, history, restart."
