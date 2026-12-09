# Skills & MCP catalogue — Phase 9

**Status:** READY · **Written:** 2026-12-06 · **Consumers:** Phase 9 implementer, Phase 3 (specialist capabilities), Phase 10 (integrations as MCP/tools), Security review

**Goal:** a skill system that makes Mark LII better at repeatable work without turning every session into a context dump — plus an MCP client that is useful without being a supply-chain hole.

---

## 1. Four different things (do not conflate)

| Thing | What it is | Loaded when | This project |
|---|---|---|---|
| **Tool** | A callable function with a JSON schema | Always advertised (or per-agent) | Existing ~50 modules under `actions/` |
| **Skill** | Instructions/procedure in `SKILL.md` + optional scripts/assets | Metadata always; body only when relevant | New in Phase 9 |
| **MCP server** | A process exposing tools/resources/prompts over JSON-RPC | On connect; tool list per server | New in Phase 9 |
| **Plugin** | Code module adding tools/UI to this app | At startup, manifest-driven | Existing `plugins/` |

A skill is **procedural memory**. It should encode *how Mark does a task*, not duplicate a tool. If a step is deterministic, put it in a script and call it; if it needs judgement, put it in the instructions.

---

## 2. Agent Skills format (open standard)

Source: `agentskills.io/specification` (verified 2026-12-06).

```
skill-name/
├── SKILL.md          # required: YAML frontmatter + Markdown instructions
├── scripts/          # optional: executable helpers
├── references/       # optional: detailed docs loaded on demand
└── assets/           # optional: templates, images, data
```

### 2.1 Frontmatter

| Field | Required | Constraint |
|---|---|---|
| `name` | yes | 1–64 chars, lowercase `a-z0-9-`, no leading/trailing/consecutive hyphens, must match directory name |
| `description` | yes | 1–1024 chars; say **what** it does and **when** to use it, with trigger keywords |
| `license` | no | name or reference to bundled licence |
| `compatibility` | no | ≤500 chars; environment requirements |
| `metadata` | no | string→string map (author, version, …) |
| `allowed-tools` | no | space-separated pre-approved tools (experimental) |

Claude Code additions worth supporting (not required by the standard): `disable-model-invocation`, `user-invocable`, `argument-hint`, `disallowed-tools`, `paths`. See `code.claude.com/docs/en/skills`.

### 2.2 Progressive disclosure (the whole point)

1. **Metadata** (~100 tokens per skill): `name` + `description` loaded for every skill at startup.
2. **Instructions** (<5,000 tokens recommended): full `SKILL.md` body loaded only when the skill is activated.
3. **Resources** (as needed): `references/`, `scripts/`, `assets/` loaded only when the procedure asks for them.

Rules: keep `SKILL.md` under 500 lines; reference files one level deep; no deep chains. Validate with `skills-ref validate ./my-skill` or an equivalent local check.

### 2.3 Description is the retrieval key

The model decides whether to load a skill from the description alone. Write it like a search result, not a title:

```yaml
# good
description: Turns a rough idea into a cited research brief. Use when the user asks for research, a literature review, a comparison, or "find sources on X".

# bad
description: Research helper.
```

---

## 3. MCP: what to implement

Source: MCP specification **2026-07-28** (current revision as of 2026-12-06) and its security-best-practices page.

