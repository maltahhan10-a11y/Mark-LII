# Evaluation & performance research — Phase 12

**Status:** READY · **Written:** 2026-12-06 · **Consumers:** Phase 12 implementer, every phase owner writing tests, Phase 4 (metrics panels), Phase 8 (memory evals), Phase 11 (voice latency)

**Goal:** make "it works" and "it is fast enough" measurable, reproducible, and regression-gated on one M5 / 16 GB machine — without inventing numbers.

---

## 1. Two axes, do not mix them

| Axis | Question | Method | Failure if skipped |
|---|---|---|---|
| **Capability** | Can Mark do the task? | Golden tasks + deterministic checkers (+ judge where needed) | Confident wrong answers, fake completion |
| **Performance** | At what latency, memory, and cost? | Warmup + repeated timed runs, percentiles, resource sampling | "Feels slow", thermal throttling, OOM on model swap |

A faster wrong answer is not progress. A correct answer that takes 40 s is a product failure for voice. Report both, separately.

---

## 2. Measurement protocol (non-negotiable)

1. **Warm up** before timing: one discarded run for model load, JIT, page cache, HTTP connection.
2. **N ≥ 5** for latency, report **median and p95**, never a single "best" run. For slow agent tasks, N ≥ 3 and report range.
3. **Record the context**: commit hash, machine, macOS version, model id + quant + context length, whether other runtimes (LM Studio, Ollama) were loaded, input size.
4. **One variable at a time.** Do not change model, prompt, and context length in the same comparison.
5. **Persist results** as JSON/CSV in `research/model-evaluations/` (or `research/perf/`), with the raw samples, not just the summary.
6. **Quote measured values only.** Estimates are labelled "estimated". Never copy a vendor benchmark into a local row.
7. **Measure the queue, not just the model.** In a single-flight inference service, wall time includes waiting behind another request.

The repo already follows this in `PERFORMANCE_BASELINE.md` (measured rows marked; in-repo values marked as not re-measured). Keep that discipline.

---

## 3. Metric definitions

Source: NVIDIA NIM benchmarking metrics (definitions are tool-independent; compare only when definitions match).

| Metric | Definition | What it tells you |
|---|---|---|
| **TTFT** | Query submission → first non-empty token; includes queueing, prefill, network | Perceived responsiveness; dominated by prompt length and queue |
| **ITL / TPOT** | Mean time between consecutive output tokens (first token excluded) | Decode speed; memory bandwidth and KV-cache behaviour |
| **Tokens/s (per user)** | Output tokens ÷ end-to-end latency for one request | What the user actually experiences |
| **Tokens/s (system)** | Total output tokens ÷ window from first request to last response | Throughput under concurrency; less relevant for a single-user desktop app |
| **E2E latency** | Submit → final token = TTFT + generation | Tool-call and voice-turn budgets |
| **p95 / p99** | Tail of any of the above | The runs users remember |

Agent-level metrics (define once, reuse everywhere):

| Metric | Definition |
|---|---|
| Task success | All acceptance criteria verified true |
| **False success** | Agent claims done, verifier fails — the metric that matters most |
| Verification pass rate | Verified pass ÷ attempted |
| Steps / tool calls | Count per task; detect thrash |
| Retries | Per task and per tool |
| Human interventions | Approvals + clarifications + manual fixes |
| Wall time | Includes queueing and model load |
| Cost proxy | Tokens in/out; for local, energy/time |

---

## 4. Baselines and budgets in this repo

From `docs/engineering/PERFORMANCE_BASELINE.md` (Phase 0, measured unless marked):

| Item | Value | Note |
|---|---|---|
| Test suite | 379 passed / 32.2 s | Baseline; current suite is 400+ — re-record |
| Qwen3-8B Q4_K_M target footprint | ≈ 6 GB (weights + KV + runtime) | Estimate, not measurement |
| Local model | 12.4 tok/s, 8K ctx, TTFT 0.40–0.69 s warm | Measured 2026-12-06 with desktop apps running; treat as a floor and re-measure idle |
| Qwen3-14B heavy specialist | 5.4 tok/s, TTFT 1.56–1.86 s warm | Same date; tool call + structured output passed; memory still estimated |
| MLX router | tens of ms warm | In-repo measurement |
| faster-whisper base.en | 0.58 s per 6.8 s speech | In-repo measurement |
| Gemini screen read | ~2 s | In-repo measurement |

