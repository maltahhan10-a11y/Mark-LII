# Failure analysis (seeded Phase 0, extended per phase)
1. Local LLM path dead by config: llm_provider/url/model unset -> defaults Ollama llama3.2 (not pulled). Fix Phase 1/6.
2. local_first=false: quick typed commands pay Gemini round-trip despite trained MLX router.
3. agent_team timeout marks agent failed but worker thread continues (no cancellation). **Fixed Phase 1:** cooperative cancel/deadline checks at every `_step` phase boundary in `plugins/agent_team.py` (threads can't be killed; work now aborts at next boundary instead of writing files after failure was reported).
4. harness/agent_team state in-memory only: restart loses missions; no verification evidence beyond model text. **Fixed Phase 2:** `core/task_engine.py` persistent SQLite lifecycle with verification gate (COMPLETED impossible without `verification.passed`), bounded retries + backoff, restart recovery (RUNNING/VERIFYING → QUEUED), dependency-ready computation, append-only event log for the Phase 4 feed. Harness/agent_team migration onto the engine lands in Phase 3.
5. No Local Only enforcement: cloud fallback silent.
6. Ollama 27B model (17.7GB) exceeds 16GB RAM: loading would thrash; never auto-load.
7. LM Studio server off by default: :1234 unreachable until user starts server in app.
Each entry gains repro + root cause + fix commit when addressed.
