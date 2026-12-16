# Implementation log

## 2026-12-06 — Phase 0: audit + baseline (complete)
- Inspected all entry points/subsystems; live checks of LM Studio 0.4.29+2, Ollama, config, processes.
- Tests baseline: **379 passed** in 32.2 s.
- Wrote `INITIAL_AUDIT.md`, `PERFORMANCE_BASELINE.md`, `FAILURE_ANALYSIS.md`, `CURRENT_ROADMAP.md`, research register + doc skeletons under `docs/architecture`, `docs/research`, `docs/operations`, `docs/ui`.
- Key findings: no Local Only Mode; local LLM config dead (`llm_*` unset, defaults to unpulled llama3.2); `local_first=false`; three disconnected agent mechanisms, none persistent; no skills/MCP; Ollama 27B model exceeds RAM.
- User decision: Phases 5+6 first, then 1–4.

## 2026-12-06 — Phase 6 (code): model abstraction + routing + Local Only Mode (complete, tests green)
- New `core/inference.py`: providers `lmstudio`/`ollama`/`mlx`/`gemini` behind one interface (complete/stream/healthy/models, cancellation events, typed errors); `route_for(task)`; `InferenceService` single-flight queue (parallel=1) with status for Phase 4; `set_local_only()` persists config preserving all keys.
- `core/models.call`: plain-text tasks divert to LM Studio when `prefer_local`/`local_first`; Local Only Mode hard-blocks cloud (clear error, no fallback, verified by tests). Tool-history/image contents stay on Gemini path (part types are Gemini-specific — documented).
- New `tests/test_inference.py`: 13 tests (routing, provider parsing/streaming/cancel with mocked HTTP, diversion, local-only never-fallback, queue serialisation).
- Full suite: **392 passed** (379 baseline + 13 new), no regressions.
- Docs: `MODEL_ROUTING.md`, `MODEL_COMPARISON.md`, `LOCAL_MODELS.md`.

## 2026-12-06 — Phase 5: Qwen3-8B local install (complete)
- Licence: `lmstudio-community/Qwen3-8B-GGUF` (bartowski), base `Qwen/Qwen3-8B`, **Apache-2.0**. Downloaded `Qwen3-8B-Q4_K_M.gguf` (4,794 MB, SHA-256 `a7676d257b10f3ce23aedba45e64ba61a5aa295f0009d87c5627f6c026a8f35f`) into `~/.lmstudio/models/lmstudio-community/Qwen3-8B-GGUF/` via direct HF curl (`lms get` staff-pick search rejected the path). LM Studio 0.4.29+2 recognises it as `qwen3-8b` (5.03 GB in `lms ls`).
- Server started (`lms server start`, :1234); pinned load `lms load qwen3-8b -c 8192 --parallel 1 --gpu max` → **19.7 s load, 4.68 GiB**.
- Config keys set in `config/api_keys.json` (all 41 existing keys preserved): `llm_provider=openai`, `llm_url`, `llm_model=qwen3-8b`, `local_first=true`, `local_only=false`, `inference{...}`. This revives the previously dead `llm_client` local path.
- **Measured benchmark** (`research/model-evaluations/qwen3-8b-bench-2026-12-06.json`): TTFT warm 0.40–0.69 s; throughput **12.4 tok/s**; structured-output probe parsed; tool-call probe correct; LM Studio RSS 6.2–6.5 GB loaded.
- **Bug found & fixed:** Qwen3 thinking mode returns empty `content` (budget burned in `reasoning_content`); LM Studio ignores `chat_template_kwargs`. `LMStudioProvider` now appends `/no_think` for qwen3 models (live-verified). Health-gated diversion + `MARKLII_NO_LOCAL=1` test kill-switch added; `tests/conftest.py` sets it so the suite stays hermetic under the live local-first config.
- Verified end-to-end: `core.inference.SERVICE.status()` healthy; `core.models.call("text", …)` diverted locally and answered. Full suite **392 passed**.
- Not done (by design): Ollama `qwen3.8:27b` (17.7 GB > RAM) left on disk untouched — recommend user removes it to reclaim space; 16K context deferred until 8K proven under agent load (Phase 12 re-measure idle).

