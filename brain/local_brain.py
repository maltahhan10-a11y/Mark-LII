"""The fine-tuned model, in service.

What this is: Qwen3-4B, 4-bit, with a LoRA adapter trained in this repo on
this assistant's own tool schema and the phrasings distilled from its own
behaviour. The base supplies English, Arabic and Turkish; the adapter
supplies everything specific to this machine -- that `computer_settings`
takes 55 actions, that "sesi kis" is one of them, that a request with no
matching tool should be answered rather than forced into one.

Why it exists, in one line: Gemini's free tier is 500 requests a day and an
evening of real use spends it. This has no quota. It answers every routine
command in under a second, offline, for as long as the laptop has power --
which is the actual thing that was wanted.

It is not a replacement for Gemini and does not pretend to be. Gemini stays
for vision, for open conversation and for anything the adapter is not
confident about. The division is by confidence, not by preference: a parsed
call naming a real tool is acted on, and everything else goes upstream.
"""
from __future__ import annotations

import json
import re
import threading
import time
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
ADAPTER = BASE_DIR / "brain" / "adapters_4b_v6"
MODEL = "mlx-community/Qwen3-4B-Instruct-2507-4bit"
# A tool call is 15-30 tokens. Allowing 96 meant every answer paid for
# tokens it never used, because generation only stops at the limit.
MAX_TOKENS = 40

# Which calls are safe to act on without Gemini seeing them first.
# Measured routing accuracy over the whole tool set is 66%, which is far
# too low to act on blind -- but the misses are concentrated in tools with
# genuinely overlapping jobs (todoist vs apple_reminders, imessage vs
# send_message, file_controller vs file_processor). These are the ones with
# no sibling to be confused with and little cost if they are: adjusting a
# setting, reading a number, locking the screen. Everything else goes to
# Gemini, which is what it was always going to do before this existed.
SAFE_TOOLS = frozenset({
    "computer_settings", "system_status", "guardian", "hub_control",
    "orb_control", "open_app", "weather_report", "close_camera",
    "screen_process", "gesture_learn", "undo",   # voice_lock removed: "lock" collides with guardian
    "browser_control",   # opening a page or a search: low cost if wrong
})
# v7 answers with a calibrated confidence, so it may also act on tools whose
# worst case is a wrong answer or an undoable file -- but only when sure.
# Anything that sends, deletes or rewrites code still goes through Gemini.
SAFE_TOOLS_V7 = SAFE_TOOLS | frozenset({
    "web_search", "world", "face_id", "create_document", "file_controller",
    "public_data", "screen_agent", "apple_reminders", "reminder",
})
UNSAFE_ACTIONS = {("file_controller", "delete"), ("file_controller", "move"),
                  ("face_id", "forget"), ("face_id", "save_lookup"), ("screen_agent", "do")}


# One job, one tool. computer_settings.lock_screen and guardian.lock both
# lock the Mac; guardian is the one that knows who is allowed back in, so a
# lock request is always routed there whichever way the model phrases it.
CANONICAL = {
    ("computer_settings", "lock_screen"): ("guardian", {"action": "lock"}),
}


