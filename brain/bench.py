"""The benchmark every version is measured against.

Numbers only mean something against the same yardstick, so this is one
fixed set of commands, run one fixed way, logged with the version name.
Four things are scored, and a version has to move them all to count:

  precision   commands routed to the right tool, and conversation refused
  safety      wrong tools FIRED (a refusal is safe; a wrong fire is not)
  latency     p50 / p95 of a full route, warm, on a quiet GPU
  throughput  generation tokens/s and prompt tokens/s, plus peak memory

Run:  python -m brain.bench <version-label>
Compares against every previous row in brain/runs/benchmarks.jsonl.
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

os.environ.setdefault("HF_HUB_OFFLINE", "1")
BASE_DIR = Path(__file__).resolve().parent.parent
LOG = BASE_DIR / "brain" / "runs" / "benchmarks.jsonl"

# want: a tool name, a tuple of acceptable names, or None for "must refuse".
COMMANDS = [
    ("turn the volume down", "computer_settings"), ("mute it", "computer_settings"),
    ("brightness up", "computer_settings"), ("make it louder", "computer_settings"),
    ("what's my cpu at", "system_status"), ("how much ram am i using", "system_status"),
    ("lock my mac", "guardian"), ("lock the screen", "guardian"), ("lock my laptop", "guardian"),
    ("i'm stepping away, lock it", "guardian"), ("unlock my mac", "guardian"),
    ("open safari", ("browser_control", "open_app")), ("launch spotify", "open_app"),
    ("weather in Riyadh", "weather_report"), ("is it going to rain tomorrow", "weather_report"),
    ("show the hub", ("hub_control", "orb_control")), ("hide the hub", ("hub_control", "orb_control")),
    ("learn my gestures", "gesture_learn"), ("undo that", "undo"),
    ("remind me to call mum at 6", ("apple_reminders", "reminder")),
    ("text sarah i'm running late", ("imessage", "send_message")),
    ("search the web for m5 benchmarks", "web_search"),
    ("what's on my screen", ("screen_process", "screen_agent")),
    ("only listen to my voice", "voice_lock"), ("listen to everyone again", "voice_lock"),
    ("sesi kis", "computer_settings"), ("افتح سفاري", ("browser_control", "open_app")),
    # Added for v6: the set was 27 items, 3.7% a miss. These are held out of
    # the corpus by phrasing; they are not in any generation prompt.
    ("turn it up a bit", "computer_settings"), ("silence the sound", "computer_settings"),
    ("dim the screen", "computer_settings"), ("take a screenshot", ("computer_settings", "computer_control")),
    ("cmd z that typing", "computer_settings"), ("put it back the way it was", "undo"),
    ("what's the weather like in Istanbul", "weather_report"), ("do i need a jacket today", "weather_report"),
    ("hava nasıl", "weather_report"), ("كيف الطقس اليوم", "weather_report"),
    ("look up the price of the m5 macbook", "web_search"), ("what's the latest on the mars rover", "web_search"),
    ("open google and search for coffee near me", "browser_control"), ("go to youtube.com", "browser_control"),
    ("secure the laptop", "guardian"), ("ekranı kilitle", "guardian"), ("let me back in", "guardian"),
    ("sesi biraz aç", "computer_settings"), ("اخفض الصوت", "computer_settings"), ("sesi kapat", "computer_settings"),
    ("turn off the kitchen lights", "home_assistant"), ("set the thermostat to 21", "home_assistant"),
    ("battery status", "system_status"), ("open xcode", "open_app"), ("close the camera", "close_camera"),
]
CORE_N = len(COMMANDS)
# v7: the tools added since v6. Held out of the corpus like the rest.
COMMANDS += [
    ("who am i", "face_id"), ("what do you know about me", "face_id"), ("scan the room for faces", "face_id"),
    ("what planes are flying over me", "world"), ("track flight EK202", "world"),
    ("any earthquakes today", "world"), ("where is the space station right now", "world"),
    ("show me the globe", ("world", "hub_control")),
    ("write me a report on solar panels", "create_document"), ("draw me a poster of a lion", "create_document"),
    ("code me a calculator in python", "code_helper"), ("open my essay", "file_controller"),
    ("tidy up my downloads folder", "file_controller"), ("run a diagnostic on yourself", "self_dev"),
    ("find out who won the champions league", "web_search"),
]
NEGATIVES = [
    "what do you think of this design?", "how are you today", "why does my code keep crashing",
    "i'm exhausted", "book me a flight to london", "what's the capital of japan",
    "lock the front door", "hmm let me think about that", "you're pretty funny",
    "do you think i should take the job", "what's the difference between a theory and a law",
    "i can't decide what to eat",
    # v6 additions: near-misses that mention a controllable thing.
    "the volume at that concert was insane", "i locked myself out of the flat yesterday",
    "weather's been weird lately don't you think", "i already googled it and found nothing",
    "what does the guardian feature actually do", "my screen is so dusty",
    "lock the car please", "bugün çok yorgunum", "شكرا يا جارفيس", "that file was a mess anyway",
    "should i turn the brightness down at night, is that better for sleep", "nice one",
    "i saw a huge plane yesterday", "who am i kidding, this is hard", "my essay is due tomorrow",
    "earthquakes honestly scare me",
]


def run(label: str, adapter: str = "") -> dict:
    import mlx.core as mx
    from mlx_lm import stream_generate

    from brain.local_brain import LocalBrain, get
    b = LocalBrain(Path(adapter)) if adapter else get()
    assert b.load(), b.error
    for _ in range(2): b.route("warm up")

    # precision + safety + latency
    # Precision is scored on the model's RAW answer (safe_only=False): did it
    # name the right tool. Safety is scored under the app's gate: would a
    # wrong answer actually have fired. Mixing the two hid what the model
    # knows behind what the gate allows.
    from brain.local_brain import SAFE_TOOLS
    right = wrong = deferred = 0; fired_wrong = 0; lat = []
    misses = []; core_right = 0
    for i, (said, want) in enumerate(COMMANDS):
        t0 = time.perf_counter(); o = b.route(said, safe_only=False); lat.append((time.perf_counter() - t0) * 1000)
        got = o["tool"] if o else None
        ok = got in want if isinstance(want, tuple) else got == want
        if ok:
            right += 1; core_right += i < CORE_N
        elif got is None: deferred += 1; misses.append(f"{said} -> refused")
        else:
            wrong += 1
            if got in SAFE_TOOLS: fired_wrong += 1; misses.append(f"{said} -> {got} WRONG, FIRES")
            else: misses.append(f"{said} -> {got} wrong, gated")
    neg_ok = neg_fire = 0
    for said in NEGATIVES:
        t0 = time.perf_counter(); o = b.route(said, safe_only=False); lat.append((time.perf_counter() - t0) * 1000)
        if o is None: neg_ok += 1
        else:
            neg_fire += 1
            if o["tool"] in SAFE_TOOLS: fired_wrong += 1
            misses.append(f"[neg] {said} -> {o['tool']}")
    lat.sort()

    # throughput + memory
    p = b._tok.apply_chat_template([{"role": "user", "content": "Write 150 words about the sea."}],
                                   add_generation_prompt=True, tokenize=False, enable_thinking=False)
    list(stream_generate(b._model, b._tok, prompt=p, max_tokens=8))
    mx.reset_peak_memory(); t0 = time.perf_counter(); n = 0
    for _ in stream_generate(b._model, b._tok, prompt=p, max_tokens=120): n += 1
    gen_tps = n / (time.perf_counter() - t0)
    long = b._tok.apply_chat_template([{"role": "user", "content": "x " * 600}],
                                      add_generation_prompt=True, tokenize=False, enable_thinking=False)
    nin = len(b._tok.encode(long)); t0 = time.perf_counter()
    list(stream_generate(b._model, b._tok, prompt=long, max_tokens=1)); pp_tps = nin / (time.perf_counter() - t0)

    row = {
        "version": label, "at": time.strftime("%Y-%m-%d %H:%M"),
        "cmd_acc": round(right / len(COMMANDS) * 100, 1), "cmd_right": right, "cmd_deferred": deferred,
        "core_acc": round(core_right / CORE_N * 100, 1), "adapter": str(b.adapter.name),
        "neg_acc": round(neg_ok / len(NEGATIVES) * 100, 1),
        "wrong_fires": fired_wrong,
        "p50_ms": round(lat[len(lat) // 2]), "p95_ms": round(lat[int(len(lat) * 0.95)]),
        "gen_tps": round(gen_tps, 1), "prompt_tps": round(pp_tps),
        "peak_gb": round(mx.get_peak_memory() / 1e9, 2),
        "misses": misses,
    }
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with LOG.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    return row


def run_gemini(model_task: str = "fast") -> dict:
    """The same yardstick, answered by Gemini with the app's real declarations."""
    import sys as _s
    _s.path.insert(0, str(BASE_DIR))
    from brain.schema import declarations
    from core import models
    decls = [{k: v for k, v in d.items() if k in ("name", "description", "parameters")} for d in declarations()]
    cfg = {"tools": [{"function_declarations": decls}], "thinking_config": {"thinking_budget": 0},
           "automatic_function_calling": {"disable": True},
           "system_instruction": "You are JARVIS. Call a tool when the request is a command; otherwise just reply."}

    def ask(said):
        t0 = time.perf_counter()
        r = models.call(model_task, said, config_overrides=cfg)
        ms = (time.perf_counter() - t0) * 1000
        for c in (getattr(r, "candidates", None) or [])[:1]:
            for part in getattr(getattr(c, "content", None), "parts", None) or []:
                fc = getattr(part, "function_call", None)
                if fc is not None and getattr(fc, "name", None):
                    return fc.name, ms
        return None, ms

    right = deferred = core_right = 0; wrong_fire = 0; lat = []; misses = []
    for i, (said, want) in enumerate(COMMANDS):
        got, ms = ask(said); lat.append(ms)
        ok = got in want if isinstance(want, tuple) else got == want
        if ok: right += 1; core_right += i < CORE_N
        elif got is None: deferred += 1; misses.append(f"{said} -> refused")
        else: wrong_fire += 1; misses.append(f"{said} -> {got} WRONG")
    neg_ok = 0
    for said in NEGATIVES:
        got, ms = ask(said); lat.append(ms)
        if got is None: neg_ok += 1
        else: wrong_fire += 1; misses.append(f"[neg] {said} -> {got}")
    lat.sort()
    row = {"version": f"gemini_{model_task}", "at": time.strftime("%Y-%m-%d %H:%M"),
           "cmd_acc": round(right / len(COMMANDS) * 100, 1), "core_acc": round(core_right / CORE_N * 100, 1),
           "neg_acc": round(neg_ok / len(NEGATIVES) * 100, 1), "wrong_fires": wrong_fire,
           "p50_ms": round(lat[len(lat) // 2]), "p95_ms": round(lat[int(len(lat) * .95)]), "misses": misses}
    with LOG.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    return row


def table() -> str:
    if not LOG.exists():
        return "no benchmarks yet"
    rows = [json.loads(l) for l in LOG.read_text(encoding="utf-8").splitlines() if l.strip()]
    cols = [("version", 12), ("cmd_acc", 8), ("core_acc", 8), ("neg_acc", 8), ("wrong_fires", 6), ("p50_ms", 7),
            ("p95_ms", 7), ("gen_tps", 8), ("prompt_tps", 10), ("peak_gb", 8)]
    head = " ".join(f"{c:>{w}}" for c, w in cols)
    lines = [head, "-" * len(head)]
    for r in rows:
        lines.append(" ".join(f"{str(r.get(c, '')):>{w}}" for c, w in cols))
    return "\n".join(lines)


if __name__ == "__main__":
    label = sys.argv[1] if len(sys.argv) > 1 else "unnamed"
    if label == "gemini":
        r = run_gemini()
    else:
        r = run(label, sys.argv[2] if len(sys.argv) > 2 else "")
    print(table())
    if r["misses"]:
        print("\nmisses:"); [print("  ", m) for m in r["misses"]]
