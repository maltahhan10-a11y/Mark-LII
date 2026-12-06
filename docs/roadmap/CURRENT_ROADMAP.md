# Mark LII — Current Roadmap

Baseline: Phase 0 complete 2026-12-06 (`docs/engineering/INITIAL_AUDIT.md`, 379 tests green). No production code changed yet.

| Phase | Objective | State |
|---|---|---|
| 0 | Audit + baseline | ✅ audit docs, 379-test baseline |
| 1 | Diagnose & repair agent failures (timeout leak, non-cancellation) | ✅ cooperative cancel/deadline in agent_team |
| 2 | Persistent task execution engine (SQLite lifecycle, retries, recovery) | ✅ `core/task_engine.py`, 9 tests |
| 3 | Central orchestrator + 8 configurable specialists | ✅ registry, orchestrator, tool policy, control plugin (3a–3d) |
| 4 | Agentic Command Center | 🔄 in progress (parallel session; `hub_command*.py`) |
| 5 | Qwen3-8B Q4_K_M in LM Studio, 8K ctx | ✅ installed, measured (12.4 tok/s, TTFT 0.4–0.7 s), 8K verified; Qwen3-14B heavy specialist added (5.4 tok/s) |
| 6 | Model abstraction + routing + **Local Only Mode** | ✅ `core/inference.py`; Local Only enforced live; heavy swap routing |
| 7 | Browser/desktop: structured snapshots first, risk-gated actions | ⏳ research gathered (`BROWSER_DESKTOP_RESEARCH.md`) |
| 8 | Layered memory | 🔄 8a done: hybrid FTS5+n-gram index integrated into recall; embeddings/graph pending |
| 9 | Skills loader + MCP registry + extension manager | ⏳ research gathered (`SKILLS_CATALOGUE.md`) |
| 10 | Selected integrations only | ⏳ research gathered (`INTEGRATION_RESEARCH.md`) |
| 11 | Voice provider abstraction + bounded automations | ⏳ research gathered (`VOICE_RESEARCH.md`) |
| 12 | Profile, optimise, full regression | ⏳ baseline recorded; repeat after Phase 4 lands |

Verification standard: every ✅ above is backed by committed tests or a recorded live measurement (see `IMPLEMENTATION_LOG.md`); nothing is marked complete on launch alone.

Rule: do not start next phase with critical regressions open. Each phase lands with tests + docs update + logical commit.
