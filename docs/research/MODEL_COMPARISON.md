# Model comparison (measured, M5 / 16 GB)

Rule: no model is selected on marketing benchmarks. Numbers below are measured on this machine or explicitly marked pending. GGUF Q4_K_M unless stated.

| Model | Params | Quant | Size on disk | Memory (measured) | Tok/s | TTFT | Tool-calling | Structured output | Verdict |
|---|---|---|---|---|---|---|---|---|---|
| **Qwen3-8B (GGUF)** lmstudio-community | 8.2B | Q4_K_M | 4,794 MB file (SHA-256 `a7676d25…a8f35f`) | LM Studio total RSS 6.2–6.5 GB loaded (model 4.68 GiB; load 19.7 s) | **12.4 tok/s** measured* | 0.40–0.69 s warm | probe passed (`get_weather{"city":"Riyadh"}`) | probe parsed OK | **Primary local model** (brief), Apache-2.0, bartowski quant. Served id `qwen3-8b`, ctx 8,192, parallel 1, GPU max. `/no_think` required (thinking burns budget → empty content). Raw: `qwen3-8b-bench-2026-12-06.json` |
| Qwen3.5-9B MLX | 9B | 4-bit MLX | 5.98 GB | — | — | — | multimodal | — | Already installed; candidate vision/local alt, evaluate Phase 7 |
| Qwen2.5-Coder-14B MLX | 14B | 4-bit MLX | 8.33 GB | — | — | — | coding | — | Already installed; coding comparison only, never co-load with 8B |
| Qwen3-4B MLX + LoRA (brain/) | 4B | 4-bit MLX | adapters on disk | in-process | route in tens of ms | n/a | 66% routing accuracy in-repo; misses in overlapping tools | JSON router output | **Keep** as classifier/router; safe-tool allowlist guards firing |
| Ollama `qwen3.8:27b` Q4_K_M | 27.3B | Q4_K_M | 17.7 GB | **exceeds 16 GB RAM** | — | — | — | — | **Removed 2026-12-06** (~10 GB reclaimed) |
| **Qwen3-14B (GGUF)** lmstudio-community | 14B | Q4_K_M | 9,001,753,376 B (8.38 GiB) | est. ~9.4 GiB resident @8K (q8 KV) — sole-loaded only; not separately measured | **5.4 tok/s** measured† | 1.56–1.86 s warm | probe passed (`get_weather{"city":"Riyadh"}`) | probe parsed OK (`{"city":"Riyadh","population_millions":7.7}`) | **Heavy specialist** (validated by DeepSeek research session 2026-12-06). Apache-2.0. Unload 8B before loading. |
| DeepSeek-R1-Distill-Qwen-14B | 14B | Q4_K_M | 8.99 GB (8.37 GiB) | est. ~9.5 GiB @8K | — | — | template has tool tokens but SFT'd on reasoning traces; weak tool fit | — | MIT. Wins pure math/AIME reasoning (README table) but always-on CoT + official "avoid system prompts" + temp 0.6 rule conflict with an agent assistant. **Not** the heavy generalist; candidate for offline reasoning-only slot. |
| DeepSeek-R1-Distill-Qwen-7B | 7.6B | Q4_K_M | 4.68 GB (4.36 GiB) | est. ~4.9 GiB @8K | — | — | as 14B distill | — | MIT. Only DeepSeek worth adding if co-residency with 8B ever required. Not installed. |
| DeepSeek-V3 / R1 full 671B MoE | 671B (37B active) | FP8 688.7 GB | **641 GiB ≈ 40× RAM** | — | — | — | — | — | **Rejected quantitatively.** Even hypothetical Q4 (~400 GB est.) >12× RAM. |
| DeepSeek-R1-Distill-Qwen-32B | 32.8B | Q4_K_M | 19.85 GB (18.49 GiB) | weights alone > RAM | — | — | — | — | **Rejected.** |
| Gemma 3 12B-it | 12B | Q4_K_M | 7.30 GB (6.80 GiB) +mmproj | est. ~7.9 GiB @8K (most headroom) | — | — | no tool block in template | — | Gemma licence + gated. Backup multimodal option; not installed (Qwen3.5-9B MLX already covers vision locally). |
| Phi-4 | 14.7B | Q4_K_M | 8.89 GB (8.28 GiB) | est. ~9.5 GiB @8K | — | — | no tool block | — | MIT, math/code chat niche. Backup only. |
| Gemini (cloud) | — | — | — | — | streaming | ~2 s vision read in-repo | native | native | Retained: live voice, vision, tool-history loops; quota-bound (~500/day free tier) |

\* Measured 2026-12-06 with `research/model-evaluations/bench_lmstudio.py` (non-streaming 194-token completion in 15.61 s; streaming generation probe consistent). Machine was also running desktop apps — treat as a floor, re-measure idle in Phase 12. Warm first request 1.11 s; cold load 19.72 s via `lms load -c 8192 --parallel 1 --gpu max`.

† Measured 2026-12-06 in the same bench pass (`qwen3-14b-bench-2026-12-06.json`): 171 completion tokens in 31.66 s = 5.4 tok/s; warm TTFT 1.56 s (short prompt) and 1.80 s (generation), structured output and native tool call both passed. Cold load 12.9 s via `lms load -c 8192 --parallel 1 --gpu max` (8B must be unloaded first; 8B+14B do not co-reside in 16 GB). RSS fields in that file are the bench client process (~1.7 GB), not the model — do not read them as model footprint. Re-measure idle with the model loaded before quoting.

## Memory budget check (Qwen3-8B Q4_K_M @ 8K)
Weights ~4.9 GB (file ~4.4–5.0 GB) + KV cache 8K ~0.4–0.8 GB + runtime ~0.5 GB ≈ 6 GB. Plus macOS ~3.5 GB, Mark LII ~1.5 GB, browser 1–2 GB → fits in 16 GB with ~3 GB headroom. 16K context only after 8K is stable (KV roughly doubles). Fill measured columns after Phase 5 benchmark; do not estimate tok/s.
