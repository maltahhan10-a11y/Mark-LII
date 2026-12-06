# Research ledger — Mark LII

**Purpose.** Single place to see what research exists, which roadmap phase consumes it, and what is still open. Other sessions should read this before starting a phase, then read the linked note.

**State of tree when last revised:** `553a5c1` (Phase 6.1 heavy-model routing) with research at `d63d9ff`; includes `fe1e063` (Phase 4 spec + `TaskEngine.recent_events`) and `40f24f4` (DeepSeek/14B evaluation); 402 tests green. Research is file-based because sessions cannot message each other directly.

**Status legend:** `READY` = cited note written, implementers can act · `PARTIAL` = useful but gaps · `OPEN` = not started · `OWNED:<session>` = another session is producing it — do not duplicate.

---

## 1. Coverage

| Topic | Phase | Status | Deliverable | Notes |
|---|---|---|---|---|
| Orchestration, delegation, verification | 3 | READY | [`ORCHESTRATION_RESEARCH.md`](ORCHESTRATION_RESEARCH.md) | Maps Anthropic patterns + OpenAI Agents SDK primitives onto the existing TaskEngine. |
| Command center / UI references | 4 | `OWNED:phase4-session` | `docs/ui/AGENTIC_COMMAND_CENTER.md` | Spec delivered in `fe1e063`; `DESIGN_REFERENCES.md` remains a stub owned by that session. Consume `PHASE4_HANDOFF.md` + `AGENTIC_COMMAND_CENTER.md`; do not duplicate. |
| Browser + desktop control | 7 | READY | [`BROWSER_DESKTOP_RESEARCH.md`](BROWSER_DESKTOP_RESEARCH.md) | Aligns with existing `actions/browser_control.py` (Playwright) and `core/ax_tree.py` (macOS AX + set-of-marks). §2.5 adds env-experience memory (per-origin workflows with premise awareness). |
| Layered memory, provenance, correction | 8 | READY | [`MEMORY_RESEARCH.md`](MEMORY_RESEARCH.md) | Compares Mem0 / Zep-Graphiti / Cognee / Basic Memory against the current JSON store. Recommends evolve-in-place. §3.5 now has measured retrieval numbers (`research/memory-evals/`). |
| Skills (SKILL.md) + MCP + extensions | 9 | READY | [`SKILLS_CATALOGUE.md`](SKILLS_CATALOGUE.md) | Agent Skills format, MCP **2026-07-28** (stateless; no sessions), registry preview, security controls, candidate catalogue. |
| Integrations + permissions | 10 | READY | [`INTEGRATION_RESEARCH.md`](INTEGRATION_RESEARCH.md) | Candidate matrix, OAuth/token handling, per-integration permission schema, explicit "do not build" list. |
| Voice providers + automations | 11 | READY | [`VOICE_RESEARCH.md`](VOICE_RESEARCH.md) | Gemini Live limits, OpenAI Realtime, Pipecat/LiveKit patterns, latency budget, barge-in, reconnect. |
| Security across phases | cross-cutting | READY | [`SECURITY_RESEARCH.md`](SECURITY_RESEARCH.md) | OWASP LLM 2026 + Agentic 2026 lists, MCP threat model, memory poisoning, controls mapped to this repo. |
| Repository adoption register | cross-cutting | READY | [`REPOSITORY_RESEARCH.md`](REPOSITORY_RESEARCH.md) | Licences verified via GitHub API on 2026-12-06. |
| Model measurements | 5–6, 12 | READY | [`MODEL_COMPARISON.md`](MODEL_COMPARISON.md) | Measured only. 14B heavy specialist measured 2026-12-06: 5.4 tok/s, TTFT 1.56–1.86 s, tool call + structured output pass; memory still estimated. Re-measure idle before quoting. |
| Evals, profiling, regression gates | 12 | READY | [`EVALUATION_RESEARCH.md`](EVALUATION_RESEARCH.md) | TTFT/ITL/p95 definitions, measurement protocol, judge/pass^k caveats, perf budgets, ordered profiling plan from the recorded baseline. |

---

## 2. What implementers should take from each note

