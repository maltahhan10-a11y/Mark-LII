# Failure analysis (seeded Phase 0, extended per phase)
1. Local LLM path dead by config: llm_provider/url/model unset -> defaults Ollama llama3.2 (not pulled). Fix Phase 1/6.
2. local_first=false: quick typed commands pay Gemini round-trip despite trained MLX router.
3. agent_team timeout marks agent failed but worker thread continues (no cancellation).
4. harness/agent_team state in-memory only: restart loses missions; no verification evidence beyond model text.
5. No Local Only enforcement: cloud fallback silent.
6. Ollama 27B model (17.7GB) exceeds 16GB RAM: loading would thrash; never auto-load.
7. LM Studio server off by default: :1234 unreachable until user starts server in app.
Each entry gains repro + root cause + fix commit when addressed.
