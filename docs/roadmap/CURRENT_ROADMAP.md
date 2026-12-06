# Mark LII — Current Roadmap

Updated 2026-12-06. Baseline from `docs/engineering/INITIAL_AUDIT.md` (379 tests) → now **482+ passed**.

| Phase | Objective | State |
|---|---|---|
| 0 | Audit + baseline | ✅ `INITIAL_AUDIT.md` |
| 1 | Repair agent failures (timeout leak, non-cancellation) | ✅ cooperative cancel/deadline |
| 2 | Persistent task execution engine | ✅ `core/task_engine.py` (9 tests, restart recovery) |
| 3 | Orchestrator + 8 specialists + policy + control plugin | ✅ 3a registry · 3b orchestrator · 3c tool policy · 3d plugin |
| 4 | Agentic Command Center | ✅ `hub_command.py` (7 paint tests) + themes/wiring |
| 5 | Qwen3-8B local primary, 8K ctx | ✅ measured 12.4 tok/s, 8K verified; Qwen3-14B heavy specialist 5.4 tok/s |
| 6 | Model abstraction + routing + Local Only Mode | ✅ `core/inference.py`, heavy swap, enforced live |
| 7 | Browser/desktop structured interaction | 🔄 7a snapshot module done; dispatch integration pending |
| 8 | Layered memory | 🔄 8a hybrid FTS5+n-gram index integrated into recall |
| 9 | Skills / MCP / extension management | 🔄 9a loader ✅ 9b voice plugin ✅; 9c MCP registry in progress; extension manager pending |
| 10 | Selected integrations | ⏳ research in `docs/research/INTEGRATION_RESEARCH.md` |
| 11 | Voice provider abstraction + automations | ⏳ research in `docs/research/VOICE_RESEARCH.md` |
| 12 | Profile, optimise, full regression | ⏳ baselines recorded (import 560.8 ms, ui 155 ms); 16K ctx + final report pending |

Rule: nothing is ✅ without committed tests or a recorded live measurement in `IMPLEMENTATION_LOG.md`.