## 2026-12-06 — Phase 1 (repair) + Phase 2 (task engine) (complete)
- Phase 1: `plugins/agent_team.py` workers now check mission-cancel + per-agent deadline at every `_step` boundary — a timed-out agent aborts cooperatively instead of writing files after being reported failed. (Dead local-LLM config from the audit was fixed in Phase 5/6.)
- Phase 2: new `core/task_engine.py` — SQLite (WAL, stdlib only) at `config/tasks.db` (gitignored). Validated lifecycle CREATED→PLANNING→QUEUED→ASSIGNED→RUNNING→VERIFYING→COMPLETED + BLOCKED/WAITING_FOR_APPROVAL/RETRYING/FAILED/CANCELLED; COMPLETED requires passed verification record; bounded retries (exponential backoff ≤300 s, manual-retry reset); pause/resume; `ready_tasks()` dependency gating; `recover()` on engine open (RUNNING/VERIFYING→QUEUED); append-only events table (`tool:<name>`, status, verification) for the command-center feed. In-memory mode supported for tests.
- Tests: +8 in `tests/test_task_engine.py` (lifecycle, verification gate, invalid transitions, retry bounds, persistence across reopen + recovery, dependencies, pause/resume/clear). Full suite **400 passed**.
- Next: Phase 3 central orchestrator + configurable specialists on this engine; Phase 4 command center on its event log.

## 2026-12-06 — Ollama 27B removed; 14B heavy specialist installing; Phase 4 handoff
- Removed Ollama `qwen3.8:latest` (27.3B Q4_K_M, 17.7 GB > 16 GB RAM) at user request; ~10 GB reclaimed (160→170 GiB free). Ollama remains installed/empty.
- Installing best-fit heavy specialist: Qwen3-14B Q4_K_M GGUF (`lmstudio-community/Qwen3-14B-GGUF`, bartowski; base `Qwen/Qwen3-14B` Apache-2.0 verified) — largest dense class that fits 16 GB as a single loaded model alongside OS+app when the 8B is unloaded. Qwen3-8B remains the daily primary (measured 12.4 tok/s, ~6.2 GB footprint). One-model-at-a-time rule stands.
- Parallel research launched: DeepSeek-options evaluation subagent + Phase 4 command-center design subagent (PersonalJarvis study). Findings to be recorded in MODEL_COMPARISON / AGENTIC_COMMAND_CENTER on return.
- Wrote `docs/ui/PHASE4_HANDOFF.md` — complete backend contract (TaskEngine API + event kinds, InferenceService.status, paint_team reuse, agent-registry interim JSON, design direction, perf rules, test baseline 400) for the parallel Phase 4 session.

## 2026-12-06 — DeepSeek research session verdict (recorded)
- Full DeepSeek evaluation returned (HF-API-verified sizes/licences; memory estimates method-labelled in MODEL_COMPARISON).
- Verdict: **Qwen3-14B Q4_K_M confirmed as heavy specialist** — only candidate fitting sole-loaded (~9.4 GiB est. @8K q8 KV) with native tool-calling + think/no-think + Apache-2.0. Exact file matches download in progress (9,001,753,376 B).
- DeepSeek R1 distills: MIT, stronger pure reasoning (sourced AIME/MATH tables), but always-on CoT + "avoid system prompts" official guidance + weak tool fit disqualify as agent heavy. R1-7B noted as only co-residency candidate. V3/R1-full (641 GiB) and R1-32B (18.49 GiB) quantitatively rejected. Gemma-3-12B/Phi-4 = backups.
- 14B benchmark pending download completion: unload 8B → load 14B @8K → bench_lmstudio.py → fill measured row.

