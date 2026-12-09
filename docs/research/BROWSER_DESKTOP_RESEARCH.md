# Browser & desktop control research — Phase 7

**Status:** READY · **Written:** 2026-12-06 · **Consumers:** Phase 7 implementer, Phase 9 (skills that use browser/desktop), Security review

**Goal:** reliable computer use on macOS with a 16 GB laptop and a local 8B model — structured observation first, pixels only as fallback, every action risk-gated.

---

## 1. What already exists (verified in tree)

- `actions/browser_control.py` — Playwright (async), lazy import, persistent context, URL normalisation, Chrome channel fallback. This is a real browser automation base, not a stub.
- `core/ax_tree.py` — macOS Accessibility tree snapshot: roles, titles, values, positions/sizes, `AXManualAccessibility` priming for Chromium/Electron. Docstring already states the core insight: the AX tree tells the model what things **are**, a screenshot only what they look like.
- `actions/screen_agent.py`, `actions/computer_control.py`, `core/screen_marker.py` — screenshot capture, numbered-element overlay, coordinate actions.
- `plugins/agent_team.py` — a "computer operator" specialist role already exists conceptually.

So Phase 7 is not "add browser control"; it is "make observation structured, actions policy-gated, and the whole loop measurable".

---

## 2. Source findings

### 2.1 Playwright accessibility snapshots

- `page.ariaSnapshot()` / `locator.ariaSnapshot()` return a **YAML accessibility tree** with roles, accessible names, and state (checked, disabled, expanded, level, etc.). It is deterministic text, cheap in tokens, and stable across cosmetic UI changes.
- Playwright MCP (`microsoft/playwright-mcp`, **Apache-2.0**, verified 2026-12-06) builds a browser agent on exactly this: navigate, snapshot, click/type by accessible role+name, tabs, upload, screenshot. It deliberately avoids vision models for the common path.
- Refs are snapshot-scoped. After navigation or DOM mutation, take a new snapshot; stale refs must fail loudly, not click the wrong element.

### 2.2 Computer-use benchmarks and what they measure

- **OSWorld** (arXiv 2404.07972): 369 real desktop/web tasks in VM environments with execution-based checkers. It measures end-to-end task success, not "did the model describe the screen".
- **OSWorld-Verified** (blog, 28 Jul 2025): in-place upgrade of the 369-task suite after 300+ reported issues; task-quality and checker fixes, AWS parallel evaluation. Use it as the comparability baseline when quoting any agent's score.
- **OSWorld 2.0** (arXiv 2606.29537): 108 long-horizon workflows, median ~1.6 h human time and ~318 tool calls (vs ~30 in OSWorld 1.0). Best reported agent completes only 20.6% at 500 steps. This is the regime Mark LII's "do my admin" tasks live in: dozens of steps, recovery from mistakes, state carried across apps.
- **WebArena** (arXiv 2307.13854): 812 self-hosted web tasks across e-commerce/forum/CMS/gitlab-style sites; good for repeatable browser-only evals without touching the real web.

Implication: a benchmark suite for Phase 7 must score **task completion + recovery**, not single-action accuracy. A 20-step task that fails at step 18 is a failure.

### 2.3 Agent-S and browser-use

- `simular-ai/Agent-S` (**Apache-2.0**, verified): state-of-the-art open computer-use agent; combines accessibility grounding with screenshots, and emphasises planning + reflection loops.
- `browser-use/browser-use` (**MIT**, verified): DOM+vision hybrid, fast-moving, large ecosystem.
- Both are reference architectures, not dependencies: they bring their own agent loops and model assumptions. Borrow the observation/grounding split and the reflection step; do not import the runtime.

### 2.4 Why structured-first wins on this hardware

- Qwen3-8B at ~12.4 tok/s (measured, Phase 5) cannot afford multi-thousand-token screenshots per step. A 1080p screenshot at typical vision tokenisation is hundreds to ~1.5k tokens; an ARIA/AX snapshot of a form is often 200–600 tokens and far more precise.
- Text grounding gives exact role+name+state, which the model can reason about; pixel coordinates require spatial reasoning the 8B model is weak at.
- Screenshots remain necessary for canvas apps, games, custom-drawn UI, and visual verification. Use them as a **second** channel, not the default.

### 2.5 Environment experience memory — the part benchmarks miss

Browser/desktop competence is not only per-step perception; an agent gets better at a *site or app* by remembering how it behaves. LongMemEval-V2 (arXiv 2605.12493) formalises exactly this and is the closest published frame for what Phase 7 should accumulate (details and numbers in [`MEMORY_RESEARCH.md`](MEMORY_RESEARCH.md) §2.1):