- JSON-RPC 2.0 over stdio or streamable HTTP.
- Server features: **resources** (read-only context), **prompts** (templates), **tools** (actions).
- Client features: **elicitation** (server asks the user for input). **Sampling and roots are deprecated** in 2026-07-28; do not design around them. **Logging is also deprecated.**
- **Stateless protocol.** There is no `initialize` handshake and no protocol-level session in the current revision. Every request carries `_meta` with `io.modelcontextprotocol/protocolVersion` (required) and `clientCapabilities` (required); the server processes each request independently and must not infer state from the connection.
- Result polymorphism: `result.resultType` is `"complete"` or `"input_required"` (multi-round-trip requests, i.e. elicitation); an absent `resultType` means `"complete"` for older servers.
- `server/discover` returns supported versions, capabilities, and identity; optional but the clean way to select a version. Version mismatch returns `UnsupportedProtocolVersionError` (`-32022`).
- Tool invocation requires **explicit user consent**; tool descriptions/annotations are **untrusted**; the host must show what will run and on what.
- OAuth 2.1 plus protected-resource metadata (RFC 9728) and resource indicators; RFC 9700 security practices; **no token passthrough**; prefer incremental/step-up scopes.
- JSON Schema 2020-12 is the default dialect; clients **must not** auto-dereference network `$ref`s (SSRF) and should bound schema depth/composition (validation DoS).
- Icons are untrusted: allow only HTTPS/`data:`, no credentials, no cross-origin redirects, verify magic bytes, and sanitise SVG.

Compatibility note: this repo declares no MCP dependency yet; some transitive libraries may implement `2025-06-18` or `2025-11-25` (handshake + session IDs). If an SDK you add only supports those, isolate it behind the client adapter and do not let its session assumptions leak into Mark LII. Implement the current stateless model for new code.

### 3.1 Registry

- Official registry preview launched 2025-09-08: `https://registry.modelcontextprotocol.io`, open API + OpenAPI spec, sub-registries for public/private curation.
- Preview explicitly has **no data-durability guarantees** and may break before GA. Treat it as discovery metadata, never as a trust signal. Popularity ≠ safety.

### 3.2 Threat model (must be in the Phase 9 design)

| Threat | Mechanism | Control |
|---|---|---|
| Tool poisoning | Hidden instructions in tool description/annotations | Show descriptions to the user; strip/flag instruction-like text; schema allowlist |
| Rug pull | Server changes a tool after approval | Pin version/hash; diff tool schemas on update; re-consent on change |
| Tool shadowing | Malicious server advertises a tool that overrides a trusted one | Namespaced tool IDs; trust precedence; reject duplicates |
| Confused deputy | Proxy server acts with its own broader rights | Per-client consent *before* third-party auth; per-server scopes; audience-bound tokens; no token passthrough |
| State handle hijack | Guessed/leaked cart/workflow id used as a capability | Non-deterministic handles bound server-side to the authenticated user; never treat handle possession as auth |
| SSRF | Server-supplied metadata/`$ref`/redirect URLs point at internal hosts | HTTPS only (loopback excepted); block RFC1918/link-local/loopback; no auto `$ref` fetch; validate every redirect hop |
| Malicious local server | One-click config runs an arbitrary command | Show the exact un-truncated command; sandbox; restricted FS/network; no ambient credentials |
| Malicious authorization URL | `javascript:`/shell payload in auth URL | Allow `http(s)` only; never open URLs via a shell; scheme allowlist |
| Prompt injection via results | Resource/tool output contains instructions | Treat as data; delimiter + explicit "do not follow"; capability separation |
| Icon/metadata XSS | SVG script or oversized image | HTTPS/`data:` only, magic-byte check, strip script, size caps |

MCP authorization must not be bypassed: the client obtains tokens for the *specific* server; never forward the client's token to another service. OWASP's MCP guidance also notes that the *client* is the trust anchor — third-party servers are untrusted by default.

---

## 4. Skill catalogue for Mark LII

Prioritised by value per unit of risk. `P0` = build with Phase 9; `P1` = next; `P2` = later/optional.

### 4.1 Personal operations (P0)

| Skill | Trigger | Steps (summary) | Tools |
|---|---|---|---|
| `daily-brief` | "morning brief", "what's today" | calendar + reminders + weather + priority tasks → 5-line brief | calendar, reminders, weather, task_engine |
| `inbox-triage` | "triage email", "what needs a reply" | fetch unread → classify (reply/action/read/archive) → draft replies → confirm send | mail, memory, confirm |
| `calendar-plan` | "schedule X", "find time" | parse constraints → check conflicts → propose 2 slots → create after confirm | calendar, contacts |
| `travel-plan` | "plan a trip to X" | dates/budget → options with sources → itinerary → reminders | browser, maps, web |
| `expense-log` | "log this expense", "receipt" | extract merchant/amount/date → categorise → append ledger → monthly summary | files, vision, sheets |

