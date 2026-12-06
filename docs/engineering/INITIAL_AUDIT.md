# Mark LII — Initial Engineering Audit (Phase 0)

**Date:** 2026-12-06 · **Auditor:** Principal architect pass · **Repo:** Mark-LII (local clone of github.com/maltahhan10-a11y/Mark-LII)
**Hardware baseline:** Apple M5, 16 GB unified memory, 512 GB SSD (460 GiB volume, ~160 GiB free), macOS, Python 3.14.7 system / project `venv/`
**Method:** source inspection of every entry point and subsystem; live checks of LM Studio, Ollama, config, processes; full test-suite run. No code was modified for this audit.

---

## 1. Existing architecture

Mark LII is a **single-process Python desktop assistant** (PyQt6) with a Gemini Live voice session at its centre, ~50 tool modules, a plugin system, a phone dashboard, and a hand-rolled local MLX router. There is no service layer, no database server, and no separate agent process.

| Layer | Files | Role |
|---|---|---|
| Entry point | `main.py` (3,532 lines) | Re-execs into `venv/` if needed; owns the Gemini Live session, mic/speaker streams, tool dispatch (`_execute_tool`), prompt assembly, key rotation |
| UI | `ui.py` (6,828 lines), `hub_*.py` (13 files), `orb3d/` (web orb/globe/hub HTML+JS), `overlay.py` | PyQt6 HUD, orb, hub views, boot animation, log panel, plugin manager, camera feed |
| Voice | `core/speech_output.py`, `core/voice_gate.py`, `core/audio_devices.py`, `core/stt.py`, `core/tts.py`, `core/local_speech.py` | Jitter-buffered playback, voice lock (Silero VAD + WeSpeaker), device probing, Whisper/Vosk STT, EdgeTTS/Kokoro/ElevenLabs TTS, offline speech fallback |
| Brain (cloud) | `core/models.py`, `core/prompt.txt` | Task-routed Gemini model selection with candidate chains + pooled clients + mtime-cached config |
| Brain (local) | `core/llm_client.py`, `brain/` | Ollama / OpenAI-compatible client; MLX-LM LoRA router (Qwen3-4B, v6/v7 adapters) trained on this repo's tool schema |
| Tools/actions | `actions/` (49 modules) | File controller, browser, screen agent, code/dev agents, Apple native, messaging, smart home, Blender, sketchlab, harness, etc. |
| Agents | `actions/agents.py`, `actions/harness.py`, `plugins/agent_team.py` | Static 6-item launcher catalogue; ephemeral 8-step goal loop; one-shot mission team plugin |
| Memory | `memory/memory_manager.py`, `memory/journal.py`, `memory/config_manager.py`, `memory/long_term.json` | JSON key-value store, lexical recall, session summaries, daily journal |
| Plugins | `core/plugin_loader.py`, `core/plugin_host.py`, `plugins/` (24 files) | Drop-in `.py` plugins with `PLUGIN` dict + `run()`; hooks for pages/Holo/services/events |
| Dashboard | `dashboard/server.py` (1,152 lines), `dashboard/phone.py`, `dashboard/car.py`, static HTML | FastAPI phone remote: QR pairing, encrypted commands, mic relay, file transfer, WebSocket |
| Scheduler | `core/scheduler.py`, `actions/routines.py`, `actions/timers.py`, `actions/reminder.py` | Single daemon thread; timers/alarms/focus/routines persisted to `config/schedule.json` |
| Vision/gesture/guardian | `core/gestures.py` (1,759), `core/gesture_model.py`, `core/guardian.py`, `core/face_track.py`, `actions/screen_agent.py`, `actions/screen_processor.py` | MediaPipe gestures + personal pose model, face-scan lock, screen takeover loop |
| iOS / Blender | `ios/JarvisDrive/`, `blender_bridge/` | JarvisDrive app; Blender build-script bridge |
| Tests | `tests/` (35 files) | 379 tests, all passing (see baseline) |

