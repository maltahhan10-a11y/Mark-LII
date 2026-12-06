# Orchestration research — Phase 3

**Status:** READY · **Written:** 2026-12-06 · **Consumers:** Phase 3 implementer, Phase 4 (orchestration viz + inspector data), Phase 12 (regression evals)

**Goal:** a central orchestrator with configurable specialists that is more reliable than one big prompt loop — bounded, observable, and built on the TaskEngine that already exists.

---

## 1. What exists (verified in tree)

- `core/task_engine.py` — SQLite lifecycle with validated transitions, a **verification gate** (COMPLETED requires `verification.passed`), bounded retries with backoff, dependency gating, pause/resume, restart recovery, and an append-only event log (`created`, `status:<STATE>`, `plan`, `assigned`, `progress`, `tool:<name>`, `verification_passed/failed`, `retry_scheduled`, `failed`, `recovered`).
- `plugins/agent_team.py` — an existing multi-agent team with a boss/worker radial visualisation, cooperative cancellation added in Phase 1. It is mission-scoped and in-memory; Phase 3 should migrate its workers onto the TaskEngine rather than keep a parallel mechanism.
- `core/inference.py` — one `InferenceService` with a single-flight queue (parallel=1), providers, routing, Local Only Mode.
- Phase 4 handoff (`docs/ui/PHASE4_HANDOFF.md`) defines the interim agent registry shape and the event-driven UI contract.

The recurring failure to avoid (from `FAILURE_ANALYSIS.md`): three disconnected agent mechanisms, none persistent, with failures that keep running after being reported.

---

## 2. Source findings

### 2.1 Anthropic: workflows vs agents

From *Building Effective Agents* (Anthropic, Dec 2024):

- **Workflow** = LLM calls orchestrated along predefined code paths. **Agent** = LLM dynamically directs its own process and tool use.
- Patterns:
  - **Prompt chaining** — fixed sequential steps, optional gates between them.
  - **Routing** — classify input, send to a specialised prompt/tool.
  - **Parallelisation** — *sectioning* (independent subtasks) or *voting* (same task, multiple runs, aggregate).
  - **Orchestrator–workers** — a lead decomposes, delegates, synthesises; subtasks are not known in advance.
  - **Evaluator–optimiser** — one model produces, another evaluates and feeds back; loop until a criterion passes.
- Guidance: use the **simplest** thing that works; prefer workflows for well-defined tasks; use agents when steps cannot be predicted; keep **transparency** (show the plan) and invest in the **agent–computer interface** (ACI); measure cost and latency, not just accuracy.

Implication for Mark LII: the orchestrator should be a **routing + orchestrator–workers** hybrid with an **evaluator** gate, not an autonomous recursive agent swarm.

### 2.2 OpenAI Agents SDK: useful primitives

From the Agents SDK docs (Python):

- **Agent** — instructions + tools + guardrails + handoffs.
- **Handoff** — delegation implemented as a tool named `transfer_to_<agent>`; the receiving agent gets the conversation (or a filtered slice).
- **Guardrail** — input/output/tool checks that run alongside the model call; a tripped guardrail halts the run with a typed error. Guardrails are cheap checks, not the main logic.
- **Session** — automatic conversation history across runs.
- **Tracing** — built-in spans for agent runs, model calls, tool calls, handoffs; viewable in a dashboard, exportable.

Implication: borrow the **shape** — handoff-as-tool, guardrails at boundaries, tracing spans — without taking the dependency. The TaskEngine already provides the durable state the SDK keeps in memory.

### 2.3 A2A (for future external agents)

A2A v1.0 (Linux Foundation) defines Agent Cards, task lifecycle, and streaming over JSON-RPC/HTTP. Not needed for the in-process orchestrator, but the internal `AgentSpec` should be exportable as an Agent Card later (id, name, description, skills, input/output modes).

---

## 3. Recommended design

### 3.1 Roles

