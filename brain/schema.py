"""The tool schema, read out of main.py without importing it.

`TOOL_DECLARATIONS` is the single honest description of everything JARVIS
can do -- 37 tools, their actions and their parameters -- and it is already
maintained, because the live session would break if it drifted. Training the
local model on a hand-written copy of it would guarantee the two disagree
within a fortnight, so this reads the real thing.

It is read by parsing rather than importing because importing main.py drags
in Qt, mediapipe, the camera and an API key, none of which a data pipeline
should need.
"""
from __future__ import annotations

import re

import ast
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
MAIN = BASE_DIR / "main.py"


def _literal(node):
    """ast.literal_eval, but tolerant of the f-strings and concatenations a
    hand-maintained declaration list picks up over time."""
    try:
        return ast.literal_eval(node)
    except Exception:
        if isinstance(node, ast.JoinedStr):          # f-string: keep the parts
            return "".join(p.value for p in node.values
                           if isinstance(p, ast.Constant))
        return None


def declarations(path: Path | None = None) -> list[dict]:
    """Every tool declaration, as plain dicts."""
    tree = ast.parse((path or MAIN).read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Assign)
                and getattr(node.targets[0], "id", "") == "TOOL_DECLARATIONS"):
            continue
        out = []
        for entry in node.value.elts:
            if not isinstance(entry, ast.Dict):
                continue
            d = {}
            for k, v in zip(entry.keys, entry.values):
                key = _literal(k)
                if key == "parameters" and isinstance(v, ast.Dict):
                    d[key] = _params(v)
                else:
                    d[key] = _literal(v)
            if d.get("name"):
                out.append(d)
        return out
    return []


def _params(node: ast.Dict) -> dict:
    out = {}
    for k, v in zip(node.keys, node.values):
        key = _literal(k)
        if key == "properties" and isinstance(v, ast.Dict):
            props = {}
            for pk, pv in zip(v.keys, v.values):
                name = _literal(pk)
                spec = {}
                if isinstance(pv, ast.Dict):
                    for sk, sv in zip(pv.keys, pv.values):
                        spec[_literal(sk)] = _literal(sv)
                props[name] = spec
            out[key] = props
        else:
            out[key] = _literal(v)
    return out


def actions_for(tool: dict) -> list[str]:
    """The action names a tool accepts.

    Most tools funnel everything through one `action` parameter whose
    description is a pipe-separated menu ("list | add | complete"). That menu
    is the label set worth training on, so it is pulled out rather than left
    inside prose.
    """
    props = (tool.get("parameters") or {}).get("properties") or {}
    desc = (props.get("action") or {}).get("description") or ""
    if "|" not in desc:
        return []
    # Parenthesised notes and "-- explanation" tails are prose, not names.
    # Cutting the string at the first "(" (the old rule) lost everything
    # after "undo (default)".
    head = re.sub(r"\([^)]*\)", " ", desc)
    ident = re.compile(r"^[a-z][a-z0-9_]*$")
    out: list[str] = []
    for i, seg in enumerate(head.split("|")):
        if i == 0 and ":" in seg:
            seg = seg.rsplit(":", 1)[1]          # "pick one of: volume_up"
        seg = re.split(r"\s[—–-]\s|—", seg)[0]  # "list — show what..."
        words = seg.split()
        if not words:
            continue
        # A segment with prose in it is "<action> <prose>: <action>" -- the
        # end of one line and the start of the next. Both ends may be
        # actions. Dropping such segments whole lost summarize, test...
        cands = [words[-1]]
        if i > 0 and len(words) > 1:
            cands.insert(0, words[0])
        for c in cands:
            c = c.rstrip(":").strip()
            if ident.match(c) and c not in out:
                out.append(c)
    return out


def summary() -> str:
    tools = declarations()
    lines = [f"{len(tools)} tools"]
    for t in tools:
        acts = actions_for(t)
        props = list(((t.get("parameters") or {}).get("properties") or {}).keys())
        lines.append(f"  {t['name']:20s} {len(acts):>3} actions  params: {','.join(props[:5])}")
    return "\n".join(lines)


if __name__ == "__main__":
    print(summary())
