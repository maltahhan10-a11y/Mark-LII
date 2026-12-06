"""Training data: Gemini teaching the small model how JARVIS is spoken to.

The local model has one job it can genuinely win at -- turning "turn it down
a bit" into computer_settings(action='volume_down') in ten milliseconds,
offline -- and the hard part of that job is not the tool call, which is
mechanical. It is the enormous space of ways a person asks. Templates cannot
cover it: nobody says "execute volume decrease", they say "bit loud", "turn
that down", "sesi kis", "lower it", "quieter please".

Gemini already knows that space, because it has been doing this job for the
assistant all along. So it writes the examples and the small model learns to
reproduce them instantly and without a network. This is ordinary knowledge
distillation, and it is the only reason a 150M model can be good at anything
here: it is not learning language from scratch, it is learning one narrow
mapping from a teacher that has already solved it.

Everything is appended to a JSONL archive and deduplicated on read, so
generation can be stopped and resumed, run again next month against a
changed tool list, and topped up from real usage later -- the same
accumulate-forever principle the gesture archive uses.
"""
from __future__ import annotations

import json
import random
import re
from pathlib import Path

from brain.schema import actions_for, declarations

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "brain" / "corpus"
PAIRS = DATA_DIR / "tool_pairs.jsonl"

# Asking for many at once is what makes this affordable: one call buys a
# dozen phrasings instead of one, and the model varies them better when it
# can see the ones it has already written.
PER_CALL = 14

_PROMPT = """You are generating training data for a small local assistant that must
map what a user says onto one tool call.

TOOL: {tool}
WHAT IT DOES: {desc}
{action_line}PARAMETERS: {params}

Write {n} different ways a real person might ask for this, out loud, to a voice
assistant called JARVIS. Vary them hard:
- short and clipped ("volume down", "lock it") and full sentences
- polite, blunt, half-mumbled, with filler ("uh, can you...", "hey jarvis...")
- some with the value stated, some vague ("a bit", "way up")
- a few with realistic speech-to-text sloppiness (missing punctuation, run-ons)
- include 2 in Arabic and 1 in Turkish, since the user speaks those

Reply as a JSON array. Each element: {{"say": "<what the user says>", "args": {{...}}}}
where args are the exact parameters this tool needs for that request. Use only
parameters that exist. No commentary, JSON array only."""


# Free-tier quota is 500 requests per day *per model*, and it is shared with
# the assistant. A generation run that spends it all leaves JARVIS unable to
# read the screen until the next reset -- which is exactly what happened on
# 2026-09-14. So the generator now lives inside a budget and leaves the
# primary key alone: the assistant always has a key with quota on it.
REQUEST_BUDGET = 420         # per run; the 500/day ceiling is per MODEL,
                             # so rotating models multiplies the daily total
RESERVE_PRIMARY_KEY = True   # the live session's key is not the batch job's


def _keys(for_batch: bool = False) -> list[str]:
    cfg = json.loads((BASE_DIR / "config" / "api_keys.json").read_text(encoding="utf-8"))
    primary = cfg.get("gemini_api_key", "")
    fallbacks = cfg.get("gemini_api_key_fallbacks", []) or []
    if for_batch and RESERVE_PRIMARY_KEY and fallbacks:
        return [k for k in fallbacks if k]
    return [k for k in [primary, *fallbacks] if k]