- **Phase 3:** orchestrator = planner/router, not a second brain. Specialists get a bounded task envelope and return evidence. Max depth 2, max 8 agents, no cycles, one shared inference queue. Reuse TaskEngine statuses/events; do not invent a parallel state machine.
- **Phase 4:** see `docs/ui/PHASE4_HANDOFF.md` first. This ledger does not redefine it.
- **Phase 6:** routing is code now (`553a5c1`): `route_for('heavy'|'reasoning'|'deep-reasoning'|'code-heavy')` → `lmstudio-heavy`, with `ensure_heavy_loaded()` unloading the 8B first. Budget for 12.9 s cold load and 5.4 tok/s — a heavy task is a deliberate, visible pause, not a chat turn.
- **Phase 7:** structured observation before pixels. `ariaSnapshot()`/AX tree first, screenshot + numbered elements as fallback. Risk-tier every action; confirm irreversible/external actions. Treat page/app text as untrusted. Accumulate per-origin workflow memory with expiry and premise-awareness checks (§2.5).
- **Phase 8:** keep JSON working; add SQLite + embeddings + provenance behind the same API. Bi-temporal validity, invalidation instead of deletion, ADD/UPDATE/DELETE/NOOP writes. Do not run Neo4j for a single-user desktop app yet. Include an environment-experience layer (per-site/app workflows, gotchas) alongside user facts — LongMemEval-V2 shows static RAG misses this. Retrieval order of work: FTS5 → key-aware 3-gram (shipped, measured) → optional embeddings → multilingual model only if Arabic queries matter.
- **Phase 9:** implement the SKILL.md format (progressive disclosure), not a marketplace. MCP client with per-server consent, pinned versions, schema-diff on update, tool allowlist.
- **Phase 10:** three integrations done properly beats thirty shallow ones. Read-only default, per-scope consent, tokens in Keychain, kill switch. Composio conflicts with Local Only Mode — do not make it the default auth path.
- **Phase 11:** provider abstraction around Gemini Live; session manager for reconnect/summarisation; barge-in must cancel TTS + LLM stream; persist transcripts to memory. Target <1.2 s perceived response, <200 ms barge-in.
- **Phase 12:** measure capability and performance separately. Warm up, N≥5, median + p95, record commit/machine/model/context. Deterministic checkers first; judge only for prose with bias controls. Report pass^k for critical tasks and zero tolerance for false success. Profile the real threads, not isolated functions.
- **Cross-cutting:** every external string is data, not instructions. Every irreversible action has an approval gate. Every tool call is logged. No secret ever enters a prompt.

---

## 3. Open questions for other sessions

| # | Question | Owner | Why it matters |
|---|---|---|---|
| 1 | Does Phase 3 land an agent registry file, or is the Phase 4 interim JSON shape final? | Phase 3 implementer | Phase 4 already codes defensively; a schema change breaks inspector/cards. |
| 2 | Local embedding model choice: Ollama `nomic-embed-text` vs LM Studio embedding vs pure FTS5 first. Benchmark on M5/16 GB. | Phase 8 | **Answerable: no.** Measured 2026-12-06 (`research/memory-evals/`): nomic v1.5 added ~3/20 queries over the shipped key-aware 3-gram hybrid (noise) at +16 ms/query, and scored 0 on Arabic. Keep deterministic default; embeddings optional. Multilingual model still unmeasured. |
| 3 | Which 3 integrations are actually wanted first? | User | Phase 10 note proposes Home Assistant, Todoist, Google Calendar read/write as the sane starters. |
| 4 | Is OpenAI Realtime an approved cloud provider, or is Gemini Live the only voice cloud path? | User / Phase 11 | Affects provider interface and Local Only behaviour. |
| 5 | Should skills be user-editable files in-repo or a managed directory under app data? | Phase 9 | Affects upgrade/merge behaviour and backup. |
| 6 | Is macOS-only acceptable for desktop control, or is Windows/Linux parity required? | User | `core/ax_tree.py` is macOS-only today; Playwright is cross-platform. |

---

## 4. Method + limitations

- `websearch` is unavailable in this environment (HTTP 402). Discovery used direct primary sources and DuckDuckGo HTML; every note cites the exact page used.
- Benchmark numbers are quoted **as reported by the source**, not reproduced locally. Local performance claims come only from `research/model-evaluations/` and `docs/engineering/PERFORMANCE_BASELINE.md`.
- Licences were read from the GitHub API (`license.spdx_id`) on 2026-12-06, not from memory. Re-check before vendoring code.
- Every cited URL was re-checked on 2026-12-06 (61 unique links, all returned 2xx). Two 404s found and corrected: the OWASP MCP cheat sheet moved to `cheatsheetseries.owasp.org`, and the MCP registry/spec links were updated to the current `2026-07-28` revision. Re-check before external citation; vendor docs move.
- Research notes are decision support, not specs. Where a note recommends an approach, it is labelled **Recommendation** and can be overridden by the phase owner.
