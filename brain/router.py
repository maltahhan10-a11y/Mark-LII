"""The fast path: what JARVIS asks before it asks Gemini.

A routine command -- "volume down", "lock my mac", "what's my battery" --
does not need a language model in a datacentre. It needs a mapping, and the
round trip to get one costs about half a second of Wi-Fi and queueing. This
module answers the same question locally in tens of milliseconds, and hands
anything it is not sure about straight to Gemini.

The confidence gate is the whole design. A local model that is wrong 5% of
the time is worse than useless -- it would fire the wrong tool on a spoken
command, which is the one failure mode nobody forgives. So the router only
answers when the generated call parses, names a real tool, and clears a
probability floor; everything else returns None and the normal path runs.
Being unsure is free, being wrong is not.

Loading is lazy and failure is silent: a machine with no trained checkpoint
behaves exactly as it did before this file existed.
"""
from __future__ import annotations

import json
import math
import time
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
CKPT = BASE_DIR / "brain" / "runs" / "brain.safetensors"

# Below this mean per-token probability the call is a guess, not a read.
MIN_CONFIDENCE = 0.75
MAX_CALL_TOKENS = 48


class Router:
    """Loaded once, asked often."""

    def __init__(self, min_confidence: float = MIN_CONFIDENCE):
        self.min_confidence = min_confidence
        self.ready = False
        self.error = ""
        self.stats = {"asked": 0, "answered": 0, "declined": 0, "ms": 0.0}
        self._model = None
        self._tok = None
        self._tools: set[str] = set()

    def load(self) -> bool:
        if self.ready:
            return True
        try:
            import mlx.core as mx
            import mlx.nn as nn
            from mlx.utils import tree_unflatten

            from brain import tokenizer as tk
            from brain.model import Brain, Config
            from brain.schema import declarations

            if not CKPT.exists():
                self.error = "no trained checkpoint yet"
                return False
            self._tok = tk.load()
            cfg = Config(vocab_size=self._tok.get_vocab_size(), dim=768,
                         n_layers=22, n_heads=12, n_kv_heads=4)
            model = Brain(cfg)
            model.update(tree_unflatten(list(mx.load(str(CKPT)).items())))
            # int8: measured 260 tok/s against 93 for fp32 on this machine,
            # for a quality cost that does not show up on a task this narrow.
            nn.quantize(model, group_size=64, bits=8)
            mx.eval(model.parameters())
            self._model, self._mx = model, mx
            self._tools = {t["name"] for t in declarations()}
            self.ready = True
            return True
        except Exception as exc:
            self.error = str(exc)
            return False

    def route(self, said: str) -> dict | None:
        """A tool call for `said`, or None to mean 'ask Gemini'."""
        if not said or not said.strip():
            return None
        if not self.load():
            return None

        mx = self._mx
        t0 = time.perf_counter()
        self.stats["asked"] += 1
        try:
            ids = ([self._tok.token_to_id("<user>")]
                   + self._tok.encode(said.strip()).ids
                   + [self._tok.token_to_id("<call>")])
            end = self._tok.token_to_id("<end>")

            out, logps = [], []
            logits, cache = self._model(mx.array(ids)[None])
            for _ in range(MAX_CALL_TOKENS):
                last = logits[:, -1, :]
                tok = mx.argmax(last, axis=-1)
                t = int(tok.item())
                if t == end:
                    break
                # Track how sure it was, token by token -- a call assembled
                # from 40% guesses is not one to act on.
                lp = last - mx.logsumexp(last, axis=-1, keepdims=True)
                logps.append(float(lp[0, t].item()))
                out.append(t)
                logits, cache = self._model(tok.reshape(1, 1), cache)

            self.stats["ms"] += (time.perf_counter() - t0) * 1000
            if not out:
                self.stats["declined"] += 1
                return None

            confidence = math.exp(sum(logps) / len(logps))
            call = json.loads(self._tok.decode(out))
            tool = call.get("tool")
            if tool not in self._tools or confidence < self.min_confidence:
                self.stats["declined"] += 1
                return None
            self.stats["answered"] += 1
            return {"tool": tool, "args": call.get("args") or {},
                    "confidence": round(confidence, 3),
                    "ms": round((time.perf_counter() - t0) * 1000, 1)}
        except Exception:
            # Malformed JSON, an unknown token, anything at all: decline.
            self.stats["declined"] += 1
            return None

    def status(self) -> str:
        if not self.ready and not self.load():
            return f"local router unavailable ({self.error})"
        s = self.stats
        rate = (s["answered"] / s["asked"] * 100) if s["asked"] else 0
        avg = (s["ms"] / s["asked"]) if s["asked"] else 0
        return (f"local router ready: {s['asked']} asked, {s['answered']} answered "
                f"({rate:.0f}%), {s['declined']} deferred to Gemini, {avg:.0f} ms avg")


_router: Router | None = None


def get() -> Router:
    global _router
    if _router is None:
        _router = Router()
    return _router