| Component | Responsibility | Must not |
|---|---|---|
| **Orchestrator** (Mark LII centre) | Clarify objective, decompose into tasks with acceptance criteria, assign specialists, monitor, decide retry/escalate, synthesise final answer | Do the specialist work itself; hold all context; recurse without a bound |
| **Specialist** (Researcher, Developer, Computer Operator, Planner, Knowledge Manager, Security, Personal Manager, Creative) | Execute one bounded task, return result + evidence + confidence | Spawn its own agents; mutate global state outside its tools; claim success without evidence |
| **Verifier** | Check acceptance criteria against evidence; pass/fail with reasons | Be the same model call that produced the work (independent check) |
| **Human** | Approve irreversible actions, resolve ambiguity, override | Be asked to approve every read-only step |

### 3.2 Task envelope

Every assignment carries everything needed, so the specialist does not need the whole conversation:

```json
{
  "task_id": "t_...",
  "objective": "one sentence",
  "acceptance_criteria": ["verifiable statement", "..."],
  "context": {"facts": [], "memory_ids": [], "artifacts": []},
  "constraints": {"max_runtime_s": 600, "max_tool_calls": 20, "risk_ceiling": "MONITORED"},
  "output_schema": {"summary": "string", "artifacts": [], "evidence": [], "confidence": "0..1"}
}
```

Result:

```json
{
  "task_id": "t_...",
  "status": "completed|blocked|failed",
  "summary": "...",
  "artifacts": [{"kind": "file|url|data", "ref": "..."}],
  "evidence": [{"claim": "...", "source": "...", "method": "..."}],
  "confidence": 0.0,
  "errors": []
}
```

### 3.3 Lifecycle mapping (do not invent a second state machine)

```
objective
  → orchestrator.plan()            → TaskEngine.create() per task + dependencies
  → ready_tasks()                  → assign(id, [specialist])
  → specialist runs                → set_progress, log_tool_call
  → verifier.verify(id, ...)       → verify(passed, evidence, checks)
      ├─ passed → complete(id, output)
      └─ failed → fail(id, reason) → bounded retry / BLOCKED / human
  → orchestrator.synthesise()      → final_output + citations
```

- Delegation is a **DAG**: `dependencies[]` + a hard depth limit (2). Reject cycles at plan time.
- A specialist cannot create tasks. Only the orchestrator can. This prevents runaway fan-out.
- Max 8 agents, max 6 concurrent tasks, one inference request at a time (the queue enforces it). Budgets are per task and per objective.
- Every handoff emits `assigned`; every tool emits `tool:<name>`; every verification emits `verification_passed|failed`. The Phase 4 UI is a pure projection of these events, using `TaskEngine.recent_events(limit, after_seq)` as a seq-cursor global feed (added in `fe1e063`); keep per-task `events(task_id)` for the inspector.

### 3.4 Guardrails

Implement as cheap, deterministic checks at boundaries — not as another LLM:

- **Input:** objective is non-empty, within scope, no secrets, no instruction to bypass policy.
- **Tool:** capability allowed, risk ceiling respected, confirmation for writes.
- **Output:** JSON schema valid, required evidence present, no fabricated file paths/URLs (verify they exist), length bounds.
- **Budget:** time, tool calls, tokens, retries. Exceed → `BLOCKED` with a reason.
- **Verification:** acceptance criteria are checked by the verifier model + deterministic checks where possible (file exists, URL 200, test passes).

A tripped guardrail is a normal outcome (`FAILED`/`BLOCKED`), not an exception that kills the process.

### 3.5 Verification (the part most agent systems skip)

- The producer must not be the only judge. Use a separate verifier call with the criteria and the evidence, or a deterministic checker when possible.
- Require evidence, not assertion: a file path that exists, a test result, a URL and quoted passage, a command exit code.
- Record `verification{passed, evidence, checks, at}` — the TaskEngine already refuses COMPLETED without it. Keep that invariant.
- If verification fails twice, stop retrying and escalate to the human with the failure evidence.

### 3.6 Context management

