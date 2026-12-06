# Agent architecture (Phase 3, implemented)

## Stack
```
voice/text ─► plugins/orchestrator_control.py   (thin control surface, background thread)
                    │
                    ▼
            core/orchestrator.py                (plan → DAG → assign → run → verify)
              ├── core/agent_registry.py        (who exists, model/tools/permissions/stats)
              ├── core/task_engine.py           (persistent lifecycle, retries, recovery)
              ├── core/tool_policy.py           (SAFE/MONITORED/APPROVAL/BLOCKED per call)
              └── core/inference.py             (one shared model queue; 8B / 14B heavy)
                                                    │
                                              config/tasks.db  ◄── events ──► Phase 4 command center
```
One loaded model serves every agent (`InferenceService` serialises requests). Agents are configuration entities, not separate model processes.

## Specialists (config/agents.json, seeded by the registry)
Researcher · Developer · Computer Operator · Planner · Knowledge Manager · Security · Personal Manager · Creative — each with id (what `Task.assigned_agents` stores), accent colour, model assignment, tools, permissions (`max_risk`, `can_write/execute/network`, `requires_approval_for`), concurrency, health and stats. Users can create/duplicate/edit/disable custom agents; the eight system agents can be disabled but not deleted.

## Orchestration rules enforced in code
- Plan validated as a DAG **before** anything is persisted (cycles, unknown deps, self-deps rejected).
- Request dedupe by hash, surviving restarts (stored in root task plan metadata).
- Spawn cap `max_tasks_per_request` (default 6); depth cap 2 (children + synthesis parent).
- Per-agent concurrency slots reserved before execution.
- Bounded retries with backoff owned by the task engine; retries promoted only when due.
- **Completion requires a passed verification record** — the engine refuses `COMPLETED` otherwise; the default verifier is deterministic (executor ok, non-empty output, acceptance-criteria keywords), and an LLM verifier can be injected later without weakening the gate.
- Duplicate-assignment guard: only QUEUED tasks are picked; a task in flight is never re-run.
- Registry stats/state updated on every start/finish; the Phase 4 UI reads the same events.

## Entry point
`orchestrator` plugin (voice tool): `start` (request), `status`, `stop`, `agents`, `tasks`. Missions run on a daemon thread so the voice loop stays responsive.

## Known limitations / next
- Default executor is a single model call per task (no tool loop yet): tool-using agents need the Phase 5 tool registry wired into the executor.
- Planner is heuristic (offline); an LLM planner can be injected once its output is schema-validated.
- OpenCode model catalogue could not be inspected in this session (no models tool exposed), so subagents ran on the environment's default model with no per-agent model override; documented rather than guessed.
