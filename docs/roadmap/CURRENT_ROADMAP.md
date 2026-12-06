# Mark LII — Current Roadmap

Baseline: Phase 0 complete 2026-12-06 (`docs/engineering/INITIAL_AUDIT.md`, 379 tests green). No production code changed yet.

| Phase | Objective | Acceptance gate |
|---|---|---|
| 0 | Audit + baseline | ✅ This roadmap + audit docs |
| 1 | Diagnose & repair agent failures (harness timeout leak, agent_team non-cancellation, dead local-LLM config) | Targeted tests reproduce→fix |
| 2 | Persistent task execution engine (SQLite: lifecycle, checkpoint, resume, bounded retries, cancel) | Kill-app-restart recovery test |
| 3 | Central orchestrator + 8 configurable specialists (shared inference, permissions, no circular delegation) | Multi-agent delegation eval passes |
| 4 | Agentic Command Center (orchestration viz from real events, cards, inspector, pipeline, feed) | UI driven by event bus, no mock data |
| 5 | Install Qwen3-8B Q4_K_M GGUF in LM Studio (verify licence/hash, 8K ctx, server :1234) | `/v1/models` lists it; benchmark recorded |
| 6 | Model abstraction + intelligent routing + **Local Only Mode** (enforced, surfaced in UI) | Ordinary chat/tools with cloud killed |
| 7 | Browser/desktop: structured snapshots first (Playwright a11y/AX), risk-gated actions | Browser eval suite |
| 8 | Layered memory (identity/episodic/semantic/project/procedural, provenance, correction) | Retrieval/correction tests |
| 9 | Skills loader (progressive SKILL.md) + MCP registry + extension manager w/ permissions | Skill discovery + MCP exec tests |
| 10 | Selected integrations only (per `INTEGRATION_RESEARCH`) with per-integration permissions | No broad data access |
| 11 | Voice provider abstraction + automations (bounded, approval-gated) | Interruption/latency tests |
| 12 | Profile, optimise, full regression | Perf vs `PERFORMANCE_BASELINE.md` |

Rule: do not start next phase with critical regressions open. Each phase lands with tests + docs update + logical commit.
