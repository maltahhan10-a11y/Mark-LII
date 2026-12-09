# Model routing

Implemented in `core/inference.py` (Phase 6) on top of `core/models.py` (cloud candidate chains).

## Providers
| Provider | Backend | Capabilities |
|---|---|---|
| `lmstudio` | LM Studio OpenAI-compatible `:1234` | text, tools, streaming — primary local model Qwen3-8B Q4_K_M @ 8K ctx |
| `ollama` | Ollama `:11434` via `core/llm_client.py` | text, tools, streaming (secondary) |
| `mlx` | `brain/local_brain.py` Qwen3-4B + LoRA | tool classification only, no generation |
| `gemini` | `core/models.py` candidate chains × keys | text/code/vision/image/search/live voice |

## Routing rules (`route_for(task)`)
- **Local Only Mode on** (`"local_only": true`): local provider only. Vision on the text-only local model raises `LocalOnlyError` with a plain explanation — never a silent cloud call. Toggle via `core.inference.set_local_only(bool)` (persists to config) — UI surface lands in Phase 4.
- **`prefer_local` / legacy `local_first: true`**: text/fast/code tasks try LM Studio first; cloud remains fallback on local failure. Vision stays cloud (no local vision model configured yet).
- **Default**: cloud, exactly as before Phase 6.

`core/models.call` diverts only plain-text contents (str / text parts). Tool-call history and images use the Gemini path because their part types and thought signatures are Gemini-specific; the Phase 3 orchestrator will drive tools through `InferenceService` directly instead.

## Shared inference queue
`InferenceService` serialises local generation through a semaphore (`parallel=1` default): many agents, one loaded model. State (`active_provider/model`, queue depth, requests, errors, last latency) is exposed via `status()` for the command center. Cancellation via `threading.Event`; timeouts via HTTP timeout.

## Config
```json
"local_only": false,
"inference": {"lmstudio_url": "http://localhost:1234",
              "lmstudio_model": "qwen3-8b-q4_k_m",
              "prefer_local": true,
              "parallel": 1,
              "context_tokens": 8192}
```
Legacy `llm_provider/llm_url/llm_model` honoured as fallbacks (this also revives the previously dead `llm_client` local path).
