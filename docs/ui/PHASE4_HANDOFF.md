# Phase 4 handoff — Agentic Command Center (for the parallel session)

**Read this first.** Everything below is verified against the current tree (commits `2233c6c`, `a1cce6c`; 400 tests green). Build against these contracts exactly; do not invent replacement backends. If you work in the same checkout as another session, coordinate file ownership — prefer a git worktree and merge via the integration owner. Never edit `config/api_keys.json` (secrets) or commit it.

## 1. Real backends (already implemented — bind to these)

### Task engine — `core/task_engine.py`
- Store: SQLite `config/tasks.db` (WAL). `TaskEngine(path=None)` = in-memory (tests). `task_engine.get()` = singleton, auto-recovers on open.
- `Task` fields: `id, objective, acceptance_criteria, plan[], dependencies[] (task ids), assigned_agents[] (agent ids), status, progress 0..1, result, verification{passed,evidence,checks,at}, final_output, retry_count, max_retries, timeout_s, next_attempt_at, error, created_at, updated_at`.
- Statuses: `CREATED PLANNING QUEUED ASSIGNED RUNNING VERIFYING COMPLETED BLOCKED WAITING_FOR_APPROVAL RETRYING FAILED CANCELLED`.
- API: `create(objective, acceptance_criteria, dependencies, max_retries, timeout_s, plan)`, `get(id)`, `list_tasks(status=None)`, `transition(id, status)` (validated edges; COMPLETED impossible without `verification.passed`), `set_plan`, `assign(id, agent_ids)`, `set_progress(id, 0..1, detail)`, `log_tool_call(id, tool, detail)`, `fail(id, error)` (bounded retry + backoff, else FAILED), `verify(id, passed, evidence, checks)`, `complete(id, final_output)`, `cancel`, `pause` (→BLOCKED), `resume` (BLOCKED→QUEUED), `retry_now` (FAILED→QUEUED, manual), `ready_tasks()` (QUEUED + deps COMPLETED + backoff due), `events(task_id, limit)` (oldest→newest), `recent_events(limit, after_seq)` (global feed with seq cursor, rows include `seq`), `clear_completed()`, `recover()` (RUNNING/VERIFYING→QUEUED at restart — already run by `get()`).
- **Event kinds** (append-only feed source): `created`, `status:<STATE>`, `plan`, `assigned`, `progress`, `tool:<name>`, `retry_scheduled`, `failed`, `verification_passed`, `verification_failed`, `recovered`. Each event: `{task_id, kind, detail, at}`.

### Inference — `core/inference.py`
- `InferenceService.status()` → `{active_provider, active_model, active, queued, requests, errors, last_latency_ms, local_only, lmstudio:{url,model,healthy,models}, ollama_healthy, context_tokens}`. Singleton: `from core.inference import SERVICE`.
- `set_local_only(bool)` persists config; `local_only()` reads it. UI must surface this toggle + state (brief requirement).
- Providers behind one interface: `provider("lmstudio"|"ollama"|"mlx"|"gemini")`; routing `route_for(task)`; `SERVICE.complete(task, messages, ...)` serialises local calls (parallel=1). Qwen3 needs `/no_think` — already handled inside `LMStudioProvider`; do not bypass it with raw requests.
- Live local stack: LM Studio 0.4.29 server `:1234`, primary `qwen3-8b` (Q4_K_M, 8K ctx), heavy specialist `qwen3-14b` Q4_K_M installing (one loaded at a time). Measured 8B: TTFT 0.4–0.7 s warm, 12.4 tok/s, load 19.7 s/4.68 GiB.

### Existing UI assets to reuse, not rewrite
- `plugins/agent_team.py::paint_team` — radial orchestration viz (boss centre, agents on ring, dependency dashes, packet flow). Seed for the main viz; currently mission-scoped + 40 ms repaint timer in `MissionHUD` — **do not copy the timer** (throttle/event-drive instead).
- `ui.py` (6,828 lines, PyQt6) — orb/HUD/log/plugin manager. `hub_*.py` (13 files) + `orb3d/` (web orb/globe/hub). Theme tokens live in UI (`ui.C.PRI` etc.) and `plugins/_studio.py::THEMES`.

