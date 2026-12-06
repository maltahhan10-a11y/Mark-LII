# Integration research — Phase 10

**Status:** READY · **Written:** 2026-12-06 · **Consumers:** Phase 10 implementer, Phase 9 (permission engine), Security review, UI (permission prompts)

**Goal:** connect Mark LII to the services the user actually uses, with least privilege and a clear consent surface — not a 1,000-app marketplace.

---

## 1. Principles

1. **Capability, not app.** Model permissions as `read_calendar`, `send_email`, `write_file`, not "Google access".
2. **Read-only by default.** Writes require an explicit grant per capability, per integration.
3. **Local first.** If a native/local API exists, use it before a cloud broker. Cloud brokers and Local Only Mode are mutually exclusive.
4. **One integration at a time.** Ship three that work end-to-end before adding a fourth.
5. **Every action logged.** Integration, capability, target, result, timestamp, task id. The user can revoke and see what happened.
6. **Secrets never enter prompts.** Tokens live in the OS keychain; the model sees capability names and redacted results.
7. **Revocable.** A kill switch per integration that stops calls immediately and optionally revokes the token.

---

## 2. Source findings

### 2.1 Composio — hosted auth + tool router

- `ComposioHQ/composio` — **MIT** (verified 2026-12-06), 31k+ stars, 1000+ toolkits.
- Current model: create a **session** for a user; the session provides tools, authentication, and toolkit versioning; call provider APIs through the session/proxy so OAuth tokens are never exported.
- Exposes a hosted MCP endpoint per session; native SDKs for OpenAI/Anthropic/etc.
- Why it is tempting: removes OAuth plumbing for dozens of providers.
- Why it is not the default here: it is a **hosted broker**. Using it means account identifiers and tool calls leave the machine, which contradicts Local Only Mode and adds a third-party data processor. It also centralises risk: one API key compromises every connected account.
- Verdict: optional "cloud integrations" path behind explicit consent, never the core auth layer. Borrow the session + proxy-token design.

### 2.2 n8n — self-hosted automation

- `n8n-io/n8n` — **NOASSERTION** on GitHub = **Sustainable Use License (fair-code)**, not an OSI licence. Read the terms before embedding or redistributing.
- Self-hostable Node service, 400+ integrations, visual workflows, webhooks, cron.
- Why it is tempting: the user can build automations without waiting for code.
- Why it is not core: heavy runtime (Node + DB), its own UI, its own credential store, and a second permission model to secure. Running it alongside a PyQt app on 16 GB is a lot of surface for the benefit.
- Verdict: optional external automation bridge via webhook, not a bundled dependency. If used, treat every workflow as an untrusted tool server with its own allowlist.

### 2.3 A2A — agent-to-agent protocol

- `a2aproject/A2A` — **Apache-2.0**; spec v1.0; Linux Foundation / Agentic AI Foundation governance (joined Aug 2026).
- Agent Cards advertise capabilities; tasks run over JSON-RPC/HTTP with streaming and lifecycle states.
- Why it matters: if Mark LII ever delegates to an external agent (another machine, a cloud specialist), A2A is the standard contract.
- Why not now: single-user, single-process desktop assistant with an internal orchestrator. A2A adds network identity, auth, and task-state mapping for no current benefit.
- Verdict: design the internal `AgentSpec` so it could be exported as an Agent Card later; do not implement A2A in Phase 10.

### 2.4 OAuth and token handling

- Use OAuth 2.1 with PKCE for installed apps; loopback redirect (`http://127.0.0.1:<port>/callback`) or custom scheme; `state` to prevent CSRF.
- Request the **minimum scopes**; request incremental scopes when a capability is first used, not all at install.
- Store refresh/access tokens in macOS Keychain (`keyring`), encrypted at rest; never in `config/api_keys.json`, logs, or prompts.
- Refresh proactively; handle revocation; provide "disconnect" that revokes and deletes.
- For providers without OAuth (Todoist, Home Assistant), use a long-lived token in Keychain with the same capability model.

---

## 3. Permission schema

```json
{
  "id": "google_calendar",
  "enabled": true,
  "auth": {"kind": "oauth2", "scopes": ["calendar.readonly", "calendar.events"]},
  "capabilities": {
    "read_events":  {"risk": "READ", "mode": "allow"},
    "create_event": {"risk": "EXTERNAL_SIDE_EFFECT", "mode": "confirm"},
    "delete_event": {"risk": "DESTRUCTIVE", "mode": "confirm"}
  },
  "constraints": {
    "calendar_ids": ["primary"],
    "max_events_per_call": 50,
    "rate_limit_per_min": 20
  },
  "audit": true
}
```

- `mode`: `allow | confirm | deny`. `confirm` routes to the Phase 4 approval surface (`WAITING_FOR_APPROVAL`).
- The agent's `permissions.risk_ceiling` intersects with the integration's capability risk. The lower wins.
- Constraints are enforced in code, not in the prompt.

---

## 4. Candidate matrix

