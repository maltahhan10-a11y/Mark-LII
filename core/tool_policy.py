"""core/tool_policy.py -- one risk table for every tool the assistant can call.

A permission layer, not a tool: it classifies a call, checks an agent's
permissions against that classification, and redacts arguments before anything
is logged. It never executes a tool, imports main.py, or touches the network.
Pure stdlib, no Qt.

The four levels, ordered -- the highest matching level wins:

    SAFE       read-only or trivially reversible (status, weather, recall).
    MONITORED  limited side effects; allowed but logged (browser, screen reads).
    APPROVAL   sensitive or irreversible; a human must confirm (delete, send,
               shutdown). check() NEVER returns True for these: a boolean
               cannot grant what a human has to confirm. When the tool is in
               the agent's requires_approval_for the reason is
               "approval required" and the caller may show the confirm UI;
               otherwise the agent is not allowed to ask at all.
    BLOCKED    never allowed, for any agent.

This complements core/confirm.py rather than replacing it: the on-screen gate
is authoritative for shutdown / restart / toggle_wifi and stays the only way
those actually happen. The policy merely labels them APPROVAL so callers know
to route them through it.

DEFAULT_RISK is kept in sync with main.TOOL_DECLARATIONS by hand -- main.py is
heavy, so nothing here imports it. tests/test_tool_policy.py parses main.py
with ast and fails with the missing list if the two ever drift.
"""
from __future__ import annotations

import re

LEVELS = ("SAFE", "MONITORED", "APPROVAL", "BLOCKED")
_RANK = {level: i for i, level in enumerate(LEVELS)}

# What an unlisted (plugin, future, misspelled) tool gets. APPROVAL, not
# BLOCKED: a new tool should be usable after a human says yes, not silently
# dead -- but it must never be assumed harmless. unknown_tools() reports them.
UNKNOWN_RISK = "APPROVAL"

MAX_ARG_LEN = 200
_SECRET_KEY_RE = re.compile(r"(key|token|secret|password|api_key)", re.IGNORECASE)
_MAX_REDACT_DEPTH = 4

# One entry per tool in main.TOOL_DECLARATIONS (parity asserted by the tests).
DEFAULT_RISK: dict[str, str] = {
    # -- SAFE: read-only or trivially reversible --------------------------
    "web_search": "SAFE",              # read-only lookup; the network gate applies
    "system_status": "SAFE",
    "weather_report": "SAFE",
    "youtube_video": "SAFE",           # playback/summaries only; no data mutation
    "close_camera": "SAFE",            # turning the camera OFF is never the risk
    "highlight": "SAFE",               # reads the current selection
    "quick_link": "SAFE",              # opens an https page in the user's browser
    "flights": "SAFE",                 # opens a search; never books
    "media": "SAFE",
    "cameras": "SAFE",                 # official public feeds on the globe
    "world": "SAFE",                  # read-only live data + hub view
    "public_data": "SAFE",
    "hub_control": "SAFE",             # shows/hides the dashboard window
    "orb_control": "SAFE",             # cosmetic orb visibility
    "timer": "SAFE",                  # in-process, cancellable scheduler state
    "journal": "SAFE",                 # reads the local conversation journal
    "recall_memory": "SAFE",           # local read of stored facts
    "undo": "SAFE",                    # reverses the assistant's own changes
    "maps": "SAFE",                    # reads; saving a place escalates below
    "home_assistant": "SAFE",          # reads device state; writes escalate
    "todoist_control": "SAFE",         # reads tasks; writes escalate
    "apple_notes": "SAFE",             # reads notes; create_note escalates
    "apple_native": "SAFE",            # reads calendar/mail; drafts escalate
    "apple_reminders": "SAFE",         # reads reminders; writes escalate

    # -- MONITORED: limited side effects, allowed but logged ---------------
    "mac_app": "MONITORED",            # opens and quits apps; quitting keeps the app's own save question
    "open_app": "MONITORED",           # launches arbitrary local processes
    "reminder": "MONITORED",           # persistent OS scheduler entry
    "screen_share": "MONITORED",       # a live view of the screen
    "screen_process": "MONITORED",     # reads the screen or camera
    "computer_settings": "MONITORED",  # reversible settings; power escalates
    "browser_control": "MONITORED",
    "file_controller": "MONITORED",    # destructive actions escalate
    "create_document": "MONITORED",    # writes files and opens them
    "self_dev": "MONITORED",           # apply/restart escalate
    "desktop_control": "MONITORED",
    "code_helper": "MONITORED",        # run/build also need can_execute
    "dev_agent": "MONITORED",          # writes and runs a whole project
    "computer_control": "MONITORED",   # types/clicks anywhere; needs can_execute
    "game_updater": "MONITORED",       # installs games; shutdown escalates
    "manage_monitor": "MONITORED",     # persists background monitoring topics
    "voice_lock": "MONITORED",         # off/forget escalate (weaken the lock)
    "guardian": "MONITORED",           # unlock escalates to APPROVAL
    "screen_agent": "MONITORED",       # do escalates unless approved=true
    "sketchlab": "MONITORED",          # writes the shared page, may read screen
    "routine": "MONITORED",            # creates/schedules saved routines
    "face_id": "MONITORED",            # camera + saved identity profiles
    "imessage": "MONITORED",           # reads messages; send escalates
    "improvise": "MONITORED",          # propose only; send escalates
    "my_gestures": "MONITORED",        # what a gesture runs is asked about when it runs
    "change_voice": "SAFE",
    "gesture_learn": "MONITORED",      # records webcam biometrics
    "save_memory": "MONITORED",        # persistent personal-data write
    "watch": "MONITORED",              # continuous screen/transcript read
    "phone": "MONITORED",              # call/facetime/shortcut escalate
    "file_processor": "MONITORED",     # transforms files; run escalates

    # -- APPROVAL: sensitive or irreversible -------------------------------
    "send_message": "APPROVAL",        # sends as the user; cannot be unsent
    "shutdown_jarvis": "APPROVAL",     # ends the session

    # -- BLOCKED: none of the core tools -----------------------------------
    # Nothing declared today exists to shell out with model-supplied commands
    # or read credentials: code_helper/dev_agent/computer_control do execute
    # or type, but that is the product's explicit job and they are held by
    # MONITORED + the can_execute gate instead. BLOCKED is reserved for plugin
    # or future tools of that shape. Unknown tools default to APPROVAL, never
    # BLOCKED, so a new tool is usable after review instead of silently dead.
}

