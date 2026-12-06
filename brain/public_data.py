"""Public function-calling data, used for what transfers.

The Hub has hundreds of thousands of (request -> tool call) examples, and
none of them mention a single JARVIS tool. Poured in raw they would teach the
model `get_weather(location=...)` and `send_email(...)` from somebody else's
API, and it would learn those better than ours because there are more of
them. So they are not used as more examples of *our* task. They are used for
the two things in them that genuinely carry over:

* **The skill.** Reading a tool schema it has never seen and producing a
  correct call from a plain request is one ability, not thirty-seven. A few
  thousand examples against unfamiliar schemas make the model better at
  ours -- but only a few thousand, so they stay a minority.
* **The negatives.** These datasets are full of turns where the assistant
  answered in words because no tool applied. Those are exactly the refusals
  the router needs, written by people rather than generated, and there are
  more of them than we could make.

Both are mixed in at a fixed ratio, below the point where the foreign data
could outvote ours.
"""
from __future__ import annotations

import json
import random
import re
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
OUT = BASE_DIR / "brain" / "corpus" / "public.jsonl"

# Foreign tool examples may be at most this share of the final training set.
MAX_FOREIGN_SHARE = 0.25
MAX_FOREIGN = 4000
MAX_NEGATIVES = 3000


def _hermes(limit: int, log) -> tuple[list[dict], list[dict]]:
    """NousResearch/hermes-function-calling-v1: single-turn tool calls."""
    from datasets import load_dataset
    tools_ex, neg_ex = [], []
    ds = load_dataset("NousResearch/hermes-function-calling-v1",
                      "func_calling_singleturn", split="train", streaming=True)
    for row in ds:
        if len(tools_ex) >= limit:
            break
        conv = row.get("conversations") or []
        user = next((c["value"] for c in conv if c.get("from") == "human"), "")
        gpt = next((c["value"] for c in conv if c.get("from") == "gpt"), "")
        tools = row.get("tools") or ""
        if not user or not gpt:
            continue
        m = re.search(r"<tool_call>\s*(\{.*?\})\s*</tool_call>", gpt, re.S)
        if m and tools:
            try:
                call = json.loads(m.group(1))
                tools_ex.append({"say": user[:400], "tools": tools[:2500],
                                 "call": {"tool": call.get("name"),
                                          "args": call.get("arguments") or {}}})
            except Exception:
                continue
    log(f"  hermes: {len(tools_ex)} tool calls")
    return tools_ex, neg_ex


def _glaive(limit_tools: int, limit_neg: int, log) -> tuple[list[dict], list[dict]]:
    """glaiveai/glaive-function-calling-v2: has both calls and plain answers."""
    from datasets import load_dataset
    tools_ex, neg_ex = [], []
    ds = load_dataset("glaiveai/glaive-function-calling-v2", split="train", streaming=True)
    for row in ds:
        if len(tools_ex) >= limit_tools and len(neg_ex) >= limit_neg:
            break
        chat, system = row.get("chat") or "", row.get("system") or ""
        m_user = re.search(r"USER:\s*(.*?)\s*ASSISTANT:", chat, re.S)
        m_asst = re.search(r"ASSISTANT:\s*(.*?)(?:<\|endoftext\|>|USER:|$)", chat, re.S)
        if not (m_user and m_asst):
            continue
        user, asst = m_user.group(1).strip(), m_asst.group(1).strip()
        if not user or len(user) > 400:
            continue
        if "<functioncall>" in asst:
            if len(tools_ex) >= limit_tools:
                continue
            m = re.search(r"<functioncall>\s*(\{.*\})", asst, re.S)
            try:
                raw = m.group(1).replace("'", '"')
                call = json.loads(raw)
                args = call.get("arguments")
                if isinstance(args, str):
                    args = json.loads(args)
                tools_ex.append({"say": user, "tools": system[:2500],
                                 "call": {"tool": call.get("name"), "args": args or {}}})
            except Exception:
                continue
        elif len(neg_ex) < limit_neg and 3 <= len(user.split()) <= 40:
            # Answered in words, no tool: a real refusal.
            neg_ex.append({"say": user, "tool": "none", "args": {}})
    log(f"  glaive: {len(tools_ex)} tool calls, {len(neg_ex)} negatives")
    return tools_ex, neg_ex


def fetch(log=print) -> dict:
    from brain.hf_auth import apply
    if not apply():
        return {"ok": False, "error": "no hf_token in config"}
    log("fetching public data (streamed, capped)...")
    h_tools, _ = _hermes(MAX_FOREIGN // 2, log)
    g_tools, g_neg = _glaive(MAX_FOREIGN // 2, MAX_NEGATIVES, log)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    with OUT.open("w", encoding="utf-8") as fh:
        for r in h_tools + g_tools:
            fh.write(json.dumps({"kind": "foreign", **r}, ensure_ascii=False) + "\n")
        for r in g_neg:
            fh.write(json.dumps({"kind": "negative", **r}, ensure_ascii=False) + "\n")
    return {"ok": True, "foreign_tools": len(h_tools) + len(g_tools),
            "negatives": len(g_neg), "path": str(OUT)}


def load() -> tuple[list[dict], list[dict]]:
    if not OUT.exists():
        return [], []
    foreign, neg = [], []
    for line in OUT.read_text(encoding="utf-8").splitlines():
        try:
            r = json.loads(line)
            (foreign if r.get("kind") == "foreign" else neg).append(r)
        except Exception:
            continue
    return foreign, neg


if __name__ == "__main__":
    print(fetch())
