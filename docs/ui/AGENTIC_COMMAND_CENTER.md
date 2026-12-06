# Agentic Command Center — build spec (Phase 4)

Source: design-research session, 2026-12-06 (inspected `ui.py`, `hub_*.py`, `plugins/agent_team.py:paint_team/MissionHUD`, `core/task_engine.py`, `core/inference.py`; PersonalJarvis docs studied via web). Binding for whoever builds Phase 4 — see also `PHASE4_HANDOFF.md` for backend contracts.

## Layout (one new hub section "agents", native Qt — no WebEngine)
```
┌────────────────────────────────────────────────────────────────────────┐
│ STATUS BAR  🔒 LOCAL ONLY · lmstudio/qwen3-8b ●healthy · active 1 queue 2 · 812 ms · ctx 8192 │
├──────────────┬──────────────────────────────────────┬──────────────────┤
│ AGENT CARDS  │   ORCHESTRATION GRAPH (centre)       │  INSPECTOR       │
│  (8, scroll) │   orchestrator node · agent ring     │  Agent | Task    │
├──────────────┴──────────────────────────────────────┴──────────────────┤
│ PIPELINE  Queued │ Active │ Needs attention │ Done   (task cards)      │
├────────────────────────────────────────────────────────────────────────┤
│ ACTIVITY FEED (virtualised, selected-task events + transitions)        │
└────────────────────────────────────────────────────────────────────────┘
```
- **Graph:** fixed 8-position ring around central Orchestrator node — evolution of `paint_team`, but snapshot-driven and always present. Solid edge = agent has current task; packet drift only while RUNNING; dashed agent↔agent edge **only** for real task dependencies (`task.dependencies` linking tasks assigned to those agents). Click node/card → inspector.
- **Cards (left rail):** monogram ring, name + short code (RES/DEV/…), role, health dot, current task (elided+tooltip), status pill (icon+text, never colour-only), model, concurrency, mini stats. Disabled agents greyed+`DISABLED`, never hidden.
- **Inspector (right 320px):** Agent tab (model/provider, tool chips with risk tier, permissions, concurrency, health+checked_at, tasks, stats) and Task tab (objective, acceptance criteria, lifecycle stepper over 12 states, real `progress` only, agent chips, dependencies, verification panel iff non-empty, retry count/next attempt, error; actions wired to engine: pause/resume/cancel/retry_now — disabled per `ALLOWED` graph).
- **Pipeline:** Queued (CREATED/PLANNING/QUEUED), Active (ASSIGNED/RUNNING/VERIFYING), Needs attention (BLOCKED/WAITING_FOR_APPROVAL/RETRYING/FAILED), Done (COMPLETED/CANCELLED).
- **Feed:** virtualised; one row per real `events` row.
- **Status bar:** 1:1 projection of `InferenceService.status()`; on exception grey "inference unavailable · last updated HH:MM:SS" — never stale-as-live.

## Tokens (local to new module — do NOT touch global hue-linked `C` palette)
Ground `#0B0E13`; panels `rgba(255,255,255,0.04)` + `rgba(255,255,255,0.08)` 1px border, 12px radii. Primary muted cyan `#7DD3FC/#38BDF8`, violet `#8B7CF6`, silver `#C0C8D4`. Per-agent accents: Researcher `#5B8FF9`, Developer `#8B7CF6`, Computer Operator `#2BB3C6`, Planner `#C0C8D4`, Knowledge Manager `#2AB7A5`, Security `#D9A441`, Personal Manager `#6B8CAE`, Creative `#C46BA8`. Status semantics separate from agent colour (QUEUED slate, RUNNING cyan, VERIFYING violet, COMPLETED `#3BAF7A`, FAILED `#D65A5A`, WAITING amber, BLOCKED/RETRYING hatched). Type via `hub_fonts.F()` (Rajdhani labels, JetBrains Mono data, Orbitron wordmark only).