# -- Arg-aware escalations --------------------------------------------------
# (tool, argument, accepted values, level). `values` is a frozenset, or None
# to match any value. Rules may only RAISE a tool's level above DEFAULT_RISK:
# risk_of() takes the maximum, so a careless rule can never make a dangerous
# tool safer. String values are stripped and lower-cased before matching.
ESCALATIONS: tuple[tuple[str, str, frozenset | None, str], ...] = (
    # Files: deletion, moves and overwrites are not one-click undoable.
    ("file_controller", "action",
     frozenset({"delete", "move", "rename", "write"}), "APPROVAL"),
    # A mass reorganisation touches many files at once even though each move
    # is undoable -- one question beats fifty surprises.
    ("file_controller", "action", frozenset({"organize"}), "APPROVAL"),
    # Power actions: core/confirm.py also gates these on screen; the policy
    # only labels them, the gate stays authoritative.
    ("computer_settings", "action",
     frozenset({"shutdown", "restart", "toggle_wifi"}), "APPROVAL"),
    # computer_control type/hotkey deliberately stays MONITORED: it is the
    # direct-input tool and can_execute is the real gate.
    ("self_dev", "action", frozenset({"apply", "restart"}), "APPROVAL"),
    ("guardian", "action", frozenset({"unlock"}), "APPROVAL"),
    ("imessage", "action", frozenset({"send"}), "APPROVAL"),
    ("improvise", "action", frozenset({"send"}), "APPROVAL"),
    ("phone", "action", frozenset({"call", "facetime", "shortcut"}), "APPROVAL"),
    ("home_assistant", "action",
     frozenset({"turn_on", "turn_off", "set_brightness", "set_temperature"}),
     "APPROVAL"),
    ("todoist_control", "action", frozenset({"add_task", "complete_task"}), "APPROVAL"),
    ("voice_lock", "action", frozenset({"off", "forget"}), "APPROVAL"),
    ("face_id", "action", frozenset({"forget"}), "APPROVAL"),
    ("gesture_learn", "action", frozenset({"forget"}), "APPROVAL"),
    ("file_processor", "action", frozenset({"run"}), "APPROVAL"),  # executes the file
    ("routine", "action", frozenset({"delete"}), "APPROVAL"),
    ("apple_reminders", "action", frozenset({"delete"}), "APPROVAL"),
    ("desktop_control", "action", frozenset({"clean"}), "APPROVAL"),
    # A "shut down when the download finishes" checkbox is a shutdown.
    ("game_updater", "shutdown_when_done", frozenset({True}), "APPROVAL"),
    # Local saves and drafts stay below APPROVAL: reversible, no one is
    # contacted, nothing is sent.
    ("maps", "action", frozenset({"save_place", "delete_place"}), "MONITORED"),
    ("apple_notes", "action", frozenset({"create_note"}), "MONITORED"),
    ("apple_native", "action", frozenset({"calendar_create", "mail_draft"}), "MONITORED"),
    ("apple_reminders", "action", frozenset({"add", "complete"}), "MONITORED"),
    ("desktop_control", "action", frozenset({"organize"}), "MONITORED"),
)

