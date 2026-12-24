"""The skill registry: what JARVIS can do, described for a small model.

A skill is a thin, named view of a tool he already has: "volume_set" is
computer_settings with action=volume_set. The tool does the work and keeps its
safeguards; the skill gives a model one clear line, a few phrases, and
arguments simple enough to check in code (text, numbers, short fixed lists).
"""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Arg:
    name: str
    about: str = ""
    kind: str = "text"                              # text | number | choice
    choices: tuple[str, ...] = ()
    required: bool = True

    def schema(self) -> dict:
        if self.kind == "choice":
            return {"enum": list(self.choices), "description": self.about}
        return {"type": "number" if self.kind == "number" else "string", "description": self.about}


@dataclass(frozen=True)
class Skill:
    name: str
    about: str
    tool: str
    fixed: dict = field(default_factory=dict)       # arguments that never change (the action)
    args: tuple[Arg, ...] = ()
    examples: tuple[str, ...] = ()
    reply: str = "sound"                            # sound: done is enough | answer: the result is the point
    rename: dict = field(default_factory=dict)      # skill argument -> tool argument

    def call(self, args: dict) -> tuple[str, dict]:
        """(tool, its arguments) for checked skill arguments."""
        return self.tool, {**self.fixed, **{self.rename.get(k, k): v for k, v in args.items() if v not in (None, "")}}

    def line(self) -> str:
        sig = ", ".join(a.name + ("" if a.required else "?") for a in self.args)
        return f"{self.name}({sig}): {self.about}"

    def schema(self) -> dict:
        return {"type": "object", "title": self.name, "properties": {a.name: a.schema() for a in self.args},
                "order": [a.name for a in self.args], "required": [a.name for a in self.args if a.required]}


class BadCall(ValueError):
    """A model's answer that does not fit the skill. The text says why."""


def check(skill: Skill, args: dict) -> dict:
    """The arguments, cleaned, or BadCall. Nothing reaches a tool without passing here."""
    if not isinstance(args, dict):
        raise BadCall("arguments must be an object")
    out = {}
    for a in skill.args:
        v = args.get(a.name)
        if isinstance(v, str):
            v = v.strip()
            if v.lower() in ("", "none", "null", "unknown", "n/a", "not specified", "unspecified"):
                v = None
        if v is None:
            if a.required:
                raise BadCall(f"{a.name} is missing")
            continue
        if a.kind == "number":
            try:
                v = float(v)
            except (TypeError, ValueError):
                raise BadCall(f"{a.name} is not a number") from None
            v = int(v) if v == int(v) else v
        elif a.kind == "choice":
            v = str(v).lower()
            if v not in a.choices:
                raise BadCall(f"{a.name} must be one of {', '.join(a.choices)}")
        else:
            v = str(v)[:2000]
        out[a.name] = v
    return out


_skills: dict[str, Skill] = {}


def skills() -> dict[str, Skill]:
    if not _skills:
        from core.commands import book
        for s in book.SKILLS:
            if s.name in _skills:
                raise ValueError(f"two skills are called {s.name}")
            _skills[s.name] = s
    return _skills


def get(name: str) -> Skill | None:
    return skills().get(name)
