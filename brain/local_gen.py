"""Generating training data with the model already on this machine.

Gemini's free tier is 500 requests a day per model, and a corpus worth
training on needs tens of thousands of examples. That arithmetic does not
work, and it is why the negatives phase died at 48 examples: the quota was
gone before it started.

But negatives do not need a frontier model. They need *variety* -- thousands
of ordinary sentences that are not commands, so the router learns that most
of what a person says is conversation. Qwen3-4B is sitting in memory anyway
and generates them for nothing, forever, offline. The quality bar is low by
construction: an example that is merely a plausible non-command is a perfect
negative, and one that is slightly odd is still not a command.

Gemini's quota is therefore spent where it actually buys something -- the
positive examples, where the exact tool and arguments have to be right.
"""
from __future__ import annotations

import json
import random
import re
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent

SEEDS = [
    "opinions about something on screen", "general knowledge questions",
    "small talk and greetings", "thinking out loud, unfinished thoughts",
    "asking for advice or an explanation", "emotional or personal remarks",
    "questions about what JARVIS is or can do", "reactions to news or events",
    "comments about work, study or code", "jokes, teasing, banter",
    "questions about people, places, history", "hypotheticals and what-ifs",
    "complaints and frustrations", "expressions of tiredness or mood",
    "curiosity about how something works", "plans and intentions out loud",
]

# The refusals a router actually gets wrong are not "tell me a joke" -- they
# are sentences that MENTION something it controls without asking for it.
# "the volume was insane at that gig" contains volume; it is not a command.
SEEDS_HARD = [
    "memories or stories that mention volume, brightness or the screen",
    "opinions about the weather, without asking for a forecast",
    "remarks about locking up, keys or being locked out (nothing to do)",
    "talking about files, folders or documents without asking to touch them",
    "mentioning searching, googling or looking things up in the past tense",
    "questions about what a feature does, without asking to run it",
    "complaints about apps, browsers or websites, no request",
    "rhetorical questions ('why is it so loud in here')",
    "asking JARVIS his opinion on a decision",
    "half-sentences that trail off before becoming a request",
    "asking about things JARVIS has no way to do: doors, cars, ovens, other people's phones",
    "reactions to something JARVIS just said (thanks, really?, nice, hmm)",
]

_PROMPT_HARD = """List {n} short things someone might say out loud to a voice assistant that
are NOT commands, even though they MENTION something it could control. Theme: {theme}.

Each line must contain a word like volume, screen, lock, file, weather, search, app,
brightness, message or reminder -- but as a memory, opinion, story or question ABOUT it,
never a request to do it. Write {tr} of the lines in Turkish and {ar} in Arabic, the rest in
English. Mix clipped and rambling; some with "uh" or "hmm".

Output one per line, no numbering, no quotes."""


_PROMPT = """List {n} short things someone might say out loud to a voice assistant that
are NOT commands — they want conversation or an answer, not an action. Theme: {theme}.

Rules: no requests to control the computer, files, settings, messages, reminders or
the screen. Mix clipped and rambling. Some with filler like "uh" or "hmm".

Output one per line, no numbering, no quotes."""


def generate(target: int = 3000, log=print, hard: bool = False) -> dict:
    """Fill the corpus with non-commands, using the local model."""
    from mlx_lm import generate as mlx_generate
    from mlx_lm import load
    from mlx_lm.sample_utils import make_sampler

    from brain.data import PAIRS, _existing

    log("loading local model (no quota, no network)...")
    model, tok = load("mlx-community/Qwen3-4B-Instruct-2507-4bit")
    # Greedy decoding is deterministic: the same prompt returns the same
    # sentences every time, so with a fixed set of themes the generator
    # produced its first few batches and then spent an hour rediscovering
    # them and throwing them away as duplicates. Sampling is what makes a
    # generator a generator.
    sampler = make_sampler(temp=1.0, top_p=0.95)
    seen = _existing()
    added = 0
    rng = random.Random(3)
    PAIRS.parent.mkdir(parents=True, exist_ok=True)

    with PAIRS.open("a", encoding="utf-8") as fh:
        while added < target:
            # A second axis of variation: who is speaking and how.
            mood = rng.choice(["tired", "curious", "amused", "distracted",
                               "frustrated", "relaxed", "in a hurry", "thoughtful"])
            if hard:
                theme = rng.choice(SEEDS_HARD)
                text = _PROMPT_HARD.format(n=25, tr=6, ar=6,
                                           theme=f"{theme} (speaker sounds {mood})")
            else:
                theme = rng.choice(SEEDS)
                text = _PROMPT.format(n=25, theme=f"{theme} (speaker sounds {mood})")
            prompt = tok.apply_chat_template(
                [{"role": "user", "content": text}],
                add_generation_prompt=True, tokenize=False, enable_thinking=False)
            try:
                raw = mlx_generate(model, tok, prompt=prompt, max_tokens=520,
                                   sampler=sampler, verbose=False)
            except Exception as exc:
                log(f"  generation failed: {str(exc)[:70]}")
                break
            for line in raw.splitlines():
                line = re.sub(r'^[\s\-\*\d\.\)"]+', "", line).strip().strip('"')
                # Keep it to plausible speech: a heading or a stray sentence
                # of commentary is not something anyone says to an assistant.
                if not (3 <= len(line.split()) <= 24) or line.endswith(":"):
                    continue
                if line.lower() in seen:
                    continue
                seen.add(line.lower())
                fh.write(json.dumps({"say": line, "tool": "none", "args": {}},
                                    ensure_ascii=False) + "\n")
                added += 1
            fh.flush()
            if added % 200 < 25:
                log(f"  {added}/{target} negatives")
    return {"added": added}


