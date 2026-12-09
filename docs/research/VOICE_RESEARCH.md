# Voice research — Phase 11

**Status:** READY · **Written:** 2026-12-06 · **Consumers:** Phase 11 implementer, Phase 3 (voice-driven orchestration), Phase 4 (voice state in UI), Phase 8 (transcript memory)

**Goal:** keep the Gemini Live experience that already works, make it survive long sessions and interruptions, and add a provider seam so voice is not hostage to one vendor.

---

## 1. What already exists (verified in tree)

- `actions/call_session.py` — a dedicated Gemini Live session for phone calls, separate from the assistant's own loop, with telephone-band audio and transcript-based hangup. Correct architectural instinct: **one session per conversation context**.
- `core/stt.py` — faster-whisper (VAD-buffered) and Vosk streaming, partial-result callbacks, confidence gating, `is_speech()` pre-filter.
- `core/tts.py` — EdgeTTS (cloud, no key), Kokoro (offline, ~330 MB), ElevenLabs; sentence chunking, pre-warm, silence trimming, gapless playback.
- `core/audio_devices.py`, `core/voice_gate.py`, `core/local_speech.py`, `core/mic_conditioner.py` — device resolution, gating, local fallback, mic conditioning.
- Gemini Live is already the realtime core; `models.for_task("live")` selects the model.

The gap is not "add voice". It is **lifecycle, interruption, latency visibility, and a provider interface**.

---

## 2. Source findings

### 2.1 Gemini Live session limits (official docs)

- Without context compression: **audio-only sessions are limited to 15 minutes**; **audio+video sessions to 2 minutes**. Exceeding the limit terminates the session.
- Connection lifetime is separately limited to roughly **10 minutes**.
- **Context window compression** (sliding window) extends sessions to unlimited duration; **session resumption** lets a client reconnect using the last `SessionResumptionUpdate.new_handle`, and handles stay valid **2 hours** after termination; the server sends **GoAway** with `timeLeft` before a connection ends.
- On `gemini-4-live`, `system_instruction` and `tools` can be **updated mid-session** without reconnecting (`send_context_update`); updates apply in order. Appending background context without triggering a turn is `send_client_content(turn_complete=False)`.
- Implication: any long-running voice session must handle proactive reconnection and summarise/compress context, or the assistant will simply stop mid-conversation.

Source: `ai.google.dev/gemini-api/docs/live-session` (session management).

### 2.2 OpenAI Realtime

- Speech-to-speech model that works directly on audio, maintains conversation state, and calls tools; positioned for **barge-in, low first-audio latency, natural turn taking, realtime tool use**.
- Transports: **WebRTC** in the browser, **WebSocket** on the server. The usual flow uses an **ephemeral client secret** minted server-side, not the long-lived API key in the client.
- VAD/turn detection is configurable; tools, handoffs, and guardrails attach to the realtime agent the same way as text agents.
- OpenAI recommends keeping **tool execution and session control server-side**.
- Current docs use `gpt-realtime-2.1` in examples; treat model names as configuration, not constants.

Source: `platform.openai.com/docs/guides/realtime` (fetched 2026-12-06).

### 2.3 Pipecat and LiveKit Agents

- **Pipecat** (`pipecat-ai/pipecat`, **BSD-2-Clause**, verified): frame-based pipeline for voice/multimodal agents; transport-agnostic; composable STT/LLM/TTS/VAD stages. Good reference for a clean pipeline abstraction.
- **LiveKit Agents**: WebRTC SFU + agent framework; strong at multi-party, turn detection, interruption, and mobile/web clients. Overkill for a single desktop process, but its session/track model is instructive.
- The common lesson: separate **transport**, **VAD/turn detection**, **ASR**, **LLM**, **TTS**, and **interruption handling**. Vendors change; the pipeline should not.

### 2.4 Latency: a budget, not a slogan

Perceived response = endpointing + ASR + LLM TTFT + TTS first chunk + playback start. Targets for this project (to be measured, not assumed):

| Stage | Target | Notes |
|---|---|---|
| VAD endpoint | 200–500 ms | shorter = snappier but more cut-offs |
| ASR final | 100–300 ms | streaming/partials hide most of it |
| LLM TTFT | 300–700 ms local warm | measured 0.40–0.69 s for Qwen3-8B |
| TTS first chunk | 150–300 ms | Kokoro local; EdgeTTS adds network |
| Network | 50–150 ms | cloud providers |
| **Perceived total** | **< 1.2 s** | aim < 800 ms cloud, < 1.5 s local |