## 2026-12-06 — Phase 4 design spec received; recent_events added
- Design-research subagent delivered full command-center spec (inspected ui.py/hub_*/paint_team; PersonalJarvis studied — Apache-2.0, patterns-only policy, Jarvis Verse/terminals explicitly avoided). Recorded as `docs/ui/AGENTIC_COMMAND_CENTER.md`: layout, local design tokens + per-agent accents, hard perf rules (no 40ms repaint loops; show/hide-tied throttled polls; virtualised feed ≤500 rows), Phase 3 `core/agent_registry.py` contract (envelope JSON, risk enum SAFE/MONITORED/APPROVAL/BLOCKED), file placement (hub_command*.py + ~5 additive ui.py touch points), no-mock acceptance table.
- Backend gap it found is now closed: `TaskEngine.recent_events(limit, after_seq)` global feed with seq cursor (+test). Handoff doc updated.
- Qwen3-14B download in progress (~2.2/9.0 GB at record time); benchmark on completion.

## 2026-12-06 — Research handoff ready (Phases 3, 7–11 + security)
- `docs/research/RESEARCH_LEDGER.md` indexes all cited notes, ownership, and open questions; read it before starting a phase. Design references remain owned by the Phase 4 session.
- Ready notes: `ORCHESTRATION_RESEARCH.md` (TaskEngine mapping, verifier, eval suite), `BROWSER_DESKTOP_RESEARCH.md` (ARIA/AX first, risk tiers, confirmation, OSWorld-style evals), `MEMORY_RESEARCH.md` (five layers, bi-temporal SQLite schema, consolidation write path, eval gate), `SKILLS_CATALOGUE.md` (SKILL.md spec, MCP registry/threats, candidate skills), `INTEGRATION_RESEARCH.md` (capability permissions, OAuth, first release set), `VOICE_RESEARCH.md` (Gemini Live limits, provider seam, barge-in, bounded automations), `SECURITY_RESEARCH.md` (OWASP LLM/Agentic 2026 invariants).
- Licences re-verified via GitHub API; register corrected (playwright-mcp Apache-2.0, PersonalJarvis Apache-2.0, `anthropics/skills` no detected licence, Basic Memory AGPL-3.0).
- No production code touched; research only. Test baseline unchanged.

## 2026-12-06 — Research revision pass: links, MCP revision, Phase 12 note
- Re-checked all 61 cited URLs (all 2xx). Fixed two broken sources: OWASP MCP cheat sheet moved to `cheatsheetseries.owasp.org`; MCP links updated from 2025-06-18 to the current **2026-07-28** revision.
- MCP section corrected for the current spec: stateless (no `initialize`, no protocol sessions), `server/discover`, `resultType`/MRTR, sampling and roots deprecated, state-handle hijacking replaces session hijacking, `$ref`/SSRF and icon-handling controls. Threat model table updated accordingly.
- Voice note: added session-resumption handle validity (2 h), `GoAway.timeLeft`, and mid-session `system_instruction`/`tools` updates on `gemini-4-live`.
- Browser note: OSWorld-Verified and OSWorld 2.0 figures corrected against primary sources (108 workflows, ~318 tool calls, median ~1.6 h, best 20.6%).
- Memory note: LongMemEval-V2 described accurately (environment experience, 451 questions, 72.5% best vs 48.5% RAG); survey taxonomy corrected.
- New `docs/research/EVALUATION_RESEARCH.md` (Phase 12): TTFT/ITL/p95 definitions, measurement protocol, judge biases + pass^k, perf budgets, profiling tools, ordered plan from the recorded bottlenecks.
- Filled the 14B measured row in `MODEL_COMPARISON.md` from the completed bench (`qwen3-14b-bench-2026-12-06.json`): 5.4 tok/s, TTFT 1.56–1.86 s, tool call + structured output pass. Memory stays labelled as an estimate; the JSON's RSS fields are the bench client, not the model.
- Research only; no production code or tests changed.

## 2026-12-06 — Qwen3-14B benchmarked; heavy routing (commit 553a5c1)
- 14B downloaded (8,584 MB), loaded sole-resident @8K: **12.9 s load, 5.4 tok/s, TTFT 1.6–1.9 s**, structured + tool probes pass. 8B then reloaded as primary (verified via models.call). Bench RSS field is the client process — see MODEL_COMPARISON footnote.
- `core/inference.py`: `lmstudio-heavy` provider + `route_for` heavy tasks + `ensure_heavy_loaded()` auto-swap (unload 8B → load 14B). Suite 402 passed.
- Coordination note: parallel Phase 4 session is building `hub_command.py` in this same tree (uncommitted at record time: hub_command.py, ui.py, hub_nav.py, overlay.py, agent_team.py). Commits here use explicit paths only; their work left unstaged.

