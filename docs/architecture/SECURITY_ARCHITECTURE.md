# Security architecture (implemented pieces)

## Layers
1. **Secrets** — `config/api_keys.json` is gitignored; never logged (key rotation logs an *index* only). `tool_policy.redact_args()` masks `key|token|secret|password|api_key` and truncates long values before any argument logging.
2. **Confirmation gate** (`core/confirm.py`) — authoritative for irreversible actions (shutdown, restart, toggle_wifi): the token is issued by the UI (with optional Touch ID), never by the model. Policy labels these APPROVAL but does not replace the gate.
2b. **Approval drafts** (`actions/improvise.py`) — composed messages require explicit read-back approval before sending.
3. **Tool risk policy** (`core/tool_policy.py`) — every declared tool classified SAFE/MONITORED/APPROVAL/BLOCKED, with 23 raise-only arg-aware escalations (file delete/move/write/organize, power actions, self_dev apply, guardian unlock, sends, calls, smart-home/task writes...). Deny wins; unknown tools default to APPROVAL; `check()` never grants APPROVAL programmatically (a boolean cannot substitute for a human).
4. **Agent permissions** (`core/agent_registry.py`) — per-agent `max_risk`, per-tool grants, `can_write/can_execute/can_network`, `requires_approval_for`. Fail-closed: a missing permission is a deny.
5. **Guardian** (`core/guardian.py`) — face-scan lock; tools refuse while locked; phone ALLOW/DENY.
6. **Path sandboxing** — `agent_team.write_files` keeps model-written paths under the mission root; `dev_agent` validates generated paths/dependencies; `self_dev` protects guardian/keys/confirm/voice-lock files.

## Known gaps (tracked)
- Plugins execute in-process on import (no sandbox). Policy: only first-party plugins; third-party drops need review + a permission manifest (Phase 9).
- Prompt injection: untrusted web/document text enters the model loop; the policy layer is the enforcement point for consequential calls, but content-vs-instruction separation is not yet enforced in prompts (Phase 9).
- The orchestrator's default executor does not yet call tools, so policy is not on its path until the Phase 5 tool registry is wired in.