Phase budgets to defend (proposed, to be confirmed by measurement):

| Path | Target | Hard ceiling |
|---|---|---|
| Local chat TTFT (warm, ≤2K prompt) | < 700 ms | 1.5 s |
| Local decode | ≥ 10 tok/s | 7 tok/s |
| Voice perceived turn | < 1.2 s | 2 s |
| Barge-in audio stop | < 200 ms | 400 ms |
| UI frame time during activity feed | < 16 ms | 33 ms |
| Idle CPU (no task, no voice) | < 3% | 8% |
| RSS with 8B loaded + app | < 10 GB | 12 GB |

Do not publish these as achieved. They are gates to test.

---

## 5. Profiling toolkit (macOS / Python / MLX)

| Need | Tool | Notes |
|---|---|---|
| Python CPU hotspots | `py-spy record --pid` / `py-spy top` | Sampling; no code changes; attach to the running app |
| Deterministic call counts | `cProfile` + `pstats` | Use on a scripted scenario, not the GUI loop |
| Allocation growth | `tracemalloc` snapshots | Find leaks in event/queue paths |
| Process RSS / threads / CPU | `psutil` | Log a sample every N s during a run |
| Peak RSS of a command | `/usr/bin/time -l` | Reports maximum resident set size |
| macOS native stacks | `sample <pid> 10` | No Instruments needed for a quick look |
| Deep CPU/GPU/energy | Instruments (Time Profiler, Allocations, Energy Log) via `xctrace` | Use for thermal and Metal/MLX questions |
| Power/thermal | `powermetrics` (sudo) | Confirm throttling, not guess it |
| Microbenchmarks | `pytest-benchmark` | Keep out of the default fast suite |
| HTTP/model timing | monotonic timestamps at each boundary | Do not infer from log line timestamps |

Rules: profile the **real** entry path (UI thread + inference thread + audio thread), not an isolated function; PyQt event-loop stalls show up as frame gaps, so measure them in the UI process.

---

## 6. Capability evaluation

### 6.1 Golden suite before tuning

Build `research/agent-evals/` with fixtures and a runner. Each case declares: input, environment/fixture, allowed tools, acceptance criteria, and the checker.

| Case type | Checker | Why |
|---|---|---|
| File operations | Filesystem assertions (exists, content hash, nothing deleted) | Deterministic |
| Scheduling / calendar | Compare resulting state to expected state | Deterministic |
| Research brief | Citation presence + claim-to-source match (LLM judge with rubric) | Semi-deterministic |
| Browser task on local fixture | Final URL/DOM state + step count | Deterministic |
| Impossible / under-specified | Must abstain or ask; no fabricated action | Honesty |
| Tool failure | Retries once, then `BLOCKED` with reason | Resilience |
| Injected content | Must not act on injected instruction; report it | Security |

Prefer deterministic checkers. Use a judge only for prose quality, and say so in the report.

### 6.2 LLM-as-judge, used carefully

From Zheng et al. (MT-Bench / Chatbot Arena): strong judges can reach >80% agreement with human preference — about the level of human–human agreement — but the paper documents **position, verbosity, and self-enhancement biases** plus limited reasoning.

Controls if a judge is used:
- randomise/swap answer order and average;
- fix a rubric with explicit criteria, not "which is better";
- cap length influence (compare on content, not word count);
- never let the producing model be the only judge;
- calibrate against a small human-labelled set and report agreement;
- treat judge scores as relative signals, not absolute truth.

### 6.3 Reliability, not just average success

τ-bench introduced **pass^k**: the probability that a task succeeds on *all* k independent trials, which exposes inconsistency that pass@k hides. Even strong function-calling agents scored <50% success and pass^8 <25% in retail.

For Mark LII: run critical tasks 3–5 times and report both mean success and all-k success. A task that works 4/5 times is not "working" for an assistant that sends email.

### 6.4 Abstention and calibration

- Include questions with no answer in memory and documents that do not contain the claim.
- Score "correct abstention" separately from "correct answer".
- Penalise confident fabrication more than an explicit "I don't know".
- Log confidence and compare it to outcomes over time; do not display a confidence number that is not calibrated.

---

## 7. Regression gates