## 2. Phase 3 dependency (agents) — interim contract
Phase 3 (central orchestrator + specialists) is **not built yet**. Design Phase 4 against this proposed registry shape and code defensively (`getattr`/`.get` with fallbacks) so it works before Phase 3 lands:
```json
{"id":"researcher","name":"Researcher","role":"...","color":"#4da3ff",
 "avatar":null,"description":"...","model":"qwen3-8b","provider":"lmstudio",
 "tools":[...],"permissions":{"risk_ceiling":"MONITORED"},
 "memory_scope":"shared","max_runtime_s":600,"max_retries":2,"concurrency":1,
 "enabled":true,"health":"healthy|degraded|down|unknown",
 "current_task_id":null,"stats":{"tasks":0,"completed":0,"failed":0,"avg_ms":0}}
```
Specialists + accent colours (brief): Researcher blue, Developer violet, Computer Operator cyan, Planner silver, Knowledge Manager teal, Security amber, Personal Manager neutral blue, Creative subtle magenta. Orchestrator = Mark LII centre; agents are config entities sharing the one inference queue — **not** separate model processes.

## 3. Design direction (brief, binding)
Deep charcoal/black foundations, refined glassmorphism, subtle cyan/blue lighting, restrained purple/silver accents, premium typography, layered surfaces, fluid micro-interactions, clean hierarchy. Avoid: cartoon styling, excessive neon, cheap gradients, excessive rounded cards, overcrowding, perf-harming animation. Study `tbckdev/PersonalJarvis` (agent workspace + Jarvis Verse) for patterns only — check licences before borrowing any code.

## 4. Required surfaces (all from real data — zero mock/fake animation)
1. **Orchestration viz:** Mark LII centre, specialists as connected nodes; show assignment, delegation handoff, result return — from task_engine events/status only.
2. **Agent cards:** avatar, name, role, assigned model, status, current task, progress, health, performance.
3. **Agent inspector** (select card): description, model, system instructions, tools, permissions, memory, active/previous tasks, error history, stats, config.
4. **Task pipeline:** QUEUED / PLANNING / RUNNING / WAITING_FOR_APPROVAL / BLOCKED / FAILED / COMPLETED columns; inspect, cancel, retry, pause/resume wired to TaskEngine methods above.
5. **Activity feed:** real events (`tool:<name>`, status transitions, verification results, retries, recovery) — concise summaries, never chain-of-thought.
6. **Inference surface:** Local Only toggle/state, loaded model, healthy providers, active/queued requests, latency, memory note. Use `SERVICE.status()`.
7. **Controls:** create/edit/duplicate/disable agent, assign model/tools/permissions/concurrency, inspect logs, restart failed task, clear completed. Proper loading/empty/failure/disconnected/offline states.

## 5. Performance rules
Event-driven updates (signals/QTimer ≥250 ms coalesced, repaint only on change), virtualized/truncated logs, lazy inspector loading, no busy polling of SQLite (poll `list_tasks`/`status()` at most 1–2 Hz when visible, pause when hidden), keep files <500 lines where feasible (repo rule), UI thread never blocks on inference/SQLite writes.

## 6. Suggested placement (minimise merge conflict with the main session)
New module e.g. `core/command_center.py` (widgets) + thin hook in `ui.py`, or a plugin-style module — your call, but: do not restructure `ui.py` wholesale, do not touch `main.py` dispatch, add tests under `tests/` (offscreen Qt, see `tests/conftest.py`), run `./venv/bin/python -m pytest tests/ -q` (baseline 400 passed) before handing back. Screenshot the result for the final report.

## 7. Known constraints / gotchas
- Ollama `qwen3.8:27b` was **removed** (17.7 GB > RAM). Ollama daemon may still run empty — fine.
- `MARKLII_NO_LOCAL=1` is set by tests/conftest — never rely on live inference in tests; mock providers (see `tests/test_inference.py` FakeProvider pattern).
- Tests: `./venv/bin/python -m pytest tests/ -q`. Config file `config/api_keys.json` is gitignored/secrets — never commit, never log keys.
- Docs to update on completion: `docs/ui/AGENTIC_COMMAND_CENTER.md`, `DESIGN_SYSTEM.md`, `COMPONENT_GUIDELINES.md` + `IMPLEMENTATION_LOG.md` entry.
