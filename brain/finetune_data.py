"""Turning the corpus into a fine-tuning set for a real base model.

The from-scratch experiment answered a question worth asking -- can a 150M
model built from nothing run this assistant? -- and the answer measured out
as no: it has no language to fall back on, so every phrasing it has not seen
is a coin flip. What it *was* right about is the goal. A local model has no
quota, which is the actual constraint here; Gemini's free tier is 500
requests a day and an evening of real use spends it.

So the base supplies language and the training supplies ownership. Qwen3-4B
knows English, Arabic and Turkish already, and none of that has to be
relearned. What it does not know is this machine: that `computer_settings`
takes 55 actions, that "sesi kis" is one of them, that JARVIS answers in
Received Pronunciation and does not gush. That is what the LoRA teaches, and
it is entirely built from this repository -- the real tool schema, the real
persona prompt, and phrasings distilled from the assistant's own behaviour.

Three kinds of example, because the model has three jobs:

  tool      what was said -> the exact call to make
  refuse    what was said -> no call at all, just talk
  persona   how JARVIS answers when no tool is involved
"""
from __future__ import annotations

import json
import random
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
OUT_DIR = BASE_DIR / "brain" / "ft"

# No tool may dominate the training set. 200 is above what most tools have
# and well below what the crowded ones had.
PER_ACTION_CAP = 100
# Refusals still need to be a substantial minority -- they are what stops
# conversation being routed -- but not so large they crowd out the tools.
NEG_CAP = 1400


def _system_prompt() -> str:
    """The assistant's own instructions, so training matches run time."""
    import ast
    tree = ast.parse((BASE_DIR / "main.py").read_text(encoding="utf-8"))
    delivery = ""
    for node in ast.walk(tree):
        if (isinstance(node, ast.Assign)
                and getattr(node.targets[0], "id", "") == "delivery_ctx"):
            delivery = ast.literal_eval(node.value)
    persona = (BASE_DIR / "core" / "prompt.txt").read_text(encoding="utf-8")
    return (f"You are JARVIS.\n\n{delivery}\n{persona}").strip()


# Actions the router is not offered, because another tool owns the job and
# offering both taught a coin flip. "lock the screen" went to
# computer_settings.lock_screen in every version regardless of the data,
# because the option was sitting in the menu. Gemini still has it.
# Tried hiding lock_screen for v6: the model then reached for a neighbour
# (close_tab) instead of guardian. The menu stays honest; the router
# canonicalises the call instead (brain.local_brain.CANONICAL).
HIDDEN_ACTIONS: set = set()


def _tool_catalogue() -> str:
    """A compact menu of what can be called, for the tool examples."""
    from brain.schema import actions_for, declarations
    lines = []
    for t in declarations():
        acts = [a for a in actions_for(t) if (t["name"], a) not in HIDDEN_ACTIONS]
        lines.append(f"{t['name']}({'|'.join(acts[:12])})" if acts else f"{t['name']}()")
    return "\n".join(lines)