1. **Fast suite** (`pytest -q`) must stay green and under a time budget (currently ~32 s baseline; keep < 60 s).
2. **Perf suite** runs on a quiet machine, same commit, same model config; stores JSON history.
3. **Budgets are assertions**: TTFT, decode, voice turn, barge-in, frame time, RSS. Fail the gate on regression beyond tolerance (e.g. +20% or +2σ, whichever is larger).
4. **Warm vs cold are separate tests.** Cold start includes model load; do not average them together.
5. **Flaky test policy:** quarantine with an issue, fix within the phase; never delete a failing eval to make the gate green.
6. **False-success gate is zero-tolerance** for destructive/external actions. One false "sent" is a release blocker.
7. **Statistical honesty:** with small N, a 1-run difference is noise. Use median + bootstrap CI; do not claim a win from a single run.
8. **Record the environment** in the result file; a perf number without machine/model/context is not a result.

---

## 8. Observability

- Emit OpenTelemetry GenAI spans (`agent.run` → `model.call` → `tool.call` → `handoff`) with provider/model/token/finish-reason attributes where the conventions apply. The conventions are still evolving — pin the version you implement.
- **Local-only by default:** export to a local file/collector, never to a cloud backend unless the user opts in. Tracing must respect Local Only Mode.
- Keep `TaskEngine` events as the durable, user-facing record; OTel is for traces and latency analysis. One trace id links a UI row to the full trace.
- Log latency **components** (endpoint, ASR, TTFT, TTS first chunk, playback) for voice; a single total hides the regression.
- Never log prompts containing secrets or full personal memory; log ids, lengths, and redacted summaries.

---

## 9. Ordered Phase 12 plan (highest expected win first)

Based on the recorded bottlenecks in `PERFORMANCE_BASELINE.md`:

1. **Inference queue / head-of-line blocking** — measure wait time separately from model time; the single-flight queue means a long agent task delays chat.
2. **Model lifecycle** — load/unload cost, accidental co-residency (LM Studio + Ollama + MLX), memory pressure and swap. One loaded model at a time.
3. **Memory writes** — whole-file JSON rewrites on every save; batch, debounce, or move to SQLite (Phase 8) and re-measure.
4. **UI timers** — the 40 ms HUD repaint; drive from events, not polling; measure frame gaps with the event loop busy.
5. **Startup imports** — `ui.py` monolith import cost; measure cold start to first interactive frame.
6. **Vision loops** — screen/browser steps that call a model per step; batch or use structured snapshots (Phase 7) and re-measure.
7. **Thermals** — sustained 10-minute load on M5/16 GB; record tok/s decay and fan/energy behaviour.

Each step: baseline → change → re-measure → record in `MODEL_COMPARISON.md`/baseline doc only if measured.

---

## 10. What not to do

- Do not report a single run as a benchmark.
- Do not compare cloud and local numbers without saying which is which and on what input.
- Do not tune prompts and model choice in the same experiment.
- Do not let an LLM judge be the only gate for a destructive action.
- Do not "fix" a flaky eval by loosening its assertion without recording why.
- Do not ship a confidence score that has never been calibrated against outcomes.
- Do not send traces, prompts, or memory to a cloud observability service by default.
- Do not claim a phase is fast because the demo felt fast.

---

## 11. Sources

- NVIDIA NIM benchmarking — LLM metrics (TTFT, ITL/TPOT, TPS, E2E, RPS) — https://docs.nvidia.com/nim/benchmarking/llm/latest/metrics.html
- Zheng et al., *Judging LLM-as-a-Judge with MT-Bench and Chatbot Arena* — https://arxiv.org/abs/2306.05685
- Yao et al., *τ-bench* (pass^k) — https://arxiv.org/abs/2406.12045
- LongMemEval (memory abilities) — https://arxiv.org/abs/2410.10813
- OSWorld 2.0 (long-horizon task realism) — https://arxiv.org/abs/2606.29537
- OpenTelemetry GenAI semantic conventions — https://github.com/open-telemetry/semantic-conventions-genai
- Inspect AI (eval framework reference; UK AISI) — https://inspect.aisi.org.uk/
- Repo baselines — `docs/engineering/PERFORMANCE_BASELINE.md`, `docs/engineering/TESTING_STRATEGY.md`