# -- Capability gates -------------------------------------------------------
# Tool -> action names that count as a WRITE (None = every call writes).
WRITE_ACTIONS: dict[str, frozenset | None] = {
    "file_controller": frozenset({"create_file", "create_folder", "write",
                                  "move", "rename", "delete", "organize", "copy"}),
    "code_helper": frozenset({"write", "edit", "build", "auto"}),
    "dev_agent": None,
    "self_dev": None,          # propose drafts code, apply rewrites the source
    "desktop_control": frozenset({"organize", "clean"}),
}

# Tool -> actions that RUN code with the user's privileges (None = always).
EXECUTE_ACTIONS: dict[str, frozenset | None] = {
    "code_helper": frozenset({"run", "build", "auto"}),
    "dev_agent": None,
    "computer_control": None,  # types/clicks/hotkeys anywhere
    "file_processor": frozenset({"run"}),
    # "harness" is the internal agentic loop, not a declared voice tool; if a
    # plugin ever exposes it by that name it is execution. Unknown names
    # already start at APPROVAL.
    "harness": None,
}

# Tool -> actions that reach the outside world (None = always).
NETWORK_ACTIONS: dict[str, frozenset | None] = {
    "web_search": None,
    "browser_control": None,
    "weather_report": None,
    "world": None,
    "public_data": None,
    "maps": None,
    "youtube_video": None,
    "game_updater": None,
    "manage_monitor": None,
    "send_message": None,
    "imessage": None,
    "improvise": None,
    "phone": None,
    "home_assistant": None,
    "todoist_control": None,
    "dev_agent": None,                     # installs dependencies
    "face_id": frozenset({"lookup_me"}),    # the one action that web-searches
}

_unknown_seen: set[str] = set()


def _raise_to(current: str, candidate: str) -> str:
    """The higher of two levels -- escalations can never lower risk."""
    if _RANK.get(candidate, 0) > _RANK.get(current, 0):
        return candidate
    return current


def _matches(table: dict[str, frozenset | None], tool: str,
             args: dict | None) -> bool:
    if tool not in table:
        return False
    actions = table[tool]
    if actions is None:
        return True
    action = (args or {}).get("action")
    return isinstance(action, str) and action.strip().lower() in actions


def risk_of(tool: str, args: dict | None = None) -> str:
    """Effective risk of one call: DEFAULT_RISK raised by any matching rule."""
    name = str(tool or "")
    base = DEFAULT_RISK.get(name)
    if base is None:
        _unknown_seen.add(name)
        base = UNKNOWN_RISK
    level = base
    a = args if isinstance(args, dict) else {}
    for rule_tool, arg, values, rule_level in ESCALATIONS:
        if rule_tool != name:
            continue
        value = a.get(arg)
        if value is None:
            continue
        if isinstance(value, str):
            value = value.strip().lower()
        try:
            hit = values is None or value in values
        except TypeError:          # unhashable arg value vs a set of values
            hit = False
        if hit:
            level = _raise_to(level, rule_level)
    # screen_agent "do" takes over the machine: a human confirms unless the
    # user already said yes (approved=true). The floor keeps this from ever
    # dropping below the tool's default.
    if name == "screen_agent" and a.get("action") == "do":
        level = _raise_to(level, "MONITORED" if a.get("approved") is True
                          else "APPROVAL")
    return level