if __name__ == "__main__":
    import sys
    print(generate(int(sys.argv[1]) if len(sys.argv) > 1 else 3000))


# ── positives, locally ──────────────────────────────────────────────────────
#
# The same lesson again. Gemini produced excellent phrasings for the tools
# and then ran out of quota at ~6,000 of them; the thin tools (weather_report:
# 14 examples) are thin because the quota died before their turn. The local
# model can do this job too -- it has the same schema in front of it -- and
# it can do it all night. Its phrasings are a little less varied than the
# teacher's, so it is pointed at the tools that need volume most.

_POS_PROMPT = """A voice assistant called JARVIS has this tool:

TOOL: {tool}
WHAT IT DOES: {desc}
{action_line}PARAMETERS: {params}

Write {n} different ways a real person would ask for exactly this, out loud.
Vary hard: clipped ("weather", "lock it"), full sentences, polite, blunt,
with filler ("uh", "hey jarvis"), with the value stated and without.
Include 2 in Arabic and 1 in Turkish.

Reply as a JSON array: [{{"say": "...", "args": {{...}}}}, ...]
args = the exact parameters for that request; only parameters that exist.
JSON array only, nothing else."""


def generate_positives(min_examples: int = 120, per_call: int = 16,
                       log=print) -> dict:
    """Top up every tool/action that has fewer than `min_examples`."""
    import collections

    from mlx_lm import generate as mlx_generate
    from mlx_lm import load
    from mlx_lm.sample_utils import make_sampler

    from brain.data import PAIRS, _existing, _params_blurb, load as load_pairs, targets

    have = collections.Counter((r["tool"], (r.get("args") or {}).get("action"))
                               for r in load_pairs())
    jobs = [(t, a) for t, a in targets()
            if have[(t["name"], a)] < min_examples]
    if not jobs:
        return {"added": 0, "note": "every target already has enough"}
    log(f"{len(jobs)} thin tool/actions to top up (< {min_examples} each)")

    # The instruct model: no thinking mode (the 8B base was spending its
    # whole token budget inside <think> and returning no JSON -- 1.2 usable
    # examples per target), and about twice as fast.
    model, tok = load("mlx-community/Qwen3-4B-Instruct-2507-4bit")
    sampler = make_sampler(temp=0.9, top_p=0.95)
    seen = _existing()
    added = 0
    with PAIRS.open("a", encoding="utf-8") as fh:
        for i, (tool, action) in enumerate(jobs, 1):
            need = min_examples - have[(tool["name"], action)]
            rounds = max(1, (need + per_call - 1) // per_call)
            for _ in range(min(rounds, 4)):
                prompt = tok.apply_chat_template(
                    [{"role": "user", "content": _POS_PROMPT.format(
                        tool=tool["name"], desc=(tool.get("description") or "")[:500],
                        action_line=f"ACTION: this must use action='{action}'\n" if action else "",
                        params=_params_blurb(tool), n=per_call)}],
                    add_generation_prompt=True, tokenize=False, enable_thinking=False)
                try:
                    raw = mlx_generate(model, tok, prompt=prompt, max_tokens=900,
                                       sampler=sampler, verbose=False)
                    m = re.search(r"\[.*\]", raw, re.S)
                    rows = json.loads(m.group(0)) if m else []
                except Exception:
                    continue
                for row in rows:
                    if not isinstance(row, dict):
                        continue
                    say = str(row.get("say", "")).strip()
                    if not say or say.lower() in seen:
                        continue
                    args = row.get("args") if isinstance(row.get("args"), dict) else {}
                    if action:
                        args["action"] = action
                    seen.add(say.lower())
                    fh.write(json.dumps({"say": say, "tool": tool["name"], "args": args},
                                        ensure_ascii=False) + "\n")
                    added += 1
            fh.flush()
            if i % 10 == 0:
                log(f"  [{i}/{len(jobs)}] +{added}")
    return {"added": added, "jobs": len(jobs)}


# ── targeted: the confusions the evaluation actually found ──────────────────
# A model that routes "lock the screen" correctly but "lock my mac" to the
# smart-home lock does not need more data in general; it needs the two
# meanings of "lock" side by side. Same for open_app vs browser_control.
CONTRAST = [
    ("weather_report", None,
     "the WEATHER, forecast, rain, temperature outside, for a named city or for here, "
     "today or tomorrow -- answered directly (NOT opening a browser, no browser named). "
     "WRITE 5 OF THE 16 IN TURKISH AND 5 IN ARABIC"),
    ("web_search", None,
     "look something up on the internet: search the web for X, find out X, what is the "
     "price of X, research X, latest news on X -- NO browser or search engine is named"),
    ("browser_control", "search",
     "search on a NAMED browser or engine: 'on google', 'in safari', 'open chrome and "
     "search', 'bing X' -- the browser or engine is always named"),
    ("undo", None,
     "reverse what JARVIS ITSELF just did: undo that, take it back, put it back, revert what "
     "you did, that was wrong, cancel that -- about JARVIS's own last action"),
    ("computer_settings", "undo",
     "press Cmd+Z in the app on screen: undo my typing, undo in this document, hit undo, "
     "undo the last edit in Pages -- about the user's own editing, not JARVIS"),
    ("computer_settings", "volume_down",
     "turn the volume DOWN / quieter / lower the sound. WRITE ALL 16 IN TURKISH OR ARABIC "
     "(sesi kıs, sesi azalt, biraz kıs, اخفض الصوت, وطي الصوت), with and without 'jarvis'"),
    ("computer_settings", "volume_up",
     "turn the volume UP / louder. WRITE ALL 16 IN TURKISH OR ARABIC (sesi aç, sesi yükselt, "
     "ارفع الصوت, علي الصوت), with and without 'jarvis'"),
    ("computer_settings", "mute",
     "MUTE the sound / silence it. WRITE ALL 16 IN TURKISH OR ARABIC (sesi kapat, sessize al, "
     "اكتم الصوت), with and without 'jarvis'"),
    ("guardian", "lock",
     "lock THIS MAC / the screen / the laptop. WRITE ALL 16 IN TURKISH OR ARABIC (ekranı kilitle, "
     "bilgisayarı kilitle, اقفل الشاشة, اقفل الجهاز)"),
]


def generate_contrast(per: int = 80, log=print) -> dict:
    from mlx_lm import generate as mlx_generate, load
    from mlx_lm.sample_utils import make_sampler
    from brain.data import PAIRS, _existing, _params_blurb
    from brain.schema import declarations

    tools = {t["name"]: t for t in declarations()}
    model, tok = load("mlx-community/Qwen3-4B-Instruct-2507-4bit")
    sampler = make_sampler(temp=0.9, top_p=0.95)
    seen = _existing(); added = 0
    with PAIRS.open("a", encoding="utf-8") as fh:
        for name, action, meaning in CONTRAST:
            t = tools[name]; got = 0
            for _ in range(6):
                if got >= per: break
                p = tok.apply_chat_template([{"role": "user", "content": _POS_PROMPT.format(
                    tool=name, desc=f"{meaning}. {(t.get('description') or '')[:300]}",
                    action_line=f"ACTION: this must use action='{action}'\n" if action else "",
                    params=_params_blurb(t), n=16)}],
                    add_generation_prompt=True, tokenize=False, enable_thinking=False)
                try:
                    raw = mlx_generate(model, tok, prompt=p, max_tokens=900, sampler=sampler, verbose=False)
                    rows = json.loads(re.search(r"\[.*\]", raw, re.S).group(0))
                except Exception:
                    continue
                for r in rows:
                    if not isinstance(r, dict): continue
                    say = str(r.get("say", "")).strip()
                    if not say or say.lower() in seen: continue
                    args = r.get("args") if isinstance(r.get("args"), dict) else {}
                    if action: args["action"] = action
                    seen.add(say.lower())
                    fh.write(json.dumps({"say": say, "tool": name, "args": args}, ensure_ascii=False) + "\n")
                    added += 1; got += 1
            log(f"  {name}/{action}: +{got}")
    return {"added": added}