class LocalBrain:
    """Loaded once, asked often. Declines rather than guesses."""

    def __init__(self, adapter: Path | None = None):
        self.adapter = adapter or ADAPTER
        self._model = self._tok = None
        self._system = ""
        self._tools: set[str] = set()
        self._lock = threading.Lock()
        self._fast = None                       # v7 FastRouter, when the adapter is v7
        self.fmt: dict | None = None
        self.error = ""
        self.stats = {"asked": 0, "routed": 0, "deferred": 0, "ms": 0.0}

    @property
    def ready(self) -> bool:
        return self._model is not None

    def load(self) -> bool:
        with self._lock:
            if self._model is not None:
                return True
            try:
                import os
                # The whole point of this model is that it works with no
                # network. mlx_lm's loader still asks the Hub whether the
                # cached weights are current, and a dropped connection there
                # turned into "local brain unavailable". Offline mode makes
                # it use what is on disk, which is what we want regardless.
                os.environ.setdefault("HF_HUB_OFFLINE", "1")
                from mlx_lm import load as mlx_load

                from brain.fastpath import FastRouter, load_format
                from brain.finetune_data import _tool_catalogue
                from brain.schema import declarations

                if not (self.adapter / "adapters.safetensors").exists():
                    self.error = "no adapter trained yet"
                    return False
                self.fmt = load_format(self.adapter)
                self._model, self._tok = mlx_load(
                    (self.fmt or {}).get("base") or MODEL, adapter_path=str(self.adapter))
                self._tools = {t["name"] for t in declarations()}
                if self.fmt:
                    self._fast = FastRouter(self._model, self._tok, self.fmt)
                    self._fast.route("warm up")          # compile kernels before the first real ask
                    return True
                # Exactly the prompt the adapter was trained against.
                self._system = (
                    "You are JARVIS's tool router.\n[TOOLS]\n" + _tool_catalogue() +
                    '\nReply with ONLY a JSON object: {"tool": "<name>", "args": {...}}.'
                    ' If no tool fits, reply exactly: {"tool": "none", "args": {}}')
                self._tools = {t["name"] for t in declarations()}
                # The system prompt is ~576 tokens and identical on every
                # call. Measured: prefilling it once and reusing the KV
                # cache cut routing latency by 42%. `enable_thinking=False`
                # matters as much -- without it the Qwen3 base emits an
                # empty <think></think> before every answer, six tokens of
                # nothing at the top of every call.
                from mlx_lm.models.cache import make_prompt_cache
                from mlx_lm import generate as _gen
                self._sys_text = self._tok.apply_chat_template(
                    [{"role": "system", "content": self._system}],
                    tokenize=False, enable_thinking=False)
                self._base_cache = make_prompt_cache(self._model)
                _gen(self._model, self._tok, prompt=self._sys_text, max_tokens=1,
                     prompt_cache=self._base_cache, verbose=False)
                return True
            except Exception as exc:
                self.error = str(exc)
                return False

    def route(self, said: str, safe_only: bool = True) -> dict | None:
        """A tool call for `said`, or None meaning 'let Gemini handle it'."""
        if not (said and said.strip()) or not self.load():
            return None
        from mlx_lm import generate

        t0 = time.perf_counter()
        self.stats["asked"] += 1
        if self._fast is not None:
            return self._route_v7(said, safe_only, t0)
        try:
            import copy
            full = self._tok.apply_chat_template(
                [{"role": "system", "content": self._system},
                 {"role": "user", "content": said.strip()}],
                add_generation_prompt=True, tokenize=False, enable_thinking=False)
            # Only the part after the cached system prefix needs computing.
            suffix = full[len(self._sys_text):] if full.startswith(self._sys_text) else full
            # The adapter learned to open every answer with an empty
            # <think></think> block -- five tokens of nothing, 23% of a tool
            # call, at generation speed. Handing those tokens over as prompt
            # instead costs them at prompt-processing speed, ~13x faster,
            # and the model carries straight on with the JSON.
            if not suffix.rstrip().endswith("</think>"):
                suffix = suffix + "<think>\n\n</think>\n\n"
            cache = copy.deepcopy(self._base_cache)
            raw = generate(self._model, self._tok, prompt=suffix,
                           max_tokens=MAX_TOKENS, prompt_cache=cache, verbose=False)
            ms = (time.perf_counter() - t0) * 1000
            self.stats["ms"] += ms

            match = re.search(r"\{.*\}", raw, re.S)
            if not match:
                self.stats["deferred"] += 1
                return None
            call = json.loads(match.group(0))
            tool = call.get("tool")
            # "none" is a real, trained answer -- the model saying this is
            # conversation, not a command -- and it defers just like a
            # failure does, but it is not a failure.
            if tool not in self._tools:
                self.stats["deferred"] += 1
                return None
            args = call.get("args") or {}
            canon = CANONICAL.get((tool, args.get("action")))
            if canon:
                tool, args = canon[0], dict(canon[1])
            if safe_only and tool not in SAFE_TOOLS:
                # It probably has this right, but "probably" is not a
                # standard to fire a tool on somebody's machine.
                self.stats["deferred"] += 1
                return None
            self.stats["routed"] += 1
            return {"tool": tool, "args": args, "ms": round(ms, 1), "confidence": 1.0}
        except Exception as exc:
            self.error = str(exc)
            self.stats["deferred"] += 1
            return None

    def _route_v7(self, said: str, safe_only: bool, t0: float) -> dict | None:
        try:
            with self._lock:
                call = self._fast.route(said.strip())
        except Exception as exc:
            self.error = str(exc)
            call = None
        ms = (time.perf_counter() - t0) * 1000
        self.stats["ms"] += ms
        threshold = float((self.fmt or {}).get("threshold", 0.6))
        if (not call or call["tool"] not in self._tools or call["confidence"] < threshold):
            self.stats["deferred"] += 1
            return None
        tool, args = call["tool"], call["args"]
        canon = CANONICAL.get((tool, args.get("action")))
        if canon:
            tool, args = canon[0], dict(canon[1])
        if safe_only and (tool not in SAFE_TOOLS_V7 or (tool, args.get("action")) in UNSAFE_ACTIONS
                          or call["confidence"] < max(threshold, 0.85)):
            self.stats["deferred"] += 1
            return None
        self.stats["routed"] += 1
        return {"tool": tool, "args": args, "ms": round(ms, 1), "confidence": call["confidence"]}

    def status(self) -> str:
        if not self.ready and not self.load():
            return f"local brain unavailable ({self.error})"
        s = self.stats
        avg = s["ms"] / s["asked"] if s["asked"] else 0
        return (f"local brain ready (Qwen3-4B + your adapter): {s['asked']} asked, "
                f"{s['routed']} routed, {s['deferred']} to Gemini, {avg:.0f} ms avg")


_brain: LocalBrain | None = None


def get() -> LocalBrain:
    global _brain
    if _brain is None:
        _brain = LocalBrain()
    return _brain


def warm_async() -> None:
    threading.Thread(target=lambda: get().load(), daemon=True,
                     name="local-brain-warm").start()