def check(agent: dict, tool: str, args: dict | None = None) -> tuple[bool, str]:
    """Can this agent call this tool with these args? (allowed, reason).

    Deny wins. An APPROVAL-level call is never allowed here; the reason says
    whether the agent may ask for approval at all. Fail closed: a missing
    permission means no.
    """
    level = risk_of(tool, args)
    if level == "BLOCKED":
        return False, f"{tool} is blocked by policy"

    agent = agent if isinstance(agent, dict) else {}
    perms = agent.get("permissions") or {}
    max_risk = perms.get("max_risk") or "SAFE"
    if _RANK.get(max_risk, 0) < _RANK[level]:
        return False, f"{tool} needs {level}; agent allows at most {max_risk}"

    for entry in agent.get("tools") or []:
        if (isinstance(entry, dict) and entry.get("name") == tool
                and entry.get("granted") is False):
            return False, f"{tool} is not granted to this agent"

    if _matches(WRITE_ACTIONS, tool, args) and not perms.get("can_write", False):
        return False, f"{tool} may write; agent lacks can_write"
    if _matches(EXECUTE_ACTIONS, tool, args) and not perms.get("can_execute", False):
        return False, f"{tool} may execute code; agent lacks can_execute"
    if _matches(NETWORK_ACTIONS, tool, args) and not perms.get("can_network", False):
        return False, f"{tool} uses the network; agent lacks can_network"

    if level == "APPROVAL":
        if tool in set(perms.get("requires_approval_for") or []):
            return False, f"approval required for {tool}"
        return False, f"approval not permitted for {tool} on this agent"
    return True, f"allowed ({level})"


def needs_approval(agent: dict, tool: str, args: dict | None = None) -> bool:
    """True when the call is only waiting on a human confirmation.

    False when it is allowed outright, for BLOCKED tools, or when the agent
    is not permitted to request approval in the first place.
    """
    allowed, reason = check(agent, tool, args)
    return not allowed and reason == f"approval required for {tool}"


def unknown_tools(names=None) -> list[str]:
    """Tools with no DEFAULT_RISK entry.

    With `names`, checks that list. Without, returns every unknown name seen
    by risk_of() so far -- the orchestrator can log them for review.
    """
    if names is None:
        return sorted(_unknown_seen)
    return sorted({str(n) for n in names if str(n) not in DEFAULT_RISK})


def _redact_value(value, depth: int):
    if isinstance(value, str):
        if len(value) <= MAX_ARG_LEN:
            return value
        return value[:MAX_ARG_LEN] + f"... [{len(value)} chars]"
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    if depth < _MAX_REDACT_DEPTH and isinstance(value, dict):
        return redact_args(value, depth + 1)
    if depth < _MAX_REDACT_DEPTH and isinstance(value, (list, tuple)):
        return [_redact_value(v, depth + 1) for v in value]
    text = repr(value)
    return text if len(text) <= MAX_ARG_LEN else text[:MAX_ARG_LEN] + "..."


def redact_args(args: dict | None, _depth: int = 0) -> dict:
    """A log-safe copy of tool arguments: secrets masked, long values cut.

    Key matching is deliberately broad ("key" also hides "keys"): over-
    masking is harmless, leaking a credential is not.
    """
    if not isinstance(args, dict):
        return {}
    out = {}
    for key, value in args.items():
        if _SECRET_KEY_RE.search(str(key)):
            out[key] = "***REDACTED***"
        else:
            out[key] = _redact_value(value, _depth)
    return out


def describe() -> str:
    """Human-readable policy table for status screens and debugging."""
    lines = [f"Tool risk policy -- {len(DEFAULT_RISK)} core tools "
             f"(unknown tools default to {UNKNOWN_RISK})"]
    for level in LEVELS:
        names = sorted(t for t, lvl in DEFAULT_RISK.items() if lvl == level)
        lines.append(f"  {level:<9} ({len(names):2d}): " + (", ".join(names) or "-"))
    lines.append("Arg-aware escalations (raise-only):")
    for tool, arg, values, level in ESCALATIONS:
        what = "any" if values is None else ", ".join(sorted(str(v) for v in values))
        lines.append(f"  {tool}.{arg} in {{{what}}} -> {level}")
    lines.append("  screen_agent.action=do -> APPROVAL unless approved=true")
    lines.append("Unknown tools are reported by unknown_tools() and never trusted.")
    return "\n".join(lines)