**Entry points:** `main.py` (assistant), `setup.py` (first-run wizard), `dashboard/server.py` (phone), `tools/gesture_enroll.py`, `tools/gesture_trainer.py`, `tools/voice_enroll.py`, `brain/train.py`, `brain/bench.py`.

## 2. Existing functionality (genuinely implemented)

- **Voice conversation** via Gemini Live (`gemini-2.5-flash-native-audio-preview-12-2025`) with barge-in, session resumption handles, bounded mic queue, voice picker (5 native voices), reactive HUD levels from real PCM.
- **~50 tools** dispatched from `main.py` TOOL_DECLARATIONS + plugins: apps, web search (Gemini-grounded + DuckDuckGo), files, documents/images, code build, dev agent, browser (Playwright, real profiles), desktop/computer control, screen vision + takeover, messaging (iMessage/WhatsApp/Telegram paths), calendar/mail/notes/reminders (Apple native), Todoist, Home Assistant, YouTube, games, weather, world data, maps, timers/routines, sketchlab, Blender, phone calling (Continuity, gated), voice lock, guardian, self-dev.
- **Undo** (`core/undo.py`): file & setting reversals journalled in-memory.
- **Unforgeable confirmation** (`core/confirm.py`): UI/Touch-ID-issued token for shutdown/restart/WiFi; model cannot self-confirm. This is well designed — retain.
- **Guardian** face-scan lock + phone ALLOW/DENY; **voice lock** speaker gate; **gesture** personal pose model with distractor training.
- **Memory with prompt budgeting** (see §5), session summaries, morning briefing, proactive check-ins, background topic monitoring, system monitor.
- **Local router**: fine-tuned Qwen3-4B MLX adapters (`brain/adapters_4b_v6`, v7 variants) route routine typed commands offline in tens of ms, with confidence gating and a safe-tool allowlist. Measured in-repo: ~66% routing accuracy, misses concentrated in overlapping tools.
- **Plugin engine** with validation, collision rejection, crash isolation, enable/disable without restart.
- **Self-dev**: propose→confirm→test→auto-revert edits to its own source, with hard-protected files. Retain concept.
- **Phone dashboard** with pairing, encryption, bounded buffers (recent hardening), Tailscale-aware URL.

## 3. Existing agent system — the core problem

Three disconnected mechanisms exist today; none is the "central orchestrator" the JARVIS vision requires:

1. **`actions/agents.py`** — a *static catalogue* of 6 entries (PLANNER, BUILDER, FACE SCAN, WATCH, DEV, SYSTEM) for the orb launcher. No config, no permissions, no state, no model assignment. `plan` doesn't even run here (returns a string; the voice loop must call `run_plan`).
2. **`actions/harness.py`** — an ephemeral goal loop: max 8 steps, Gemini `models.call`, one tool per step, no persistence, no checkpointing, no verification of outcomes (model text = "done"), in-memory `contents` list only. Dies with the process; no pause/resume/retry policy beyond step cap.
3. **`plugins/agent_team.py`** — the closest thing to a team: JARVIS plans a mission (JSON), up to 6 agents run in parallel (ThreadPool, max 4), dependencies enforced by ordering, outputs to `~/Documents/JARVIS/Missions/<mission>/`, reviewer agent + one fix round (≤2 agents), radial `paint_team` HUD overlay. **Limits:** state in a module-global dict `M` (lost on restart); no task lifecycle states; no per-agent permissions/timeouts beyond a 300 s watchdog that marks "failed" but does not cancel the thread; verification is an LLM opinion, not evidence checks; agents are *roles in a plan*, not configurable entities (no create/edit/disable, no model/tools/memory scope); HUD auto-hides 9 s after completion.

**Failure modes by construction:** circular/handoff loops prevented only by plan ordering in agent_team; harness has no duplicate-assignment or file-conflict protection; unlimited spawning prevented only by MAX_AGENTS=6; retries unbounded in web_search paths, bounded nowhere systematically; unverified completion is the norm ("model said done").

## 4. Existing model configuration