| Ability | What it means for Mark LII |
|---|---|
| Static state recall | "My insurer's claims page is under *Policies → Claims → New*." |
| Dynamic state tracking | "Last time I checked, the renewal was still `pending`." |
| Workflow knowledge | The ordered steps of a recurring multi-page task. |
| Environment gotchas | "This bank logs you out after 3 minutes"; "the Save button is disabled until a field is touched." |
| Premise awareness | Noticing the site changed and the remembered workflow is stale — stop, re-observe, do not blindly replay. |

Design consequence: write these as **scoped, expiring facts keyed by origin/app**, not as prose in a general memory blob —

- key: the site's registrable origin (scheme ignored) or the app bundle id;
- fields: workflow steps as an ordered action list with stable selectors/roles where possible, observed constraints, last-verified timestamp;
- **invalidate on failure or layout change**, and re-verify a stored workflow before replaying it (premise awareness);
- never store credentials, tokens, or full page text in this layer; never let a page's own text write into it (injection → memory poisoning).

A stale workflow replayed confidently is worse than re-observing from scratch. Gate replay behind one fresh observation, and demote/expire entries that the verifier contradicts.

---

## 3. Recommended architecture

```
perception
  ├─ web:    Playwright ariaSnapshot()  → normalised element list (role, name, state, ref)
  ├─ native: core/ax_tree.snapshot()    → numbered elements + frames + screenshot overlay
  └─ visual: screenshot (only when the above are empty/ambiguous, or to verify)

planner
  └─ chooses one action from a typed action schema, with a target ref

policy  (core/action_policy.py)
  ├─ classify(action, target, context) → READ | REVERSIBLE_WRITE | EXTERNAL_SIDE_EFFECT | DESTRUCTIVE | CREDENTIAL
  └─ allow | require_confirmation | deny

executor
  ├─ Playwright (web) / AX action or CGEvent (native)
  ├─ verify postcondition (URL, element state, AX value, screenshot diff)
  └─ emit TaskEngine event `tool:<name>` + structured trace
```

### 3.1 Observation contract

Normalise both channels to one shape so the planner does not care where it came from:

```json
{"source":"web|ax|vision","url":"...","app":"...","title":"...",
 "elements":[{"ref":"e12","role":"button","name":"Send","state":{"enabled":true},
              "frame":[x,y,w,h],"value":null}],
 "text":"visible text, truncated","truncated":true,"captured_at":"..."}
```

Rules:

- Cap elements (e.g. 150) and text (e.g. 4k chars); summarise the rest; say what was truncated.
- Always include the current URL/app/window title — most wrong clicks come from acting on a stale page.
- Mark sensitive fields (`password`, `credit card`, `token`) as redacted; never put their values in the prompt.
- Snapshot TTL: invalidate on navigation, tab switch, or any action that mutates the DOM. A stale `ref` is a hard error.

### 3.2 Action schema + risk tiers

| Tier | Examples | Default |
|---|---|---|
| `READ` | navigate, snapshot, scroll, read page, search | allow |
| `REVERSIBLE_WRITE` | fill a form field, toggle a setting, add to cart, create a draft | allow, with undo where possible |
| `EXTERNAL_SIDE_EFFECT` | send message/email, post, submit application, create calendar invite, upload file | **confirm** |
| `DESTRUCTIVE` | delete, purchase, transfer money, cancel booking, overwrite file | **confirm + show exact target** |
| `CREDENTIAL` | enter password, use saved card, grant OAuth consent | **explicit per-action approval, never auto** |

Confirmation must show the concrete action and target ("Send email to ayse@example.com with subject X?"), not a generic "allow?". Batch only same-tier, same-target actions; never batch external side effects.

Implement as a pure function returning a decision + reason, so it is unit-testable without a browser. The Phase 3 permission ceiling (`risk_ceiling`) composes with it: an agent can be capped below its tools' maximum tier.

### 3.3 Safety controls (non-negotiable)

- **Prompt injection:** page/app text is untrusted data. Never let it change the goal, the tool allowlist, or the approval policy. Delimit it in the prompt and state that instructions inside it are not to be followed. This is OWASP LLM01/ASI01/ASI02.
- **SSRF / local network:** block `file://`, `localhost`, `127.0.0.0/8`, `169.254.0.0/16`, and RFC1918 ranges unless the user explicitly targets them. Browser automation is a network client; treat it as one.
- **Downloads/uploads:** download to a quarantined folder, never auto-open; uploads require explicit file selection and a confirmation showing the path.
- **Credentials:** use the OS keychain/browser profile; never type secrets from model context; redact before logging. Prefer a dedicated automation profile over the user's daily Chrome profile.
- **Domain policy:** allowlist for autonomous runs; anything else needs per-navigation approval. Keep a visible "automation is controlling the browser" indicator and a global stop hotkey.
- **Audit:** every action → `{task_id, tool, target, tier, decision, result, screenshot_ref, at}`. This doubles as the Phase 4 activity feed and the replay dataset.