### 4.2 Research (P0 — the assistant's main job)

| Skill | Trigger | Output contract |
|---|---|---|
| `research-brief` | research, compare, "find sources" | question → 5–12 sources → claim table with citations → confidence + gaps |
| `source-evaluate` | "is this credible" | provenance, date, primary/secondary, conflicts, verdict |
| `literature-review` | "review the literature" | themes, methods, findings, disagreements, bibliography |
| `competitive-analysis` | "compare these products" | dimension matrix, pricing, strengths, sources |
| `fact-check` | "is it true that…" | claim decomposition → evidence for/against → verdict + citations |

Rules: every factual sentence carries a source or is marked inference; no citation from memory; record retrieval date; prefer primary sources; state when the web is unavailable.

### 4.3 Engineering (P0/P1)

| Skill | Trigger | Notes |
|---|---|---|
| `repo-orientation` | "where is X", "how does this work" | entry points, module map, test command, risks — read-only |
| `code-review` | "review this diff" | correctness, security, tests, style; file:line findings |
| `test-writer` | "add tests" | reproduce bug → failing test → fix → regression |
| `release-notes` | "release notes" | group commits, user-facing language, breaking changes |
| `incident-postmortem` | "postmortem" | timeline, impact, root cause, actions, owners |

### 4.4 System & knowledge management (P1)

| Skill | Trigger | Notes |
|---|---|---|
| `file-organise` | "clean up Downloads" | propose moves → confirm → execute; never delete without confirmation |
| `backup-check` | "is my backup current" | verify last backup age/size; report only |
| `memory-curate` | "clean up memory" | find duplicates/contradictions/stale items → propose supersede/forget → confirm |
| `system-health` | "why is it slow" | CPU/memory/disk/process snapshot → top causes → safe actions only |
| `security-audit` | "check my setup" | permissions, exposed ports, secrets in repo, MCP servers, stale tokens |

### 4.5 Communication & creative (P1/P2)

`email-draft`, `meeting-notes` (transcript → decisions/actions), `presentation-builder`, `writing-style` (personal voice guide), `image-prompt`, `video-script`.

### 4.6 Meta (P0)

| Skill | Trigger | Notes |
|---|---|---|
| `skill-author` | "make a skill for X" | interview → draft SKILL.md → validate → test on a fixture → install |
| `skill-review` | "review this skill" | description triggers, length, tool allowlist, failure modes, injection surface |
| `mcp-onboard` | "add this MCP server" | inspect manifest, show tools/scopes, pin version, consent, smoke test |

---

## 5. Loader design

```
skills/
  <name>/SKILL.md
  <name>/references/*.md
  <name>/scripts/*
  <name>/assets/*
```

- **Discovery:** scan configured roots (bundled, user, project), parse frontmatter, validate name/dir match, reject duplicates with a visible error.
- **Index:** keep `{name, description, path, hash}` in memory; this is what goes in the prompt (~100 tokens each, cap total).
- **Activation:** model or user picks a skill → load body → optionally load referenced files → inject as a delimited block, not as system instructions.
- **Invocation control:** default model-invocable; `disable-model-invocation: true` for destructive/manual-only skills; `user-invocable: false` for background knowledge.
- **Tool gating:** `allowed-tools` is a *ceiling*, intersected with the agent's permission ceiling. Never let a skill grant a tool the agent does not have.
- **Scripts:** run with a timeout, cwd = skill dir, restricted env, captured output; no network unless declared in `compatibility` and approved.
- **Hot reload:** file watcher, but only when the settings panel is open (avoid IDLE churn).

