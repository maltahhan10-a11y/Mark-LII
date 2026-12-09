"""Benchmark a model served by LM Studio's OpenAI-compatible API.

Measures: load/TTFT, streaming tok/s, tool-calling (one probe), structured
output (one probe), and LM Studio process RSS before/after. Writes JSON to
stdout; redirect into research/model-evaluations/. No fabricated numbers:
every field comes from this run on this machine.

Usage: python bench_lmstudio.py [model_id] [base_url]
"""
import json
import subprocess
import sys
import time

import requests

MODEL = sys.argv[1] if len(sys.argv) > 1 else "qwen3-8b-q4_k_m"
BASE = (sys.argv[2] if len(sys.argv) > 2 else "http://localhost:1234").rstrip("/")


def lmstudio_rss_mb() -> float:
    out = subprocess.run(["ps", "-axo", "rss,comm"], capture_output=True, text=True).stdout
    total = 0
    for line in out.splitlines()[1:]:
        if "LM Studio" in line or "lms" in line.lower():
            try:
                total += int(line.split()[0])
            except Exception:
                pass
    return round(total / 1024, 1)


def stream(prompt, max_tokens=200, tools=None):
    # Qwen3 thinking model: without /no_think the whole budget goes to
    # reasoning_content and content stays empty (measured 2026-12-06).
    payload = {"model": MODEL,
               "messages": [{"role": "user", "content": prompt + " /no_think"}],
               "stream": True, "max_tokens": max_tokens, "temperature": 0.2}
    if tools:
        payload["tools"] = tools
        payload["tool_choice"] = "auto"
    t0 = time.perf_counter()
    ttft = None
    text, frags = "", {}
    with requests.post(f"{BASE}/v1/chat/completions", json=payload, timeout=600,
                       stream=True) as r:
        r.raise_for_status()
        for raw in r.iter_lines():
            if not raw:
                continue
            line = raw.decode("utf-8", "replace") if isinstance(raw, bytes) else raw
            if not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if data == "[DONE]":
                break
            try:
                chunk = json.loads(data)
            except json.JSONDecodeError:
                continue
            delta = (chunk.get("choices") or [{}])[0].get("delta", {})
            if delta.get("content"):
                if ttft is None:
                    ttft = time.perf_counter() - t0
                text += delta["content"]
            for tc in delta.get("tool_calls") or []:
                f = frags.setdefault(tc.get("index", 0), {"name": "", "arguments": ""})
                fn = tc.get("function") or {}
                f["name"] += fn.get("name") or ""
                f["arguments"] += fn.get("arguments") or ""
    total = time.perf_counter() - t0
    return {"ttft_s": round(ttft, 3) if ttft else None, "total_s": round(total, 2),
            "text": text[:400], "tool_calls": list(frags.values())}


def main():
    models = requests.get(f"{BASE}/v1/models", timeout=10).json()
    ids = [m.get("id") for m in models.get("data", [])]
    result = {"model_arg": MODEL, "served_models": ids,
              "rss_mb_before": lmstudio_rss_mb(), "probes": {}}
    # warm-up doubles as model load measurement
    t0 = time.perf_counter()
    warm = stream("Say hello in one short sentence.", max_tokens=32)
    result["first_request_s"] = round(time.perf_counter() - t0, 2)
    result["probes"]["warmup"] = warm
    result["rss_mb_after_load"] = lmstudio_rss_mb()
    gen = stream("Write one paragraph (about 150 words) about why watches "
                 "measure time the way they do.", max_tokens=200)
    result["probes"]["generation"] = gen
    # tok/s from a timed non-streaming completion (usage gives exact counts)
    t0 = time.perf_counter()
    r = requests.post(f"{BASE}/v1/chat/completions", timeout=600, json={
        "model": MODEL, "temperature": 0.2, "max_tokens": 256,
        "messages": [{"role": "user", "content":
                      "Write one paragraph (about 150 words) about why watches "
                      "measure time the way they do. /no_think"}]})
    dt = time.perf_counter() - t0
    usage = r.json().get("usage") or {}
    ct = usage.get("completion_tokens") or 0
    result["probes"]["throughput"] = {
        "seconds": round(dt, 2), "completion_tokens": ct,
        "tok_per_s": round(ct / dt, 1) if dt and ct else None,
        "prompt_tokens": usage.get("prompt_tokens")}
    # structured output probe
    sob = stream('Reply with ONLY a JSON object: {"city": "Riyadh", '
                 '"population_millions": 7.7} — copy these values.', max_tokens=64)
    ok = False
    try:
        json.loads(sob["text"][sob["text"].index("{"):sob["text"].rindex("}") + 1])
        ok = True
    except Exception:
        pass
    result["probes"]["structured_output"] = {**sob, "parsed_ok": ok}
    # tool-calling probe
    tools = [{"type": "function", "function": {
        "name": "get_weather", "description": "Get weather for a city",
        "parameters": {"type": "object",
                       "properties": {"city": {"type": "string"}},
                       "required": ["city"]}}}]
    tc = stream("What is the weather in Riyadh?", max_tokens=96, tools=tools)
    result["probes"]["tool_call"] = {**tc, "called": bool(tc["tool_calls"])}
    result["rss_mb_end"] = lmstudio_rss_mb()
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