## Performance rules (hard)
1. **No repaint loops** — MissionHUD 40ms pattern banned. Graph animation timer 33–50fps only while visible AND ≥1 RUNNING task; stops on hide/idle/reduced-motion/eco.
2. **Event-driven first, throttled poll second:** tasks 750ms, inference 2000ms (one in-flight QThreadPool job), started in `showEvent`, stopped in `hideEvent`; diff-check + rebuild only changed cards. Idle CPU target <1%.
3. **Virtualised logs:** QListView+model, cap 500 rows. Never unbounded QTextEdit growth.
4. **Lazy:** construct on first show, deferred imports, pure snapshot painter (no backend access in paintEvent — headless-testable).

## PersonalJarvis (Apache-2.0; name trademarked — patterns only, copy no code)
Borrow: operations-board totals/expandable rows with bounded previews + failure reasons; terminal rows age into archive (→ Done column); honest receipts (RUNNING only after `status:RUNNING` event; COMPLETED only via verification — engine already enforces); call-sign short codes; four-tier risk gate Safe/Monitor/Ask/Block ≈ our SAFE/MONITORED/APPROVAL/BLOCKED (adopt as registry `risk` enum); short-lived per-task tool grants (names+tiers only, never credentials).
Avoid: Jarvis Verse 3D walk-around world (cartoon + GPU cost + encodes nothing a graph doesn't), N terminal panes (memory; contradicts one-model-many-agents), never-ending per-agent chat as primary surface, their documented hidden-approval-UX failure (surface WAITING_FOR_APPROVAL inline with Approve/Deny once Phase 3 API exists).

## Agent registry contract requested from Phase 3 (`core/agent_registry.py`, no Qt)
`list_agents() -> envelope`, `get_agent(id)`, `update_agent(id, patch)` (validated, bumps `version`), optional `on_change(version)` callback. Envelope: `{schema_version, version, generated_at, orchestrator{id,display_name,status,queue_depth,active_task_ids,updated_at}, agents:[{id (== Task.assigned_agents strings), short_code, display_name, role, accent_hex, enabled, model{provider_id∈lmstudio|ollama|mlx|gemini, model_id, route_task}, tools[{name, risk∈SAFE|MONITORED|APPROVAL|BLOCKED, granted}], permissions{max_risk, can_write, can_execute, can_network, requires_approval_for[]}, concurrency{max_parallel, running}, health{status, checked_at, detail}, current_task_ids, stats{queued,running,completed,failed,retries,last_active_at}, instructions_ref (name only, never raw prompt/secrets), updated_at}]}`. Fallback if absent: derive pseudo-cards from distinct `assigned_agents` in `list_tasks()` (slate, health unknown, banner "agent registry not connected").

## Backend additions needed (small, assigned to main session)
- ✅ `TaskEngine.recent_events(limit, after_seq)` — added with Phase 4 spec commit (global feed cursor over existing `seq`).
- Phase 3 approval API `approve()/deny()` — buttons stay disabled with tooltip until then.

## File placement (minimal conflict)
New: `hub_command.py` (view+poller <500 lines), `hub_command_graph.py` (pure snapshot painter), `hub_command_cards.py` (cards/inspector/feed), `tests/test_hub_command.py`. `ui.py` additive edits only (~5 touch points: stack index 10, SECTIONS entry, show_view tuple, hub_nav COMMAND group). Do not edit `agent_team.py`, `orb3d/`, `task_engine.py`, `inference.py` (read-only consumption).

## Acceptance (no-mock gate)
Graph edges only from real dependencies; pills/columns from `Task.status` verbatim; progress bar from `Task.progress`; verification panel iff recorded; feed rows == DB events (seq order); status bar == `status()` 1:1 with stale-greying on failure; buttons == engine methods, disabled per ALLOWED; timers stop on hide; feed ≤500 rows. Production files must contain no hard-coded agent names/objectives/sample tasks.

## As built (2026-12-06)
Implemented in `hub_command.py` (450 lines, hub stack index 10): status bar (Local Only badge, provider/model, active/queued, latency, LM Studio health, ctx), specialist roster from `core/agent_registry` with task-derived status in two columns, mission header (agent_team push), four-group pipeline from `TaskEngine` states, sequence-cursor activity feed via `recent_events`. Pure snapshot paint; 500 ms poll only while visible; graceful unavailable states. Rendered screenshot: `docs/ui/screenshots/command_center.png`. Tests: `tests/test_hub_command.py` (7, isolated child-process paint smoke because Qt aborts on paint exceptions).