Value = usefulness for a personal research/ops assistant. Risk = data sensitivity × blast radius of a write.

| Integration | Value | Auth | Risk | Verdict |
|---|---|---|---|---|
| Apple Notes / Reminders / Calendar / Maps / Messages | High | local (AppleScript/EventKit) | Low–med | **Keep/expand.** Already in `actions/apple_*`. No network, best privacy. |
| Home Assistant | High | local long-lived token | Low–med | **Adopt.** Local API, clear device capabilities, good first non-Apple integration. |
| Todoist | Medium | API token | Low | **Adopt.** Simple REST, read/write tasks, easy to test. |
| Google Calendar | High | OAuth 2.1 | Medium | **Adopt read-first, then create with confirm.** Most requested scheduling surface. |
| Gmail | High | OAuth 2.1 | High | **Read + draft only.** Sending requires explicit per-message confirmation. Never bulk-delete. |
| Google Drive | Medium | OAuth 2.1 | High | **Later.** Broad data access; needs a folder-scoped grant and download quarantine. |
| GitHub | Medium–high | PAT / GitHub App | Medium | **Adopt for dev workflows** (issues, PRs, CI status), scoped to selected repos. |
| Notion | Medium | OAuth | Medium | Later; page-scoped grants are awkward. |
| Slack | Medium | OAuth bot | High | Later/read-only. Workspace data exposure and message-sending risk. |
| Spotify | Low–med | OAuth | Low | Optional. |
| Banking / payments / crypto | High | varies | Very high | **Do not build.** No read-only guarantee, irreversible transfers, regulatory burden. |
| Health records | High | varies | Very high | **Do not build.** |

### 4.1 First release set

1. **Home Assistant** (local, low risk) — proves the capability + confirm model.
2. **Todoist** (token, simple REST) — proves token storage and CRUD.
3. **Google Calendar** (OAuth, read + create-with-confirm) — proves OAuth, incremental scopes, and write approval.

Everything else waits for these three to pass the tests below.

---

## 5. Architecture

```
integrations/
  base.py            # Integration, Capability, AuthError, RateLimited
  registry.py        # id -> integration, enable/disable, health
  permissions.py     # capability checks + confirm routing
  secrets.py         # keychain wrapper, redaction
  providers/
    home_assistant.py
    todoist.py
    google_calendar.py
```

- Each provider exposes `capabilities()`, `health()`, `call(capability, args)` and returns normalised results (never raw SDK objects).
- All calls go through `permissions.check(integration, capability, args)` → `allow | confirm | deny`.
- Rate limit + timeout + retry (bounded, exponential, no retry on auth errors).
- Results are summarised/truncated before entering the prompt; raw payloads stay on disk with a reference id.
- Emit `tool:<name>` TaskEngine events and an audit row.

---

## 6. Phase 10 acceptance tests

| Test | Pass condition |
|---|---|
| Capability deny | calling an ungranted capability fails with a clear error, no network call |
| Confirm flow | write capability raises approval; approve executes; deny cancels |
| Token storage | token never appears in logs, prompts, DB, or crash output |
| Scope minimisation | OAuth request contains only the granted scopes |
| Revocation | disconnect revokes + deletes; subsequent calls fail cleanly |
| Rate limit | 429 → backoff → user-visible "try later", no retry storm |
| Offline/local-only | cloud integrations are hidden/disabled in Local Only Mode |
| Injection | a malicious API response cannot trigger a write; it is data only |
| Audit | every call has integration, capability, target, result, task id, timestamp |
| Kill switch | disabling an integration stops calls immediately |

---

## 7. What not to do

- Do not build a generic "connect anything" OAuth broker. Each provider is a reviewed adapter.
- Do not request `gmail.modify` or full Drive scope for convenience.
- Do not let the model construct raw API calls; it chooses a capability and validated arguments.
- Do not store tokens in `config/api_keys.json` or `.env`.
- Do not make Composio/n8n a hard dependency of the desktop app.
- Do not implement A2A until there is an actual external agent to talk to.

---

## 8. Sources

- Composio docs — https://docs.composio.dev/ ; https://github.com/ComposioHQ/composio (MIT)
- n8n — https://github.com/n8n-io/n8n (Sustainable Use License / fair-code; NOASSERTION on GitHub)
- A2A specification — https://a2a-protocol.org/latest/specification/ ; https://github.com/a2aproject/A2A (Apache-2.0)
- OAuth 2.1 draft — https://datatracker.ietf.org/doc/draft-ietf-oauth-v2-1/
- OAuth 2.0 security best practices (RFC 9700) — https://datatracker.ietf.org/doc/html/rfc9700
- Apple EventKit / AppleScript docs — https://developer.apple.com/documentation/eventkit
- Home Assistant REST API — https://developers.home-assistant.io/docs/api/rest/
- Todoist REST API — https://developer.todoist.com/rest/v2/
- Google Calendar API scopes — https://developers.google.com/calendar/api/auth
