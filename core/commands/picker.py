"""A small on-device model picks one skill and fills in its arguments.

The model sees only the shortlist, never all skills, and its answer is forced
into the shape of one of them, so a half-written or invented call cannot come
out. The arguments are still checked in code (registry.check): the right shape
is not the same as the right value.

Two models can do it: Apple's, which macOS already has in memory, and Gemma 4
E2B through MLX. On Windows Gemma answers in Apple's place (core/win/parts.py). tools/command_bench.py compares them; `skill_picker` in config
chooses (apple | gemma).
"""
from __future__ import annotations

import json
import threading
import time
from dataclasses import dataclass

from config import for_this_machine
from core import native
from core.commands import registry
from core.commands.addressed import remark

# What a sentence can be when it is not a command.
CHAT, QUESTION = "chat", "question"

INSTRUCTIONS = for_this_machine("""You turn one spoken sentence into one action for JARVIS, a voice assistant on the user's Mac.
Pick the single skill that does what the user asked and fill its arguments from their words.
Rules:
- Pick a skill only if the user is asking for that to happen now.
- "question": they want to know something general that needs no tool (a definition, advice, an opinion, maths).
- "chat": small talk, thinking aloud, feelings, thanks, or talking to somebody else.
- Copy names, titles and messages exactly as said. Do not invent details. Leave out what was not said.
- "big_task": the request needs several different steps.""")


@dataclass
class Choice:
    skill: str                                      # a skill's name, CHAT or QUESTION
    args: dict
    ms: float = 0.0
    by: str = ""


def _menu(skills: list[registry.Skill]) -> str:
    return "\n".join(f"- {s.line()} e.g. \"{s.examples[0]}\"" if s.examples else f"- {s.line()}" for s in skills)


def prompt(said: str, skills: list[registry.Skill], context: str = "") -> str:
    return (f"Skills:\n{_menu(skills)}\n- question: a general question to answer\n- chat: not a request\n\n"
            + (f"{context}\n\n" if context else "") + f"The user said: \"{said}\"")


def _schema(skills: list[registry.Skill]) -> dict:
    options = []
    for s in skills:
        d = s.schema()
        d["properties"] = {"skill": {"enum": [s.name]}, **d["properties"]}
        d["order"], d["required"] = ["skill", *d["order"]], ["skill", *d["required"]]
        options.append(d)
    for name in (QUESTION, CHAT):
        options.append({"type": "object", "title": name, "properties": {"skill": {"enum": [name]}}, "order": ["skill"], "required": ["skill"]})
    return {"anyOf": options}


class Apple:
    name = "apple"

    def warm(self) -> None:
        native.part("brain").ask("warm", instructions=INSTRUCTIONS)

    def pick(self, said: str, skills: list[registry.Skill], context: str = "") -> Choice:
        r = native.part("brain").ask("pick", timeout=8.0, instructions=INSTRUCTIONS, prompt=prompt(said, skills, context),
                                     schema=_schema(skills), show_schema=False, max_tokens=200)
        d = json.loads(r["json"])
        return Choice(d.pop("skill", CHAT), d, float(r["ms"]), self.name)


class Gemma:
    """Gemma 4 E2B, 4-bit, with the instructions already read and kept (prompt cache)."""
    name, MODEL = "gemma", "mlx-community/gemma-4-e2b-it-4bit"
    CACHE_LIMIT = 256 * 1024 * 1024
    MAX_KV = 4096

    def __init__(self):
        self._m = self._tok = self._kept = None
        self._head = ""
        self._lock = threading.Lock()

    def _text(self, user: str) -> str:
        return self._tok.apply_chat_template([{"role": "system", "content": INSTRUCTIONS + '\nAnswer with one JSON object only, the skill and then its arguments by name, like {"skill": "note_add", "title": "gym", "text": "squats"} or {"skill": "mute"}.'},
                                              {"role": "user", "content": user}], tokenize=False, add_generation_prompt=True, enable_thinking=False)

    def warm(self) -> None:
        with self._lock:
            if self._m is not None:
                return
            import mlx.core as mx
            from mlx_lm import generate, load
            from mlx_lm.models.cache import make_prompt_cache
            mx.set_cache_limit(self.CACHE_LIMIT)
            self._m, self._tok = load(self.MODEL)
            mark = "\u0001"
            self._head = self._text(mark).split(mark)[0]
            self._kept = make_prompt_cache(self._m, max_kv_size=self.MAX_KV)
            generate(self._m, self._tok, prompt=self._head, max_tokens=1, prompt_cache=self._kept, verbose=False)
            from mlx_lm.models.cache import trim_prompt_cache
            trim_prompt_cache(self._kept, 1)

    def pick(self, said: str, skills: list[registry.Skill], context: str = "") -> Choice:
        import copy

        from mlx_lm import generate
        self.warm()
        t = time.perf_counter()
        with self._lock:
            rest = self._text(prompt(said, skills, context))[len(self._head):]
            raw = generate(self._m, self._tok, prompt=rest, max_tokens=120, prompt_cache=copy.deepcopy(self._kept), verbose=False)
        try:
            d = json.loads(raw[raw.index("{"):raw.rindex("}") + 1])
        except ValueError as exc:
            raise registry.BadCall("not JSON") from exc
        for key in ("arguments", "args"):
            if isinstance(d.get(key), dict):
                d.update(d.pop(key))
        return Choice(str(d.pop("skill", CHAT)), d, (time.perf_counter() - t) * 1000, self.name)

    def unload(self) -> None:
        with self._lock:
            self._m = self._tok = self._kept = None
        import gc

        import mlx.core as mx
        gc.collect()
        mx.clear_cache()


_made: dict[str, object] = {}


def backend(name: str = ""):
    from core import models
    name = name or str(models.config().get("skill_picker") or "apple")
    if name not in _made:
        _made[name] = {"apple": Apple, "gemma": Gemma}[name]()
    return _made[name]


def _as_said(v, said: str):
    """The user's own capitals: "sarah" back to "Sarah"."""
    if isinstance(v, str) and (i := said.lower().find(v.lower())) >= 0:
        return said[i:i + len(v)]
    return v


def choose(said: str, skills: list[registry.Skill], context: str = "", by: str = "") -> Choice:
    if remark(said):
        return Choice(CHAT, {}, 0.0, "rule")
    return _choose(said, skills, context, by)


def _choose(said: str, skills: list[registry.Skill], context: str, by: str) -> Choice:
    """The model's pick with its arguments checked. A bad answer is asked for once more, with the
    reason; a second one raises BadCall, and the caller asks the user instead of guessing."""
    b, note = backend(by), ""
    for attempt in (0, 1):
        c = b.pick(said, skills, context + note)
        if c.skill in (CHAT, QUESTION):
            return Choice(c.skill, {}, c.ms, c.by)
        try:
            s = next((s for s in skills if s.name == c.skill), None)
            if s is None:
                raise registry.BadCall(f"there is no skill called {c.skill}")
            c.args = {k: _as_said(v, said) for k, v in registry.check(s, c.args).items()}
            return c
        except registry.BadCall as exc:
            if attempt:
                raise
            note = f"\n(Your last answer did not work: {exc}. Try again.)"
    raise registry.BadCall("no answer")
