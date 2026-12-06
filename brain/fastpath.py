"""The v7 router format: short answers, constrained names, a real confidence.

v6 answered in JSON with the whole tool catalogue in its prompt:
~25 generated tokens and ~600 prompt tokens per command, ~940 ms. v7:

  format     `computer_settings.volume_down` or `world.track {"callsign":"EK202"}`
             or `none` -- a name is 3-5 tokens, args only when there are any
  prompt     one short line; the adapter has learned the schema itself
  decoding   the name is decoded through a token trie of every valid
             `tool.action`, so the model cannot misspell or invent one; args
             (rare) are free-decoded as compact JSON
  confidence the joint probability of the name under the model's FULL
             distribution -- if it wanted to say something else, that mass
             shows up as low confidence and the call goes to Gemini

`FORMAT_FILE` in an adapter directory marks it as v7; without it the
router falls back to the v6 JSON path, so old adapters still load.
"""
from __future__ import annotations

import json
import math
import re
from pathlib import Path

FORMAT_FILE = "router_format.json"
SYSTEM = "JARVIS router. Reply with tool.action {args}, or none."
_MARK = "\u0001TARGET\u0001"


def encode_call(tool: str, args: dict | None) -> str:
    if not tool or tool == "none":
        return "none"
    args = dict(args or {})
    action = args.pop("action", None)
    name = f"{tool}.{action}" if action else tool
    if args:
        return name + " " + json.dumps(args, ensure_ascii=False, separators=(",", ":"))
    return name


def decode_call(text: str) -> tuple[str, dict] | None:
    text = (text or "").strip()
    if not text:
        return None
    name, _, rest = text.partition(" ")
    if name == "none":
        return "none", {}
    tool, _, action = name.partition(".")
    args: dict = {}
    if rest.strip():
        try:
            got = json.loads(rest.strip())
            if not isinstance(got, dict):
                return None
            args = got
        except Exception:
            return None
    if action:
        args = {"action": action, **args}
    return tool, args


def prompt_prefix(tok, said: str, system: str = SYSTEM) -> str:
    """Exactly what training rendered before the target, for this template."""
    full = tok.apply_chat_template(
        [{"role": "system", "content": system}, {"role": "user", "content": said},
         {"role": "assistant", "content": _MARK}], tokenize=False)
    return full[: full.index(_MARK)]


def brace_ids(tok) -> list[int]:
    n = getattr(tok, "vocab_size", 0) or 0
    return [i for i in range(n) if tok.decode([i]).startswith(" {")]


class NameTrie:
    """Token-id trie over every routable name (plus `none`)."""

    def __init__(self, tok, names: list[str], brace: list[int] | None = None):
        self.root: dict = {}
        self.names = sorted(set(names) | {"none"})
        for n in self.names:
            node = self.root
            for t in tok.encode(n):
                node = node.setdefault(t, {})
            node[None] = n                                # terminal
        # tokens that can open the args: ' {' / ' {"' and friends. Scanning the
        # 151k vocab takes a second, so the format file carries the answer.
        self.brace = list(brace) if brace else brace_ids(tok)


class FastRouter:
    """Wraps a loaded mlx model + tokenizer. Not thread-safe; LocalBrain locks."""

    MAX_ARG_TOKENS = 48

    def __init__(self, model, tok, fmt: dict):
        import mlx.core as mx
        self.mx, self.model, self.tok = mx, model, tok
        self.system = fmt.get("system") or SYSTEM
        self.trie = NameTrie(tok, fmt.get("names") or [], fmt.get("brace"))
        self.eos = {tok.convert_tokens_to_ids("<|im_end|>"), tok.eos_token_id} - {None}
        self._brace = mx.array(self.trie.brace) if self.trie.brace else None

    def _step(self, ids, cache):
        mx = self.mx
        logits = self.model(mx.array(ids)[None], cache=cache)[:, -1, :]
        return logits - mx.logsumexp(logits, axis=-1, keepdims=True)

    def route(self, said: str) -> dict | None:
        """{'tool','args','confidence'} or None if nothing decodable."""
        from mlx_lm.models.cache import make_prompt_cache
        mx = self.mx
        cache = make_prompt_cache(self.model)
        lp = self._step(self.tok.encode(prompt_prefix(self.tok, said, self.system)), cache)
        node, name_lp, name = self.trie.root, 0.0, None
        for _ in range(24):
            kids = [k for k in node if k is not None]
            cand = list(kids)
            end_ok = None in node
            if end_ok:
                cand += list(self.eos)
            if not cand:
                break
            scores = mx.take(lp[0], mx.array(cand)).tolist()
            best_i = max(range(len(cand)), key=lambda i: scores[i])
            if end_ok and self._brace is not None:
                # a terminal name may also continue into args
                bsc = mx.take(lp[0], self._brace)
                bi = int(mx.argmax(bsc).item()); bv = float(bsc[bi].item())
                if bv > scores[best_i]:
                    name = node[None]
                    args = self._args(cache, int(self.trie.brace[bi]))
                    if args is None:
                        return None
                    return self._result(name, args, name_lp)
            t = cand[best_i]
            if t in self.eos:
                name = node[None]
                return self._result(name, {}, name_lp)
            name_lp += scores[best_i]
            node = node[t]
            lp = self._step([t], cache)
        if None in node:
            return self._result(node[None], {}, name_lp)
        return None

    def _args(self, cache, first: int) -> dict | None:
        mx = self.mx
        out = [first]
        lp = self._step([first], cache)
        for _ in range(self.MAX_ARG_TOKENS):
            t = int(mx.argmax(lp[0]).item())
            if t in self.eos:
                break
            out.append(t)
            lp = self._step([t], cache)
        text = self.tok.decode(out).strip()
        m = re.search(r"\{.*\}", text, re.S)
        try:
            got = json.loads(m.group(0)) if m else None
        except Exception:
            got = None
        return got if isinstance(got, dict) else None

    @staticmethod
    def _result(name: str, args: dict, name_lp: float) -> dict:
        tool, _, action = name.partition(".")
        if action:
            args = {"action": action, **args}
        return {"tool": tool, "args": args, "confidence": round(math.exp(name_lp), 4)}


def load_format(adapter: Path) -> dict | None:
    f = Path(adapter) / FORMAT_FILE
    if not f.exists():
        return None
    try:
        return json.loads(f.read_text(encoding="utf-8"))
    except Exception:
        return None