## 2026-12-06 — Phase 5 verification: 8K context stable on Qwen3-8B
- Needle-retrieval at 3,882 tokens: correct (18.5 s). At **7,722 tokens** (the 8K edge): correct, 31.5 s round trip, HTTP 200. An over-limit (~15K) prompt is correctly rejected with HTTP 400 by the server — no silent truncation observed from the client side.
- Real footprint with 8B loaded: llama-server RSS **4.7 GB** (weights fully resident) + LM Studio app helpers. 16K context benchmark deferred until the 8B config is proven under agent load (KV grows ~linearly; M5/16 GB budget).

## 2026-12-06 — Phase 3 complete (3a–3d)
- 3a `b48f502` agent registry + `config/agents.json` (8 specialists). 8 tests.
- 3b `ddc6808` central orchestrator (bounded DAG, dedupe, verified completion, concurrency slots, retry promotion). 15 tests.
- 3c `3cf51b5` unified tool risk policy (SAFE/MONITORED/APPROVAL/BLOCKED, raise-only escalations, deny-wins, redaction). 16 tests.
- 3d `9d43865` orchestrator control plugin (voice-reachable, background mission thread, real status/stop). 6 tests.
- Full suite after each: 460 passed at 3d.
- Limitation documented: OpenCode's model catalogue was not inspectable from this session (no models tool), so specialist subagents ran without per-agent model overrides rather than guessing model ids. Subagents used: DeepSeek model research, Phase 4 design research, tool-policy engineer, orchestrator engineer, memory engineer.

## 2026-12-06 (later) — Phase 4, 7a, 9a/9b landed
- Phase 4 `78e4fcc` Command Center finished after the VISUALS session hit its free-usage limit: hub_command.py rewritten (450 lines) to fix all reproduced defects (hub_cards.C is a function; missing QFont/QPointF imports; always-on 100ms timer; private _conn; nonexistent stats.status). Now: Local Only/inference status bar, registry roster with task-derived status, mission header, 4-group pipeline, seq-cursor activity feed, pure-snapshot paint, 500 ms poll gated on visibility, graceful unavailable states. 7 black-box paint tests (isolated child process because Qt aborts on paint exceptions). ui.py/hub_nav.py/overlay.py/agent_team.py wiring + theme work by the parallel visuals session committed together. Full suite 482 passed.
- Phase 7a `3fd7c9a` actions/page_snapshot.py: structured a11y/DOM snapshots with stable refs + compact model text; 6 tests.
- Phase 9a `9692f0c` core/skills.py: progressive SKILL.md loader; 8 tests. Phase 9b `b7ef6ab`: skill_library voice plugin (list/match/load/check); 6 tests.
- Coordination: cross-session ownership map relayed via `opencode run --session`; the visuals session's quota block handed hub_command.py back to this session.

## 2026-12-06 (final integration) — MCP registry, browser refs, skills plugin
- `15d2a03` Phase 9c MCP registry: stdlib stdio JSON-RPC client (initialize/tools/list/tools/call), process reaping, timeouts, env redaction, registry health rows; no `mcp` SDK needed (not installed). 13 tests; runtime config `config/mcp_servers.json` gitignored.
- `beadfad` Phase 7b: live browser session actions snapshot/click_ref/type_ref (act by role+name, re-capture to verify); 4 fake-page tests; declaration updated.
- `b7ef6ab` Phase 9b skill_library plugin (list/match/load/check) over the progressive loader; 6 tests.
- Rendered Command Center screenshot committed at docs/ui/screenshots/command_center.png (offscreen grab of the real widget with seeded engine data).