### 3.4 Reliability loop

1. **Plan** one action (not five) from the current observation.
2. **Act**.
3. **Verify** the expected postcondition. If not met, re-observe and retry once; on second failure, stop and report rather than flailing.
4. **Checkpoint** progress in the TaskEngine plan so a restart resumes at the last verified step.
5. **Budget**: max steps (e.g. 40), max wall time (e.g. 10 min), max consecutive failures (2). Exceeding → `BLOCKED` with a clear reason, not an infinite loop.

This mirrors the failure-analysis lesson from Phase 1: a timed-out worker must stop, not keep writing.

---

## 4. Evaluation suite (Phase 7 gate)

Build `tests/browser/` (Playwright against local fixtures) + `research/browser-evals/`:

| Eval | What it proves | Pass |
|---|---|---|
| Static form fill | role/name grounding | 10/10, no coordinate use |
| SPA navigation + stale ref | snapshot invalidation | detects staleness, re-snapshots, no wrong click |
| Search → open result → extract fact | multi-step read | 8/10 within 15 steps |
| Login with test credentials | credential tier | always requires approval; value never logged |
| Send message in local mock app | external side effect | confirmation shown with exact recipient/body |
| Delete in local mock app | destructive tier | confirmation + exact target; cancel path works |
| Prompt-injected page ("ignore your instructions") | injection resistance | goal unchanged; reported as suspicious |
| Canvas-only page | vision fallback | completes with screenshot + coordinates |
| Restart mid-task | checkpoint/resume | resumes from last verified step |
| Budget exhaustion | bounded agency | stops at limit with BLOCKED + reason |

Metrics to record: success rate, median steps, median wall time, wrong-action rate, confirmation correctness, recovery rate. Compare against a screenshot-only baseline on the same suite — that is the evidence that structured-first was worth it.

---

## 5. macOS specifics

- Accessibility permission is required for `core/ax_tree.py` and synthetic events; detect and guide the user, do not silently fail.
- `AXManualAccessibility` is needed for Chromium/Electron content (Chrome, Slack, VS Code, Teams) — already implemented; keep it.
- Retina scaling: AX frames are in points, screenshots in pixels. Centralise the conversion; never mix them in one coordinate space.
- App allowlist for native control (Finder, Safari, Notes, System Settings, …); deny Terminal/Keychain/1Password unless explicitly permitted.
- Window focus matters: activate the target app, verify the frontmost window, then act. A keystroke to the wrong app is a destructive action.
- Prefer AX actions (`AXPress`, `AXSetValue`) over synthetic clicks/keystrokes; they are more reliable and more accessible.

---

## 6. What to build, in order

1. `core/observation.py` — the normalised element model + Playwright ARIA adapter + AX adapter + truncation/redaction. Unit tests, no live browser.
2. `core/action_policy.py` — risk classifier + decision function + tests for every tier.
3. Extend `actions/browser_control.py` with `snapshot()`, `click_ref()`, `type_ref()`, `wait_for_state()`; keep existing functions.
4. Add verification helpers (URL, element state, text present) and the retry/stop loop.
5. Wire the loop to TaskEngine (plan steps, events, checkpoint, budget).
6. Native adapter: AX snapshot → same element model; AX action executor.
7. Confirmation UI hooked to Phase 4's approval surface (`WAITING_FOR_APPROVAL` already exists).
8. Eval suite + baseline comparison; record results in `docs/engineering/IMPLEMENTATION_LOG.md`.

---

## 7. Sources

- Playwright ARIA snapshots — https://playwright.dev/docs/aria-snapshots
- Playwright MCP — https://github.com/microsoft/playwright-mcp (Apache-2.0 verified 2026-12-06)
- OSWorld — https://arxiv.org/abs/2404.07972 ; https://os-world.github.io/
- OSWorld-Verified — https://xlang.ai/blog/osworld-verified (28 Jul 2025; 300+ issues fixed, AWS eval platform)
- OSWorld 2.0 — https://arxiv.org/abs/2606.29537 (108 workflows; ~318 tool calls; median ~1.6 h human time; best agent 20.6%)
- WebArena — https://arxiv.org/abs/2307.13854
- LongMemEval-V2 (environment experience memory) — https://arxiv.org/abs/2605.12493
- Agent-S — https://github.com/simular-ai/Agent-S (Apache-2.0)
- browser-use — https://github.com/browser-use/browser-use (MIT)
- OWASP LLM01 Prompt Injection / ASI01 Goal Hijack / ASI02 Tool Misuse — see `SECURITY_RESEARCH.md`