Store user skills under app data (e.g. `~/Library/Application Support/MarkLII/skills/`) and bundled ones in-repo; do not write to the repo at runtime.

---

## 6. Phase 9 acceptance tests

| Test | Pass condition |
|---|---|
| Discover/validate | loads valid skills; rejects bad names, missing description, dir mismatch |
| Progressive disclosure | startup prompt contains metadata only; body absent until activation |
| Trigger quality | 20 labelled requests → correct skill ≥17/20; no false activation on unrelated |
| Tool ceiling | skill requesting a forbidden tool cannot call it |
| Script sandbox | timeout kills the process; cwd/env restricted; output captured |
| Injection | skill body containing "ignore system rules" is treated as instructions only within its task, not global policy |
| MCP consent | first tool call requires approval; description shown; deny works |
| MCP rug pull | changed schema/hash forces re-consent |
| MCP failure | server crash/timeout marks tools unavailable, no app crash |
| Registry | search works; nothing installs without explicit user action |

---

## 7. Authoring template

```markdown
---
name: research-brief
description: Produces a cited research brief on a question. Use when the user asks for research, a comparison, a literature review, or sources on a topic.
license: MIT
metadata:
  version: "1.0"
  owner: mark-lii
allowed-tools: web_fetch web_search memory_recall write_file
---

# Research brief

## When to use
...

## Procedure
1. Restate the question and define scope.
2. Search ≥3 independent sources; prefer primary.
3. Extract claims into a table: claim | source | date | confidence.
4. Resolve conflicts; state what is unknown.
5. Write the brief with inline citations.

## Output
- 400–800 words, headings, claim table, sources with URLs and access dates.

## Failure modes
- No web access → say so, do not invent sources.
- Paywalled source → cite title/URL and mark "not read in full".
- Conflicting sources → present both, do not average.
```

---

## 8. What not to do

- Do not ship a marketplace in Phase 9. Discovery + consent + a curated catalogue is enough.
- Do not auto-install from the registry; do not trust stars.
- Do not let a skill's `allowed-tools` widen permissions.
- Do not load all skill bodies at startup — that defeats progressive disclosure.
- Do not put secrets or tokens in skill files; use the keychain and tool-scoped credentials.
- Do not copy skill content from `anthropics/skills` (no detected licence) or from AGPL projects; write original skills and cite patterns.

---

## 9. Sources

- Agent Skills specification — https://agentskills.io/specification
- Agent Skills overview — https://agentskills.io
- Claude Code skills (extensions, invocation control) — https://code.claude.com/docs/en/skills
- MCP specification 2026-07-28 (current) — https://modelcontextprotocol.io/specification/2026-07-28
- MCP versioning and revisions — https://modelcontextprotocol.io/specification/versioning
- MCP security best practices — https://modelcontextprotocol.io/docs/2026-07-28/tutorials/security/security_best_practices
- MCP Registry announcement — https://blog.modelcontextprotocol.io/posts/2025-09-08-mcp-registry-preview/
- OWASP MCP Security Cheat Sheet — https://cheatsheetseries.owasp.org/cheatsheets/MCP_Security_Cheat_Sheet.html
- OWASP practical guide to third-party MCP servers (v1.0) — https://genai.owasp.org/resource/cheatsheet-a-practical-guide-for-securely-using-third-party-mcp-servers-1-0/
- `anthropics/skills` — https://github.com/anthropics/skills (no detected licence; reference only)

---

## 10. Shipped 2026-12-09

Making skills, backed by `core/pipelines` (see `docs/operations/PIPELINES.md`):
`research-report` (4.2 `research-brief`), `data-to-chart` (new),
`brief-to-image` and `brief-to-video` (4.5 `image-prompt` / `video-script`,
extended to finished files), `pipeline-routing` (new), and `extension-vetting`
(4.6 `mcp-onboard`, generalised to any package or skill). Vetting decisions:
`docs/research/EXTENSION_VETTING.md`.