- **Cloud (primary):** `core/models.py` routes tasks (`text/code/image/vision/fast/search/live`) to ordered Gemini candidate chains, walking models × API keys (primary + `gemini_api_key_fallbacks`) on quota/transient errors. Config-overridable via `"models"` in `api_keys.json`. Live voice pinned to `gemini-2.5-flash-native-audio-preview-12-2025` in `main.py`.
- **Local (secondary, currently misconfigured):** `core/llm_client.py` supports Ollama (default `llama3.2` @11434) or any OpenAI-compatible server (`llm_provider: openai|lmstudio|...`). **Live config has no `llm_provider`/`llm_url`/`llm_model` keys at all**, so defaults apply: Ollama + `llama3.2` — a model that is **not pulled** (only `qwen3.8:latest` 27B exists in Ollama). The local LLM path used by planner/code helpers is therefore effectively dead unless manually configured. `local_first=false` in live config also disables local-router-first routing for typed text.
- **Local router (working):** `brain/local_brain.py` — Qwen3-4B-Instruct-2507 4-bit MLX + LoRA adapters (v6/v7), KV-cached system prefix, confidence-gated, safe-tool allowlist. `mlx-lm 0.31.3` installed. Adapters for 8B variants also present on disk.
- **LM Studio 0.4.29+2 installed and running**, local models on disk:
  - `Qwen3.5-9B-MLX-4bit` (~5.6 GB, multimodal) — **not** the requested Qwen3-8B GGUF.
  - `Qwen2.5-Coder-14B-Instruct-MLX-4bit` (~7.8 GB).
  - `ddalcu/` models (~3.5 GB) + bundled `nomic-embed-text-v1.5` GGUF (embeddings).
  - **LM Studio local server is NOT running** (`:1234` no listener) — OpenAI-compatible endpoint must be started in LM Studio.
- **Ollama** installed and serving; only model `qwen3.8:27b-q4_K_M` (17.7 GB file, 27.3B params) — **larger than unified RAM**; will thrash/swap if loaded. Recommend not using (see §12).
- **No Local Only Mode exists.** Nothing prevents cloud inference; `core/models.py` is Gemini-only; main voice loop is Gemini-Live-only. This is the largest gap vs. the brief.
- Two parallel LLM stacks (`core/models.py` cloud vs `core/llm_client.py` local) with no unified abstraction, no shared queue, no health/availability/cancellation contract.

## 5. Existing memory implementation

`memory/long_term.json` + `memory_manager.py`: categories identity/preferences/projects/relationships/wishes/notes + `sessions[]`. **Storage/prompt split is well engineered:** 200K-char runaway guard on disk; prompt carries identity in full + ≤900 chars recency-budgeted core (≤6/category) + ≤420-char interleaved key index so `recall_memory` (lexical scoring, <1 ms) can find the rest. UI memory panel with per-fact delete. Session summaries consumed once. Journal (`memory/journal.py`) per-day files.

**Missing vs. brief:** no vector/hybrid retrieval, no knowledge graph, no temporal relationships, no provenance/confidence, no contradiction detection, no episodic/semantic/procedural layering, no retention/cleanup policy beyond the char guard. Values truncated at 380 chars. Single JSON file, whole-file read/write per update, thread lock only.

## 6. Existing extension architecture

- **Plugins:** single-file `.py` in `plugins/`, `PLUGIN{name,description,parameters}` + `run()`; optional hooks `PAGES/HOLO/start/stop/on_event/on_shutdown`. Loader validates name/params, rejects core-name collisions, isolates import/run crashes, re-reads enabled-state per call. **No permission model, no sandbox** — plugins execute arbitrary code in-process on import (acceptable for first-party, must gate third-party).
- **Skills:** **none.** No `skills/` directory, no SKILL.md loader. `hub_skills.py` exists (UI surface) but there is no Agent-Skills-standard loader.
- **MCP:** **none.** No registry/config/server management (grep hits are gesture "mcp" landmarks).
- **Integrations:** hand-written `actions/` modules (Apple native via pyobjc/AppleScript, Todoist, Home Assistant, Spotify config present, Gmail/Calendar toggled in config via modules deleted in a recent commit — verify before relying).

## 7. Performance bottlenecks