Measure at each boundary with monotonic timestamps and emit an OpenTelemetry span per turn (see `ORCHESTRATION_RESEARCH.md`). Do not quote a single "latency" number without the breakdown.

---

## 3. Recommended architecture

```
VoiceProvider (interface)
  ├─ GeminiLiveProvider      (default, existing)
  ├─ OpenAIRealtimeProvider  (optional cloud)
  └─ LocalPipelineProvider   (Whisper/Vosk + Qwen + Kokoro; offline)

VoiceSessionManager
  ├─ lifecycle: start / reconnect / compress / end
  ├─ barge-in: cancel TTS + LLM stream, keep partial transcript
  ├─ transcript: append to memory episode, summarise on end
  └─ metrics: per-turn spans, WER proxy, interruption latency

Audio I/O
  ├─ device resolution + echo cancellation + AGC
  └─ half-duplex fallback when AEC is unavailable
```

### 3.1 Provider interface

```python
class VoiceProvider(Protocol):
    async def start(self, config: VoiceConfig) -> None: ...
    async def send_audio(self, pcm: bytes) -> None: ...
    async def send_text(self, text: str) -> None: ...
    async def events(self) -> AsyncIterator[VoiceEvent]: ...  # partial, final, audio, tool_call, error
    async def interrupt(self) -> None: ...
    async def close(self) -> None: ...
```

`VoiceEvent` should be a small typed union: `transcript_partial`, `transcript_final`, `audio_chunk`, `tool_call`, `turn_complete`, `session_ending`, `error`. The UI and orchestrator consume events, not vendor payloads.

### 3.2 Session lifecycle rules

1. Track `session_start`, `last_activity`, `turns`, `bytes_in/out`.
2. On `GoAway` or at ~80% of the known limit: finish the current turn, summarise the conversation, reconnect with the summary + last N turns.
3. On network drop: exponential backoff (1, 2, 4, 8 s, cap 30 s), max 5 attempts, then fall back to local pipeline or text mode with a spoken explanation.
4. On end: write a transcript episode to memory (Phase 8) and a one-paragraph summary; never lose the last turn.
5. Never run two live sessions for the same conversation. The phone-call session is separate by design; the main assistant session must be paused or muted during a call.

### 3.3 Barge-in

- Detect user speech while TTS is playing (VAD on the mic, echo-cancelled).
- Immediately: stop playback, cancel the TTS queue, cancel the LLM stream (`InferenceService` already supports cancellation), and send `interrupt` to the provider.
- Keep the partial assistant transcript so the model knows what was actually heard.
- Target: audio stops **< 200 ms** after speech onset; do not wait for ASR.
- Guard against false barge-in from the assistant's own output: require AEC or a half-duplex mode where the mic is gated during playback. Log false-interrupt rate.

### 3.4 Turn detection

- Prefer provider VAD for cloud realtime; use Silero/faster-whisper VAD locally (already present).
- Tune endpointing by context: short commands 250–350 ms; dictation/long answers 500–800 ms.
- Expose a "push to talk" fallback for noisy rooms; it removes the hardest failure mode.
- Do not act on low-confidence ASR: ask a short clarification instead. `stt.py` already returns confidence — use it in the voice loop, not just at the edges.

### 3.5 Tool calls over voice

- Read-only tools: execute and speak a one-line result.
- Writes/destructive: speak the confirmation ("Send it to Ayse?") and require an explicit yes; route through the Phase 4 approval surface so the screen shows the same request.
- Long results: speak a summary, offer "want the details?" — never read a 20-row table aloud.
- Tool latency: speak a filler ("checking…") only if the tool exceeds ~700 ms; do not fill every turn.

### 3.6 Offline / Local Only Mode

- Local pipeline: Vosk/faster-whisper → Qwen3-8B (`/no_think` for latency) → Kokoro. Quality is lower; latency is higher; privacy is absolute.
- Surface the mode clearly ("local voice — slower, stays on device") and do not silently fall back from cloud to local mid-sentence.
- Benchmark: end-to-end turn latency, WER on a 30-utterance set, and CPU/GPU load on M5/16 GB. Record in `MODEL_COMPARISON.md` only as measured.