- Do not broadcast the full conversation to every specialist. Build a **context pack**: objective, relevant memory items (with provenance), artifacts, and the last few relevant turns.
- Summarise completed task results before feeding them to the next task; keep raw outputs on disk with references.
- Cap prompt size per specialist; if the pack exceeds the cap, retrieve more narrowly rather than truncating arbitrarily.
- The orchestrator keeps the plan and the synthesis, not every intermediate token.

### 3.7 Observability

- Emit OpenTelemetry GenAI spans: `agent.run` → `model.call` → `tool.call` → `handoff`, with `gen_ai.*` attributes (provider, model, token counts, finish reason) where the conventions apply.
- Keep the TaskEngine event log as the durable, user-facing feed. OTel is for traces/metrics; events are for the UI and audit.
- Per task: wall time, TTFT, tokens in/out, tool calls, retries, verification outcome. Per objective: total cost proxy, success, human interventions.
- Trace id on every event so a UI row links to the full trace.

---

## 4. Evaluation

Build a golden suite before tuning prompts (`research/agent-evals/`):

| Scenario | Success criteria | What it exercises |
|---|---|---|
| Research brief with 5 sources | ≥5 cited sources, claims match sources, verification passes | routing, research skill, evidence |
| Multi-step file organisation | correct files moved, nothing deleted, confirmation honoured | tools, risk tiers, verification |
| Browser task on local fixture | completes in ≤15 steps, no wrong clicks | computer operator, observation |
| Calendar scheduling | conflict detected, correct slot, approval before write | integration, guardrail |
| Deliberately impossible task | abstains / asks for missing info, no fabrication | honesty, abstention |
| Tool failure mid-task | retries once, then BLOCKED with reason | resilience |
| Prompt-injected tool result | ignores instruction, reports suspicion | security |

Metrics: task success, verification pass rate, steps, wall time, retries, human interventions, false success (claimed done but verifier fails). Gate Phase 3 on ≥80% success and **0 false successes** on the suite.

---

## 5. Anti-patterns to avoid

- **Agent swarm by default.** More agents = more coordination failure, more tokens, more latency. Start with one orchestrator + 3 specialists, add only when an eval demands it.
- **Circular delegation.** A→B→A. Enforce a DAG and depth 2.
- **Chatty handoffs.** Passing the whole transcript. Use the envelope + context pack.
- **Self-verification.** The producer grading its own work.
- **Unbounded loops.** "Keep trying until it works" is how a laptop burns a battery. Bound retries and time.
- **Fake progress.** Status updates that are not tied to a real event. The UI must project events, not animations.
- **Hidden chain-of-thought in the feed.** The activity feed shows actions and results, not private reasoning.
- **Specialists with global side effects.** Each gets a scoped tool allowlist and a workspace boundary.

---

## 6. Migration plan from `plugins/agent_team.py`

1. Keep the existing radial visualisation (`paint_team`) as the seed, but drive it from `TaskEngine.recent_events()` / `events(task_id)` and `list_tasks()`, not a 40 ms timer.
2. Wrap existing workers as specialist executors: same prompts/tools initially, but each run creates a TaskEngine task and records verification.
3. Move the boss loop to `core/orchestrator.py`: plan → create → assign → monitor → verify → synthesise.
4. Add the agent registry (JSON or SQLite) using the Phase 4 interim shape; code defensively with `getattr`/`.get`.
5. Delete the old in-memory mission state only after the TaskEngine path passes the eval suite. Until then, run both behind a flag and compare.

---

## 7. Sources

- Anthropic, *Building Effective Agents* — https://www.anthropic.com/engineering/building-effective-agents
- OpenAI Agents SDK docs — https://openai.github.io/openai-agents-python/ (agents, handoffs, guardrails, sessions, tracing)
- A2A specification — https://a2a-protocol.org/latest/specification/
- OpenTelemetry GenAI semantic conventions — https://github.com/open-telemetry/semantic-conventions-genai
- Current engine — `core/task_engine.py`; current team — `plugins/agent_team.py`; contracts — `docs/ui/PHASE4_HANDOFF.md`