## 2026-12-09 — Pet mode + model-call reliability
- `ea31aaf` Pet mode: orb as a quiet desktop pet (mic muted, nothing spoken; bob/breathe/blink/cursor gaze in orb.html) and a typed chat panel on click (`hub_pet.py`, `hub_pet_render.py`). ASK = streamed Gemini with search grounding + file/folder/screen attachments, local-model fallback for text; DO = tool loop through the live session's `_execute_tool` via `core/pet_bridge.py`, every real step shown, tool_policy APPROVAL → Allow/Deny in the panel. Toggles: orb menu, palette, Ctrl+Alt+P / Ctrl+Alt+Space, config `pet_mode`. 10 tests.
- Verified: real MainWindow offscreen (pet on mutes + quiet, click opens panel, bridge runs a tool through a real asyncio loop, pet off restores mute); live model: ASK on an attached file answered correctly; DO called the real `file_controller` (several calls per step), adapted to its "Access denied" result and reported it honestly.
- `0c5227d` `core/models.call`: route cool-down (daily quota 1 h, RPM 60 s, 503/504 90 s), 400 retry drops only `thinking_config` (was: dropped tools + system instruction), 300 s request deadline, `gemini-flash-lite-latest` at the end of every chain. Measured with every 3.6-flash key at its daily limit: before, both calls failed (3.3 s, 2.7 s); after, answered in 4.3 s then 0.55 s. 6 tests.
- Full suite 521 passed. The one failure (`test_mission_control_paints_offscreen`) comes from uncommitted work in `plugins/agent_team.py:433` (QPen given a str); it passes on the committed tree.
- `import main`: ~850 ms today (google.genai 388 ms of it, sounddevice 140 ms) vs 560.8 ms recorded 2026-12-06; not changed in this pass.

## 2026-12-09 — Making pipelines, skills, extension vetting
- `db6005f` `core/pipelines/`: stage engine that records only checked artefacts and derives done/degraded/failed; keyword router (no model call) so simple asks stay one tool call; `research_report`, `data_to_chart`, `brief_to_image`, `brief_to_video`; `plugins/pipelines.py` voice tool `pipeline`. Design and measurements: `docs/operations/PIPELINES.md`.
- `02e7be2` Six skills (research-report, data-to-chart, brief-to-image, brief-to-video, pipeline-routing, extension-vetting), each the top match for its trigger phrases; research from the user's own PDF/Word/PowerPoint/Excel files.
- `03b8eb0` agent_team products `brief`, `sheet`, `images`, `video` run through the pipelines (committed as a patch on HEAD; the working tree still carries other uncommitted agent_team edits).
- Installed after vetting: trafilatura 2.4.0, pypdf 7.3.1. Rejected: blender-mcp (2026 CVEs, telemetry), @playwright/mcp (CVE-2025-9611, open SSRF report), mcp-server-fetch (stale, no SSRF guard), Anthropic document skills (licence). Deferred: markitdown (forces Pillow 13). Log: `docs/research/EXTENSION_VETTING.md`.
- Found: this Mac's IPv6 route is broken; Python waited minutes per Gemini call. `core/pipelines/net.py` puts IPv4 first only when an IPv6 probe fails. Live research run 65 s, video 29 s (title cards: image quota used up).
- Tests: `tests/test_pipelines.py` 62 passed. Full suite: the only failure is still `test_mission_control_paints_offscreen` from the uncommitted `agent_team.py` edits.

## 2026-12-16: the "faster, smarter, Skydive-style" upgrade

Everything from the research PDF, with what was chosen where it gave options. Measured on battery in Low Power Mode, with Mac voices.