---

### 3.7 Automations (bounded, approval-gated)

Voice and automation share Phase 11 because the main automation trigger is often "Mark, every morning…". Reuse `core/scheduler.py` and the TaskEngine; do not build a second cron.

```json
{
  "id": "auto_morning_brief",
  "trigger": {"kind": "cron", "expr": "0 7 * * 1-5", "tz": "Europe/Istanbul"},
  "objective": "Produce the weekday morning brief",
  "approval": "none|on_write|always",
  "budget": {"max_runtime_s": 120, "max_tool_calls": 15, "max_runs_per_day": 1},
  "catch_up": "skip|once",
  "quiet_hours": ["23:00-07:00"],
  "enabled": true
}
```

Rules:

- **Bounded:** per-run timeout, tool-call cap, runs/day cap, retry cap. A failed run does not retry forever.
- **Approval policy:** read-only automations may run unattended; any `EXTERNAL_SIDE_EFFECT`/`DESTRUCTIVE` step pauses at `WAITING_FOR_APPROVAL` and notifies. `always` asks before starting.
- **Idempotent:** each run has a key (`automation_id + scheduled_at`); re-running must not duplicate emails/events. Store `last_run`, `next_run`, `last_result`.
- **Missed runs:** explicit policy — skip (default for briefs) or run once on wake (default for reminders). Never replay a week of runs.
- **Visibility:** every run creates a task and emits events; the UI shows next run, last result, and a disable switch.
- **Dry run:** let the user preview what an automation would do before enabling it.
- **Quiet hours:** no speech after hours; queue a silent notification instead.
- **Failure escalation:** two consecutive failures → disable and tell the user, with the error, rather than silently retrying.

This is the "no unbounded consumption / no rogue agent" control applied to scheduled work (LLM06, ASI10).

## 4. Phase 11 acceptance tests

| Test | Pass condition |
|---|---|
| Provider swap | Gemini ↔ local pipeline behind one interface; config change only |
| Session limit | simulated `GoAway` at 80% → summarise, reconnect, no lost turn |
| Network drop | 3 forced drops → reconnect with backoff; user hears a brief notice |
| Barge-in | speech during TTS stops audio < 200 ms; LLM stream cancelled |
| False barge-in | assistant audio alone does not interrupt (AEC/half-duplex) |
| Low confidence | ASR confidence below threshold → clarification, no action |
| Tool confirmation | "send email" over voice requires explicit yes; screen shows approval |
| Transcript memory | session end writes episode + summary; recall works next session |
| Local Only | cloud provider never contacted; local pipeline completes a turn |
| Metrics | every turn has endpoint/ASR/TTFT/TTS/total timings |
| Automation idempotency | re-running the same scheduled key does not duplicate a send/create |
| Automation approval | a write step pauses at WAITING_FOR_APPROVAL and notifies |
| Missed run | `skip` does nothing; `once` runs at most one catch-up |
| Automation failure | two consecutive failures disable it and surface the error |

---

## 5. What not to do

- Do not build a second voice stack beside Gemini Live; wrap it.
- Do not hold one session open forever and hope; the limits are documented.
- Do not let TTS block the event loop; play in a dedicated thread/queue (already the pattern).
- Do not speak raw model output with markdown, URLs, or code blocks; normalise for speech.
- Do not auto-confirm actions because "the user said yes earlier"; confirmation is per action.
- Do not claim a latency figure without a breakdown and a measured date.

---

## 6. Sources

- Gemini Live session management — https://ai.google.dev/gemini-api/docs/live-session
- Gemini Live API overview — https://ai.google.dev/gemini-api/docs/live
- OpenAI Realtime guide — https://platform.openai.com/docs/guides/realtime
- OpenAI Realtime VAD — https://platform.openai.com/docs/guides/realtime-vad
- OpenAI voice agents overview — https://platform.openai.com/docs/guides/voice-agents
- Pipecat — https://docs.pipecat.ai/ ; https://github.com/pipecat-ai/pipecat (BSD-2-Clause)
- LiveKit Agents — https://docs.livekit.io/agents/
- Current implementation — `actions/call_session.py`, `core/stt.py`, `core/tts.py`, `core/audio_devices.py`