1. **Gemini quota as ceiling:** free tier ~500 req/day (repo's own `local_brain` docstring); every agent step, screen read and search mode can spend it. `models.call` walks candidates × keys — worst case many sequential failed calls before success.
2. **Three inference runtimes co-resident:** LM Studio (Electron, ~1.7 GB RSS idle measured), Ollama daemon, MLX router in-process — memory pressure already visible (`vm_stat`: heavy compressor use, ~1.6M pages stored). No shared budget.
3. **Monoliths:** `ui.py` 6,828 lines and `main.py` 3,532 lines imported/started whole; `MissionHUD` repaints on a 40 ms timer.
4. **Config churn mitigated** in `core/models.py` (mtime cache) but `llm_client._load_config` and `main.py` key loaders still parse per call.
5. **Whole-file JSON memory** rewrite per update; fine at current size, will not scale.
6. **Browser/screen loops** pay a vision-model call per step (~2–5 s measured in-repo) — structural, needs caching/structured DOM preference.
7. **Test suite baseline is healthy:** 379 passed in 32 s (2026-12-06).

## 8. Reliability problems

- No persistent task store → harness/agent_team work lost on restart; scheduler is the only durable background system (and it is solid: atomic save, late-fire handling).
- Agent timeout = mark failed, thread keeps running (agent_team); harness timeout returns text but tool may still complete in background.
- `local_first=false` + missing `llm_*` config = local fallback silently absent; failures surface as generic errors.
- Key rotation is manual/round-robin; no per-model quota memory.
- Logging is `print` + UI log lines; no structured logs, no levels, no rotation (`.gitignore` has `*.log` but code doesn't write files).
- Emoji-in-log UnicodeEncodeError class of bugs already hit once (fixed at startup in `main.py`); other prints remain unguarded.

## 9. Security concerns

**Strengths:** secrets in gitignored `config/api_keys.json` (never commit — verified `.gitignore`); confirmation token issued by UI/Touch ID not model; Improvising Mode draft-approval gate for composed messages (`actions/improvise.py`); guardian locks tools when owner unverified; dev_agent validates generated project paths (no escapes); agent_team `write_files` sandboxes model-written paths; self_dev hard-protected files; voice print & faces gitignored.

**Gaps:**
- No formal risk taxonomy (SAFE/MONITORED/APPROVAL/BLOCKED) applied across tools; today: confirm gate (3 actions), harness BLOCKED set (5 tools), screen_agent self-caution. File delete/move, shell, purchases, sends rely on per-module judgement.
- Plugins run unsandboxed on import — a malicious drop-in is full code exec. Needs permission manifest + approval before enable.
- Prompt-injection: web/document content flows into Gemini tool loop; `core/prompt.txt` instructs not to guess but there is no untrusted-content marking or instruction hierarchy enforcement.
- Live `config/api_keys.json` contains plaintext client secrets/tokens (Spotify secret, HF/Kaggle tokens observed during audit — values redacted here). File is gitignored; ensure OS file permissions + never log keys (code currently logs key *index* only — good).
- Dashboard crypto/pairing exists; keep as-is, audit separately before exposing beyond LAN/Tailscale.

## 10. UI/UX problems

- Agent presence = orb launcher list (6 static entries) + floating radial `MissionHUD` during missions only. No command center: no agent cards, inspector, pipeline, activity feed, create/edit/disable, model/tool assignment.
- `ui.py` monolith mixes orb, hub, panels, plugin manager; theming/hue is global-uniform (per brief: needs restrained per-agent accents on charcoal/glass).
- `paint_team` is the seed of the orchestration viz (boss centre, agents on ring, dependency dashes, packet flow) but shows only mission agents, only during a mission, with no click-through detail.
- No Local Only status surface, no inference/memory/queue indicators.
- Loading/empty/error/offline states exist per-panel ad hoc, not as a system.

## 11. Dependencies worth retaining

PyQt6 (UI incumbent), `google-genai` (cloud path + Live voice), `mlx`/`mlx-lm` (proven local router; best fit for Apple Silicon), `playwright` (browser), `mediapipe<1.0` (pinned for macOS Metal bug — keep pin), `sherpa-onnx` (voice gate), `opencv`, `sounddevice`, `fastapi`/`uvicorn` (dashboard), `cryptography`, `python-pptx`, `ddgs`, `psutil`, `mss`, `pyautogui`, `pyobjc` (darwin). LM Studio as GGUF host per brief.

## 12. Dependencies worth replacing / avoiding

- **Ollama `qwen3.8:27b`** (17.7 GB weights > 16 GB RAM): do not load on this machine; remove model or leave unloaded. Ollama itself optional once LM Studio is the GGUF host.
- **`google-generativeai`** (legacy SDK alongside `google-genai`): candidate for removal after import audit.
- **Duplicate vision/screen stacks:** keep `screen_agent` grid-coord approach; do not add Agent-S/Browser-Use wholesale — borrow structured-snapshot ideas instead (see research register).
- Avoid installing Cognee+Graphiti+Mem0+Basic Memory together; recommend evaluating **one** graph layer later (Phase 8) against current JSON+lexical baseline.

## 13. Recommended architecture (target)

```
User ──► Central Orchestrator (persistent task engine, SQLite)
            │  plan · assign · verify · retry · checkpoint
            ├─► Specialist Agents (config-defined, shared model service)
            │     Researcher · Developer · Computer Operator · Personal Mgr
            │     Knowledge Mgr · Creative · Security · Planner
            ├─► Inference Service (single queue, resource-aware)
            │     ├─ LM Studio (OpenAI-compat :1234) — Qwen3-8B Q4_K_M primary
            │     ├─ MLX-LM in-process — router adapters (existing brain/)
            │     └─ Optional cloud (Gemini via core/models.py) — disabled in Local Only
            ├─► Tools layer (risk-classified: SAFE/MONITORED/APPROVAL/BLOCKED)
            └─► Event bus ──► Command Center UI (real events only)
Memory: layered (identity/episodic/semantic/project/procedural) over current JSON core + SQLite FTS5, vectors later
Extensions: Skills (progressive SKILL.md) ≠ MCP (tool servers) ≠ Python plugins ≠ automations (scheduler)
Security: per-agent/per-tool permissions, confirm gate retained, security agent classifies risk
```

Key principle: **one loaded model, many agents.** Inference queue serialises requests against the shared LM Studio model (parallel=1 initially); MLX router stays in-process for <100 ms classification.

### Hardware budget (16 GB unified) — Qwen3-8B Q4_K_M @ 8K ctx
Weights ~4.9 GB + KV cache 8K ~0.4–0.8 GB + runtime/compute ~0.5 GB ≈ **~6 GB**. macOS ~3.5 GB, Mark-LII Python ~1–1.5 GB, browser session 1–2 GB → fits with ~3 GB headroom. 16K ctx only after 8K stable (KV ~doubles). 14B MLX coder (7.8 GB) only one-at-a-time, never alongside 8B.

## 14. Implementation roadmap

See `docs/roadmap/CURRENT_ROADMAP.md`. Phase order per brief: **0 audit (this doc) → 1 agent-failure diagnosis/repair → 2 persistent task engine → 3 orchestrator + specialists → 4 command center → 5 Qwen3-8B local install → 6 model abstraction + routing + Local Only → 7 browser/desktop → 8 memory → 9 skills/MCP/extensions → 10 integrations → 11 voice/automation → 12 profile/optimize/regress.** Note: Phase 5/6 deliver the brief's "ordinary functionality on local inference" acceptance test; sequencing can swap 5 earlier if preferred (see decision needed).

---

### Audit facts snapshot (2026-12-06)
- Tests: **379 passed**, 4 warnings, 32.2 s (`./venv/bin/python -m pytest tests/ -q`)
- LM Studio 0.4.29+2 running (app), server :1234 **off**; Ollama serving :11434 with 27B model only
- `llm_provider/llm_url/llm_model` unset in live config; `local_first=false`
- No `skills/`, no MCP config, no Local Only Mode, no persistent task store
- Untouched working tree except this audit's new `docs/` + `research/` + `skills/` dirs
