# Repository research register

**Licences verified via GitHub API (`license.spdx_id`) on 2026-12-06.** Re-check before vendoring; a "no detected licence" repo must be treated as all-rights-reserved for code copying.

| Repo | Purpose | Licence | Verdict | Borrow |
|---|---|---|---|---|
| tbckdev/PersonalJarvis | Agent workspace + Jarvis Verse viz reference | **Apache-2.0** | Study in Phase 4 | Layout/interaction patterns; no wholesale copy |
| microsoft/playwright-mcp | Structured browser MCP | **Apache-2.0** (register previously said MIT — corrected) | Adopt approach Phase 7 | A11y snapshot + ref-based actions |
| browser-use/browser-use | Browser agent | **MIT** | Reference only | Task framing, DOM+vision hybrid |
| simular-ai/Agent-S | Desktop computer-use agent | **Apache-2.0** | Reference only | Grounding + reflection loop |
| topoteretes/cognee | Memory platform (graph+vector) | **Apache-2.0** | Compare Phase 8, do not adopt | ECL pipeline stages, ontology |
| getzep/graphiti | Temporal knowledge graph | **Apache-2.0** | Borrow model, not deployment | Bi-temporal facts, invalidation, provenance, hybrid retrieval |
| mem0ai/mem0 | Memory layer | **Apache-2.0** | Borrow pipeline, not service | ADD/UPDATE/DELETE/NOOP consolidation |
| basicmachines-co/basic-memory | Markdown+SQLite memory | **AGPL-3.0** | Reference only (copyleft) | Files-as-truth, index-as-derivative |
| anthropics/skills | Public Agent Skills collection | **No detected licence** | Do not copy content | Read for patterns only; write original skills |
| modelcontextprotocol/servers | Reference MCP servers | **NOASSERTION** (per-server licences) | Reference Phase 9 | Server contracts; check each server's licence |
| ComposioHQ/composio | Hosted auth/tool router | **MIT** | Optional cloud path Phase 10 | Session + proxy-token design |
| n8n-io/n8n | Workflow automation | **NOASSERTION** = Sustainable Use License (fair-code) | Optional external bridge | Webhook/automation UX; not a bundled dependency |
| pipecat-ai/pipecat | Voice pipeline framework | **BSD-2-Clause** | Reference Phase 11 | Transport/VAD/STT/LLM/TTS stage separation |
| openai/openai-agents-python | Multi-agent SDK | **MIT** | Reference, not dependency | Handoff-as-tool, guardrails, tracing shape |
| a2aproject/A2A | Agent-to-agent protocol | **Apache-2.0** | Future only | Agent Card export shape |
| ml-explore/mlx-lm | Local model runtime | **MIT** (verify at install) | Foundations Phase 8+ | LoRA/embedding experiments |
| huggingface/peft | Fine-tuning | **Apache-2.0** | Foundations Phase 8+ | LoRA data pipeline (existing `brain/` uses MLX) |
| xlang-ai/OSWorld / OSWorld-V2 | Computer-use benchmarks | check at clone | Eval reference Phase 7 | Task design + execution checkers (do not need the VM harness initially) |

## Rules

- Shallow-clone only into `research/repositories/` when a concrete question requires reading source; record the commit hash.
- Never copy a whole app. Prefer reimplementation from documented behaviour.
- AGPL/no-licence repos: read, do not copy.
- Before adding a dependency: check licence compatibility, maintenance activity, install size, and whether the stdlib or an existing module already covers it.
- Update this table when a verdict changes; link the phase note that justifies it.

## Verification method

`GET https://api.github.com/repos/<owner>/<repo>` → `license.spdx_id`, `archived`, `pushed_at`. Checked 2026-12-06. `NOASSERTION` means GitHub could not map the licence file to an SPDX id — read the actual licence before use.
