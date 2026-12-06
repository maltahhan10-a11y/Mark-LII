"""The skill library, from a voice command.

Skills are reusable instructions (SKILL.md, Agent Skills standard) kept out
of context until needed -- this plugin is the assistant's way in: list what
exists, match a request to a skill, and load one's full instructions into
the conversation. Loading is progressive on purpose; nothing is read until
asked for.

This is instructions only: no skill script is ever executed here.
"""
from __future__ import annotations

PLUGIN = {
    "name": "skill_library",
    "description": (
        "The assistant's own skill library (reusable procedures). action='list' "
        "shows available skills; 'match' with query finds the right one; 'load' "
        "with name pulls its full instructions into the conversation. Use when "
        "the user asks what you can do in depth, or a task matches a skill."),
    "parameters": {"type": "OBJECT", "properties": {
        "action": {"type": "STRING", "description": "list | match | load | check"},
        "query": {"type": "STRING", "description": "request text for match"},
        "name": {"type": "STRING", "description": "skill name for load"},
    }, "required": ["action"]},
}


def _lib():
    from core.skills import SkillLibrary
    return SkillLibrary()


def run(parameters, player=None):
    p = parameters or {}
    action = str(p.get("action") or "list").strip().lower()
    try:
        lib = _lib()
        if action == "list":
            rows = lib.index()
            if not rows:
                return ("The skill library is empty. Skills are folders with a "
                        "SKILL.md under skills/.")
            return "Skills: " + "; ".join(
                f"{r['name']} -- {r['description'][:80]}" for r in rows)
        if action == "match":
            query = str(p.get("query") or "").strip()
            if not query:
                return "What should I match the skills against?"
            rows = lib.discover_and_match(query, limit=5)
            if not rows:
                return "No skill matches that request."
            return "Best matches: " + "; ".join(
                f"{r['name']} (score {r.get('score', 0)}) -- {r['description'][:70]}"
                for r in rows)
        if action == "load":
            name = str(p.get("name") or "").strip()
            if not name:
                return "Which skill should I load?"
            return lib.format_for_prompt(name) or f"Skill '{name}' had no instructions."
        if action == "check":
            problems = lib.validate()
            return ("The skill library is healthy."
                    if not problems else "Skill problems: " + "; ".join(problems[:8]))
    except KeyError as e:
        return f"No such skill: {e}."
    except Exception as e:
        return f"The skill library could not run: {e}"
    return f"Unknown action '{action}'. Use list, match, load or check."