class _Teacher:
    """The teacher model, with the patience a batch job needs.

    A free-tier quota is per key and per model, and it is reached quickly
    when asking for a few thousand paraphrases. Rotating keys on 429 and
    backing off is the difference between a run that finishes overnight and
    one that dies on the eighth call.
    """

    def __init__(self, model: str):
        from google import genai
        self.model = model
        self.clients = [genai.Client(api_key=k) for k in _keys(for_batch=True)]
        if not self.clients:
            raise RuntimeError("no Gemini API key configured")
        self.i = 0
        self.spent = 0
        self.budget = REQUEST_BUDGET

    def ask(self, prompt: str, tries: int = 6) -> str:
        import time as _t
        if self.spent >= self.budget:
            raise RuntimeError(
                f"request budget spent ({self.budget}) — stopping so the "
                "assistant keeps its quota. Run again later to add more.")
        last = None
        for attempt in range(tries):
            client = self.clients[self.i % len(self.clients)]
            try:
                self.spent += 1
                r = client.models.generate_content(
                    model=self.model, contents=prompt,
                    config={"response_mime_type": "application/json"})
                return r.text or ""
            except Exception as exc:
                last = exc
                text = str(exc)
                self.i += 1                      # next key, whatever went wrong
                if "429" in text or "RESOURCE_EXHAUSTED" in text:
                    # Quota is per key: only sleep once every key has been tried.
                    if (attempt + 1) % max(len(self.clients), 1) == 0:
                        _t.sleep(min(30, 4 * 2 ** (attempt // len(self.clients))))
                elif "400" in text:
                    raise                        # our prompt is wrong; retrying won't help
        raise last


def _params_blurb(tool: dict) -> str:
    props = (tool.get("parameters") or {}).get("properties") or {}
    if not props:
        return "(none)"
    return "; ".join(f"{k}: {v.get('description', v.get('type',''))}"[:110]
                     for k, v in props.items())


def targets() -> list[tuple[dict, str | None]]:
    """Every (tool, action) worth its own set of phrasings."""
    out = []
    for tool in declarations():
        acts = actions_for(tool)
        if acts:
            out.extend((tool, a) for a in acts)
        else:
            out.append((tool, None))
    return out


def _existing() -> set[str]:
    if not PAIRS.exists():
        return set()
    seen = set()
    for line in PAIRS.read_text(encoding="utf-8").splitlines():
        try:
            seen.add(json.loads(line)["say"].strip().lower())
        except Exception:
            continue
    return seen


def generate(limit: int | None = None, per_call: int = PER_CALL,
             model: str = "gemini-flash-lite-latest", log=print) -> dict:
    """Ask the teacher for phrasings, append what is new."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    teacher = _Teacher(model)
    seen = _existing()
    jobs = targets()
    random.shuffle(jobs)
    if limit:
        jobs = jobs[:limit]

    added = failed = 0
    with PAIRS.open("a", encoding="utf-8") as fh:
        for i, (tool, action) in enumerate(jobs, 1):
            prompt = _PROMPT.format(
                tool=tool["name"], desc=(tool.get("description") or "")[:600],
                action_line=f"ACTION: this must use action='{action}'\n" if action else "",
                params=_params_blurb(tool), n=per_call)
            try:
                rows = json.loads(re.search(r"\[.*\]", teacher.ask(prompt), re.S).group(0))
            except Exception as exc:
                failed += 1
                log(f"  [{i}/{len(jobs)}] {tool['name']}/{action}: {str(exc)[:60]}")
                continue

            for row in rows:
                say = str(row.get("say", "")).strip()
                if not say or say.lower() in seen:
                    continue
                args = row.get("args") or {}
                if action and isinstance(args, dict):
                    args.setdefault("action", action)
                seen.add(say.lower())
                fh.write(json.dumps({"say": say, "tool": tool["name"],
                                     "args": args}, ensure_ascii=False) + "\n")
                added += 1
            if i % 20 == 0:
                fh.flush()
                log(f"  [{i}/{len(jobs)}] {added} pairs so far")
    return {"added": added, "failed": failed, "total": len(seen), "jobs": len(jobs)}


def load() -> list[dict]:
    if not PAIRS.exists():
        return []
    out = []
    for line in PAIRS.read_text(encoding="utf-8").splitlines():
        try:
            out.append(json.loads(line))
        except Exception:
            continue
    return out


def stats() -> str:
    rows = load()
    if not rows:
        return "no pairs yet — run: python -m brain.data generate"
    by_tool: dict[str, int] = {}
    for r in rows:
        by_tool[r["tool"]] = by_tool.get(r["tool"], 0) + 1
    thin = sorted((v, k) for k, v in by_tool.items())[:5]
    return (f"{len(rows):,} pairs across {len(by_tool)} tools\n"
            f"  thinnest: " + ", ".join(f"{k}({v})" for v, k in thin))


if __name__ == "__main__":
    import sys
    if len(sys.argv) > 1 and sys.argv[1] == "generate":
        n = int(sys.argv[2]) if len(sys.argv) > 2 else None
        print(generate(limit=n))
    print(stats())


# ── negatives: the things that must NOT become a tool call ──────────────────
#
# Trained only on commands, the model learns that every utterance is a
# command, because in its whole experience every utterance was one. It then
# routes "what do you think of this design" to file_controller and fires it.
# The confidence gate catches some of that, but a model that has never been
# shown a non-command has no notion of declining; it has only ever been asked
# to pick. So roughly a fifth of the corpus is deliberately unroutable, and
# carries tool "none", which the router already treats as "ask Gemini"
# because "none" is not in the real tool list.

_NEG_PROMPT = """Write {n} things a person might say out loud to a voice assistant
called JARVIS that should NOT trigger any tool or automation — they need a spoken
answer, or nothing at all. Cover a mix of:
{kinds}

Vary register hard: some clipped, some rambling, some with filler. Include 2 in
Arabic and 1 in Turkish. Nothing that maps onto controlling the computer, files,
messages, reminders, the screen, or settings.

Reply as a JSON array of plain strings. No commentary."""

_NEG_KINDS = [
    "opinions and judgement calls ('what do you think of this', 'is this any good')",
    "general knowledge questions ('how far is the moon', 'who wrote dune')",
    "chit-chat and banter ('how are you', 'you're funny', 'good morning')",
    "thinking out loud, half-sentences, and false starts nobody meant as a command",
    "explanations and advice ('why does my code keep crashing', 'how should I approach this')",
    "emotional or personal remarks ('I'm exhausted', 'that went badly')",
    "ambiguous fragments that could be a command but lack any object ('do it', 'that one')",
    "questions about JARVIS himself ('what can you do', 'are you listening')",
]


def generate_negatives(rounds: int = 4, per_call: int = 20,
                       model: str = "gemini-flash-lite-latest", log=print) -> dict:
    """Fill the corpus with utterances that deserve no tool at all."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    teacher = _Teacher(model)
    seen = _existing()
    added = failed = 0
    jobs = [(r, k) for r in range(rounds) for k in _NEG_KINDS]
    with PAIRS.open("a", encoding="utf-8") as fh:
        for i, (_, kind) in enumerate(jobs, 1):
            try:
                raw = teacher.ask(_NEG_PROMPT.format(n=per_call, kinds="- " + kind))
                rows = json.loads(re.search(r"\[.*\]", raw, re.S).group(0))
            except Exception as exc:
                failed += 1
                log(f"  neg [{i}/{len(jobs)}]: {str(exc)[:60]}")
                continue
            for say in rows:
                say = str(say).strip()
                if not say or say.lower() in seen:
                    continue
                seen.add(say.lower())
                fh.write(json.dumps({"say": say, "tool": "none", "args": {}},
                                    ensure_ascii=False) + "\n")
                added += 1
            if i % 10 == 0:
                fh.flush()
                log(f"  neg [{i}/{len(jobs)}] {added} so far")
    return {"added": added, "failed": failed}