| Part | Chosen | Why |
|---|---|---|
| Hearing | Parakeet Ultra (FluidAudio, Neural Engine), Whisper when unsure | Same model family and speed as v3, fewer errors; Whisper covers Arabic and Turkish |
| Voice detector | Silero at 32 ms steps, on the CPU | FluidAudio's works in 256 ms steps, which would be added to every answer |
| End of turn | Smart Turn v3.2 plus a check on the words | The model alone called cut-off sentences finished |
| Owner's voice | The print already enrolled (CAM++) | No new recording, and it now costs no waiting |
| Skill picker | Apple's on-device model | 64/67 right at 0.66 s and no memory of its own; Gemma 4 E2B 65/67 at 0.90 s and 2.4 GB (kept as `skill_picker: gemma`) |
| Constrained calls | Apple's guided generation | Toolio is built for MLX models, which are not the default here |
| Offline multi-step | Split into plain commands on the device | An 8B model needs 5.6 GB on a Mac that is already swapping |
| Memory of facts | The existing journal, now read by the on-device model, each fact checked against the user's words | Mem0 does the same job with 12 more packages, a second database and its own usage reporting |
| Mac apps | core/ax.py | It already reads and presses by name inside this process; Peekaboo does the same from outside and needs its own permissions |
| Flight links | fast-flights' format, encoded here | The package's generated code clashes with google-generativeai's protobuf |
| Face recognition | YuNet and SFace, unloaded after two idle minutes | 39 MB against buffalo_m's 313, and the enrolled faces stay valid |
| Wake word | Parakeet on the first two seconds | The ready "hey jarvis" model caught 25 of 56 test calls here in December |
| Globe | JARVIS's own, with cameras added | Already three.js and unloaded when closed |
| Login services | Written, not switched on | The parts start in 1 to 2 seconds; resident they would hold over 1 GB all day. `python -m core.services install` turns them on |

Not done: noise removal (the PDF says only if it lowers misses), always-on screen recorders, Theatre.js, Blender parts, Windows-MCP.

## 2026-12-17 — Helix Core replaces the exploded reactor
- `orb3d/exploded` is now plain three.js (React, fiber, drei, postprocessing and GSAP are gone; the page went from 1.4 MB to 0.65 MB). `parts.js` shapes, `metal.js` one shared metal material and the studio reflections, `light.js` glowing parts, `iris.js` shutter, `states.js` the spec's state table and springs, `helix.js` assembly and motion, `film.js` bloom, rays, streak, grade, `view.js` camera, `callouts.js` labels, `main.js` page, pacing and the names Python calls.
- At rest JARVIS is LISTENING all day, so a quiet "listening" shows the spec's idle and the first voice wakes it.
- "Show me the core" / "close the core" (`core_open`, `core_close` -> `reactor_show`), a button in the hub, and the orb's menu. The glow is the spec's cyan unless the user picked an accent; the start-up rings use the same colour.
- Start-up rings sat 20 points below the orb: macOS lifts a frameless fixed-size tool window by a title bar the first time it is shown. `FloatingOrb.setVisible` puts it back.
- Measured with `tools/reactor_bench.py` on the M5 Air, on battery in Low Power Mode, same web view as the app (old -> new): speaking 30 -> 60 fps (the old page never got past 30); page code 1.7 -> 0.9 ms a frame; renderer memory 214 MB and growing -> 124 MB and flat; orb graphics time 1.8 -> 1.5 ms, hub 4.5 -> 4.7 ms at low clocks (at full clocks 0.23 ms and 2.4 ms). CPU at rest is unchanged (42% of one core in the harness, of which about 10% is the harness); speaking costs more than before (70% against 42%) because it draws twice as many pictures.
- Left out: the equaliser's real frequency bands (Python sends one loudness), the optional spin-up sound.

## 2026-12-17 — Orders from the phone (`core/remote`)
- Built from the phone control document. One SQLite queue (`config/remote/orders.db`), one worker, the desk's own router with a second door in front of every tool (`rules.judge`: go, ask, never). Telegram by long polling over httpx (no bot library to install), Siri on the Tailscale address only, `pmset disablesleep` with a battery and heat guard, a keeper that opens Jarvis.app and restarts it when `/health` goes quiet.
- Off until switched on in the hub. Not tried against the real Telegram, a real Keychain item, the sudoers rule, launchd or Tailscale: those steps are the user's. Tried for real: hearing a voice note (0.8 s), speaking a report (2.9 s), and routing typed orders, with stand-in tools.
- A log line with `bot<token>` in it got past the first version of `settings.scrub` (no word boundary between "bot" and the digits); a test holds that now.
- Noticed, not changed: the on-device model answers "what's the capital of Australia" with "Can't find that information", at the desk too.