def build(val_fraction: float = 0.08, seed: int = 13) -> dict:
    """Write train.jsonl / valid.jsonl in the chat format mlx-lm expects."""
    from brain.data import load as load_pairs

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    # Measured: the full persona prompt is 2,927 tokens and made up 98% of
    # every training example -- 17.1M tokens an epoch spent re-reading the
    # same instructions instead of learning the mapping. The persona is
    # supplied by the live session at run time and does not need to be
    # learned; what the model actually has to internalise is which call
    # belongs to which request. So tool examples carry the catalogue and
    # nothing else, and the same short prompt is used at inference.
    catalogue = _tool_catalogue()
    tool_system = (
        "You are JARVIS's tool router.\n[TOOLS]\n" + catalogue +
        '\nReply with ONLY a JSON object: {"tool": "<name>", "args": {...}}.'
        ' If no tool fits, reply exactly: {"tool": "none", "args": {}}')

    # Balance. Measured on the raw corpus: computer_settings had 1,202
    # examples and weather_report 14 -- 86 to 1 -- because the generator
    # walks tool/action pairs and computer_settings alone has 55 actions.
    # A model trained on that learns the prior, not the mapping: "weather in
    # Riyadh" came back as computer_settings because computer_settings is
    # usually the answer. Capping the crowded classes costs a little data
    # and buys back the distinction.
    import collections
    # Capped per tool AND action, not per tool: a per-tool cap silently threw
    # away the contrast data for guardian/lock -- 846 examples cut to 179 --
    # and the model went on confusing "lock" with the microphone lock after
    # a whole training run meant to fix exactly that.
    # The benchmark must be held out or it measures memory, not routing:
    # 16 of its phrasings turned out to be in the corpus verbatim.
    from brain.bench import COMMANDS, NEGATIVES
    held_out = {c.strip().lower() for c, _ in COMMANDS} | {n.strip().lower() for n in NEGATIVES}
    by_key = collections.defaultdict(list)
    for r in load_pairs():
        if r["say"].strip().lower() in held_out:
            continue
        by_key[(r["tool"], (r.get("args") or {}).get("action"))].append(r)
    rng = random.Random(seed)
    balanced = []
    for (tool, _action), items in by_key.items():
        if tool == "none":
            continue
        # Multilingual phrasings are rare and must survive the cap: "sesi
        # kis" going to guardian was a Turkish example that never made it in.
        rng.shuffle(items)
        # Reserve up to half the cap for them, never all of it: sorting them
        # first would have pushed every English "turn it down" out.
        foreign = [r for r in items if any(ord(ch) > 127 for ch in r["say"])]
        native = [r for r in items if not any(ord(ch) > 127 for ch in r["say"])]
        take = foreign[:PER_ACTION_CAP // 2]
        take += native[:PER_ACTION_CAP - len(take)]
        if len(take) < PER_ACTION_CAP:            # short of English: top up
            take += foreign[len(take) - len(native):][:PER_ACTION_CAP - len(take)]
        balanced.extend(take[:PER_ACTION_CAP])
    n_pos = len(balanced)
    negs = by_key.get(("none", None), [])
    rng.shuffle(negs)
    # A quarter of the set is refusals, whatever the positives grow to.
    balanced.extend(negs[:max(NEG_CAP, int(n_pos * 0.33))])

    rows = []

    # Public data, for what transfers (see brain.public_data). Foreign tool
    # examples carry THEIR schema in the system prompt -- the skill being
    # taught is "read a schema you have not seen and call it right", which
    # is one skill whatever the tool names are. They are capped so our own
    # tools remain the clear majority. Public negatives use OUR schema, since
    # what they teach is "this request fits none of these tools".
    try:
        from brain.public_data import load as load_public
        foreign, pub_neg = load_public()
    except Exception:
        foreign, pub_neg = [], []
    rng.shuffle(foreign); rng.shuffle(pub_neg)
    cap_foreign = min(len(foreign), int(len(balanced) * 0.25))
    for r in foreign[:cap_foreign]:
        rows.append({"messages": [
            {"role": "system", "content":
                "You are a tool router.\n[TOOLS]\n" + str(r["tools"])[:2000] +
                '\nReply with ONLY a JSON object: {"tool": "<name>", "args": {...}}.'},
            {"role": "user", "content": r["say"]},
            {"role": "assistant", "content": json.dumps(r["call"], ensure_ascii=False)},
        ]})
    for r in pub_neg[:min(len(pub_neg), 1200)]:
        balanced.append({"say": r["say"], "tool": "none", "args": {}})
    n_foreign, n_pubneg = cap_foreign, min(len(pub_neg), 1200)

    # Turkish arrives without its diacritics as often as with them -- STT
    # and quick typing both drop them -- so "sesi kıs" must also be learned
    # as "sesi kis". One folded twin per Turkish row, same label.
    fold = str.maketrans("ıİşŞçÇğĞöÖüÜ", "iIsScCgGoOuU")
    twins = []
    for r in balanced:
        folded = r["say"].translate(fold)
        if folded != r["say"]:
            twins.append({**r, "say": folded})
    balanced.extend(twins)

    for r in balanced:
        rows.append({"messages": [
            {"role": "system", "content": tool_system},
            {"role": "user", "content": r["say"]},
            {"role": "assistant",
             "content": json.dumps({"tool": r["tool"], "args": r["args"]},
                                   ensure_ascii=False)},
        ]})

    random.Random(seed).shuffle(rows)
    cut = max(1, int(len(rows) * val_fraction))
    val, train = rows[:cut], rows[cut:]
    for name, part in (("train", train), ("valid", val)):
        with (OUT_DIR / f"{name}.jsonl").open("w", encoding="utf-8") as fh:
            for row in part:
                fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    return {"train": len(train), "valid": len(val), "dir": str(OUT_DIR),
            "foreign": n_foreign, "public_negatives": n_pubneg}


if __name__ == "__main__":
    print(build())


# ── stage 2: the hard cluster, with an anchor ────────────────────────────────
#
# A full epoch of the balanced set is ~11k steps, most of them spent on
# tools the adapter already routes correctly. v5 showed a targeted second
# stage moves the confused cluster, but also that a thin anchor lets the
# rest drift (weather went to the browser). So: every example for the tools
# that get confused with each other, every refusal, and a large sample of
# everything else so nothing is forgotten.
HARD_TOOLS = {"guardian", "computer_settings", "undo", "weather_report", "web_search",
              "browser_control", "home_assistant", "voice_lock", "open_app"}
STAGE_DIR = BASE_DIR / "brain" / "ft3"


def build_stage(anchor: int = 4000, seed: int = 21) -> dict:
    """Write brain/ft3 from the full set that build() just wrote."""
    rng = random.Random(seed)
    STAGE_DIR.mkdir(parents=True, exist_ok=True)
    counts = {}
    for name in ("train", "valid"):
        rows = [json.loads(l) for l in (OUT_DIR / f"{name}.jsonl").open(encoding="utf-8")]
        hard, negs, rest = [], [], []
        for r in rows:
            try:
                tool = json.loads(r["messages"][-1]["content"]).get("tool")
            except Exception:
                rest.append(r); continue          # foreign-schema examples
            if tool == "none":
                negs.append(r)
            elif tool in HARD_TOOLS:
                hard.append(r)
            else:
                rest.append(r)
        rng.shuffle(rest)
        share = anchor if name == "train" else anchor // 10
        keep = hard + negs + rest[:share]
        rng.shuffle(keep)
        with (STAGE_DIR / f"{name}.jsonl").open("w", encoding="utf-8") as fh:
            for r in keep:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
        counts[name] = {"hard": len(hard), "refusals": len(negs),
                        "anchor": min(share, len(rest)), "total": len(keep)}
    return counts


# ── v7: compact targets, no catalogue in the prompt ──────────────────────────
#
# v6 spent ~600 prompt tokens on the catalogue and ~25 generated tokens on
# JSON for every call. v7 teaches the schema into the adapter instead and
# answers `tool.action {args}` (brain.fastpath). Training sequences are ~40
# tokens instead of ~700, so an epoch is an order of magnitude cheaper and
# inference decodes 4-6 tokens instead of 25.
V7_DIR = BASE_DIR / "brain" / "ft7"
# The same job must always be labelled the same way; these rewrite the corpus
# label, so the model never learns the duplicate at all.
V7_RELABEL = {
    ("computer_settings", "lock_screen"): ("guardian", {"action": "lock"}),
}


def v7_names(rows: list[dict] | None = None) -> list[str]:
    """Every routable `tool.action` (and bare tool) from the schema and data."""
    from brain.fastpath import encode_call
    from brain.schema import actions_for, declarations
    names = set()
    for t in declarations():
        acts = actions_for(t)
        for a in acts or [None]:
            if (t["name"], a) in V7_RELABEL:
                continue
            names.add(f"{t['name']}.{a}" if a else t["name"])
    for r in rows or []:
        names.add(encode_call(r["tool"], {"action": r["args"].get("action")} if r["args"].get("action") else {}).split(" ")[0])
    names.discard("none")
    return sorted(names)


def build_v7(val_fraction: float = 0.06, seed: int = 17, per_action_cap: int = 140,
             neg_share: float = 0.30) -> dict:
    import collections

    from brain.bench import COMMANDS, NEGATIVES
    from brain.data import load as load_pairs
    from brain.fastpath import SYSTEM, encode_call
    from brain.schema import actions_for, declarations

    valid = {(t["name"], a) for t in declarations() for a in (actions_for(t) or [None])}
    valid |= {(t["name"], None) for t in declarations()}
    held_out = {c.strip().lower() for c, _ in COMMANDS} | {n.strip().lower() for n in NEGATIVES}
    rng = random.Random(seed)
    by_key = collections.defaultdict(list)
    dropped = collections.Counter()
    for r in load_pairs():
        say = (r.get("say") or "").strip()
        if not say or say.lower() in held_out:
            continue
        tool, args = r["tool"], dict(r.get("args") or {})
        key = (tool, args.get("action"))
        if key in V7_RELABEL:
            tool, fixed = V7_RELABEL[key]
            args = dict(fixed)
            key = (tool, args.get("action"))
        if tool != "none" and key not in valid:
            dropped[f"{tool}.{key[1]}"] += 1          # the label audit: never train a call that can't exist
            continue
        by_key[key].append({"say": say, "tool": tool, "args": args})

    rows = []
    for key, items in by_key.items():
        if key[0] == "none":
            continue
        rng.shuffle(items)
        foreign = [r for r in items if any(ord(ch) > 127 for ch in r["say"])]
        native = [r for r in items if r not in foreign]
        take = foreign[:per_action_cap // 2]
        take += native[:per_action_cap - len(take)]
        rows.extend(take[:per_action_cap])
    n_pos = len(rows)
    negs = by_key.get(("none", None), [])
    try:
        from brain.public_data import load as load_public
        _foreign, pub_neg = load_public()
        negs += [{"say": r["say"], "tool": "none", "args": {}} for r in pub_neg]
    except Exception:
        pass
    rng.shuffle(negs)
    rows.extend(negs[: int(n_pos * neg_share / (1 - neg_share))])

    fold = str.maketrans("ıİşŞçÇğĞöÖüÜ", "iIsScCgGoOuU")
    rows += [{**r, "say": r["say"].translate(fold)} for r in rows if r["say"].translate(fold) != r["say"]]

    out = [{"messages": [{"role": "system", "content": SYSTEM},
                         {"role": "user", "content": r["say"]},
                         {"role": "assistant", "content": encode_call(r["tool"], r["args"])}]} for r in rows]
    rng.shuffle(out)
    cut = max(1, int(len(out) * val_fraction))
    V7_DIR.mkdir(parents=True, exist_ok=True)
    for name, part in (("train", out[cut:]), ("valid", out[:cut])):
        with (V7_DIR / f"{name}.jsonl").open("w", encoding="utf-8") as fh:
            for row in part:
                fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    names = v7_names(rows)
    (V7_DIR / "names.json").write_text(json.dumps(names), encoding="utf-8")
    return {"train": len(out) - cut, "valid": cut, "positives": n_pos, "names": len(names),
            "dropped_bad_labels": dict(dropped.most_common(10))}
