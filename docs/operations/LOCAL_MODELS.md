# Local models — LM Studio setup (Phase 5)

## Installed
- **Qwen3-8B-Instruct, GGUF Q4_K_M** — `lmstudio-community/Qwen3-8B-GGUF` (quantized by bartowski), base `Qwen/Qwen3-8B`, **Apache-2.0**. File `Qwen3-8B-Q4_K_M.gguf` in `~/.lmstudio/models/lmstudio-community/Qwen3-8B-GGUF/`. Context 32,768 in GGUF metadata; Mark LII runs **8,192** initially (benchmark 16K only after stable).
- Pre-existing: Qwen3.5-9B MLX 4-bit, Qwen2.5-Coder-14B MLX 4-bit, nomic-embed-text-v1.5 GGUF (11434-style embeddings bundled).
- Do **not** load Ollama `qwen3.8:27b` (17.7 GB weights > 16 GB unified RAM).

## Server
LM Studio 0.4.29+2. Start the local server (`~/.lmstudio/bin/lms server start` or the app's Developer tab) → OpenAI-compatible API at `http://localhost:1234/v1`. Verify: `curl http://localhost:1234/v1/models` — served id is `qwen3-8b`.
Pinned load (8K ctx, parallel 1, full GPU offload):
`~/.lmstudio/bin/lms load qwen3-8b -c 8192 --parallel 1 --gpu max` (measured 19.7 s, 4.68 GiB).
**Qwen3 thinking:** the model burns its token budget in `reasoning_content` and returns empty content unless thinking is disabled. `core/inference.LMStudioProvider` appends `/no_think` for qwen3 models (verified live; `chat_template_kwargs` is ignored by LM Studio).

## Mark LII config (`config/api_keys.json`)
```json
"llm_provider": "openai",
"llm_url": "http://localhost:1234",
"llm_model": "qwen3-8b",
"local_first": true,
"local_only": false,
"inference": {"lmstudio_url": "http://localhost:1234",
              "lmstudio_model": "qwen3-8b",
              "prefer_local": true, "parallel": 1, "context_tokens": 8192}
```
(Model id must match what `/v1/models` reports — confirm after first load.)

## Checks
- `python3 -c "from core.inference import SERVICE; print(SERVICE.status())"` — health, models, queue state.
- Local Only Mode: set `"local_only": true` (or `core.inference.set_local_only(True)`); cloud calls then fail loudly instead of falling back.

## Heavy specialist — Qwen3-14B Q4_K_M (installed 2026-12-06)
File `Qwen3-14B-Q4_K_M.gguf` (9,001,753,376 B, SHA-256 `712c0791…c58555`) in `~/.lmstudio/models/lmstudio-community/Qwen3-14B-GGUF/`, served id `qwen3-14b`. Measured: load 12.9 s / 8.38 GiB, 5.4 tok/s, TTFT 1.6–1.9 s warm, tool + structured probes pass (`qwen3-14b-bench-2026-12-06.json`).
**One model resident at a time.** Manual swap: `lms unload qwen3-8b && lms load qwen3-14b -c 8192 --parallel 1 --gpu max` (and reverse). Programmatically: `InferenceService.complete("heavy", ...)` auto-swaps via `ensure_heavy_loaded()`. Do not load both simultaneously (13+ GiB weights + OS/app > 16 GB).
