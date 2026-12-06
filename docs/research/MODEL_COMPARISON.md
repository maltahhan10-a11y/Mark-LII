# Model comparison (measured, M5 / 16 GB)

Rule: no model is selected on marketing benchmarks. Numbers below are measured on this machine or explicitly marked pending. GGUF Q4_K_M unless stated.

| Model | Params | Quant | Size on disk | Memory (measured) | Tok/s | TTFT | Tool-calling | Structured output | Verdict |
|---|---|---|---|---|---|---|---|---|---|
| **Qwen3-8B (GGUF)** lmstudio-community | 8.2B | Q4_K_M | 4,794 MB file (SHA-256 `a7676d25…a8f35f`) | LM Studio total RSS 6.2–6.5 GB loaded (model 4.68 GiB; load 19.7 s) | **12.4 tok/s** measured* | 0.40–0.69 s warm | probe passed (`get_weather{"city":"Riyadh"}`) | probe parsed OK | **Primary local model** (brief), Apache-2.0, bartowski quant. Served id `qwen3-8b`, ctx 8,192, parallel 1, GPU max. `/no_think` required (thinking burns budget → empty content). Raw: `qwen3-8b-bench-2026-12-06.json` |
| Qwen3.5-9B MLX | 9B | 4-bit MLX | 5.98 GB | — | — | — | multimodal | — | Already installed; candidate vision/local alt, evaluate Phase 7 |
| Qwen2.5-Coder-14B MLX | 14B | 4-bit MLX | 8.33 GB | — | — | — | coding | — | Already installed; coding comparison only, never co-load with 8B |
| Qwen3-4B MLX + LoRA (brain/) | 4B | 4-bit MLX | adapters on disk | in-process | route in tens of ms | n/a | 66% routing accuracy in-repo; misses in overlapping tools | JSON router output | **Keep** as classifier/router; safe-tool allowlist guards firing |
| Ollama `qwen3.8:27b` Q4_K_M | 27.3B | Q4_K_M | 17.7 GB | **exceeds 16 GB RAM** | — | — | — | — | **Do not load**; remove model to reclaim 17.7 GB |
| Gemini (cloud) | — | — | — | — | streaming | ~2 s vision read in-repo | native | native | Retained: live voice, vision, tool-history loops; quota-bound (~500/day free tier) |

\* Measured 2026-12-06 with `research/model-evaluations/bench_lmstudio.py` (non-streaming 194-token completion in 15.61 s; streaming generation probe consistent). Machine was also running desktop apps — treat as a floor, re-measure idle in Phase 12. Warm first request 1.11 s; cold load 19.72 s via `lms load -c 8192 --parallel 1 --gpu max`.

## Memory budget check (Qwen3-8B Q4_K_M @ 8K)
Weights ~4.9 GB (file ~4.4–5.0 GB) + KV cache 8K ~0.4–0.8 GB + runtime ~0.5 GB ≈ 6 GB. Plus macOS ~3.5 GB, Mark LII ~1.5 GB, browser 1–2 GB → fits in 16 GB with ~3 GB headroom. 16K context only after 8K is stable (KV roughly doubles). Fill measured columns after Phase 5 benchmark; do not estimate tok/s.
