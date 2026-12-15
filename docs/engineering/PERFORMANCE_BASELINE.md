# Performance Baseline — recorded before changes (Phase 0)

**Recorded:** 2026-12-06 · Machine: Apple M5, 16 GB unified, macOS · Method: live process/config inspection + full test run. Inference numbers marked "in-repo" are from existing `brain/` logs/code comments, not re-measured in this pass (re-measure in Phase 5/12; do not fabricate).

## Test baseline
| Metric | Value |
|---|---|
| Test suite | 379 passed, 0 failed, 4 warnings, **32.2 s** |
| Command | `./venv/bin/python -m pytest tests/ -q` |

## Memory baseline (live, idle)
| Consumer | RSS (approx, `ps`) | Notes |
|---|---|---|
| LM Studio app + helpers | ~0.5–1.7 GB | Electron; renderer largest. No model loaded. |
| Ollama daemon | ~35 MB (+ model when loaded) | 27B model NOT loaded (would exceed RAM) |
| macOS compressor | 79,236 pages occupied (~1.2 GB) / 1,603,166 stored | System already under memory pressure with apps open |
| Mark LII (when running) | not measured idle in this pass | Measure at Phase 5 with `/usr/bin/time -l` + `psutil` |

## Inference baseline (existing, in-repo measurements)
| Path | Latency | Source |
|---|---|---|
| MLX router (Qwen3-4B + LoRA v6/v7) | tens of ms/route warm; <1 s worst | `brain/local_brain.py`, `brain/bench.py` scoring: precision/safety/latency p50/p95/tok·s⁻¹ |
| Gemini screen read (vision task) | ~2 s (3.6-flash) vs 26–47 s failures on stale model | `core/models.py` comments 2026-09-14 |
| faster-whisper `base.en` STT | 0.58 s per 6.8 s speech (~12× RT) | `core/local_speech.py` |
| Gemini Live voice | streaming native audio; quota-bound (~500 req/day free tier) | `main.py`, `brain/local_brain.py` docstring |

## Measured additions (2026-12-06)
| Metric | Value | Command |
|---|---|---|
| `import ui` (full UI module) | **155 ms** total (PyQt6.QtCore 57 ms, QtWidgets 37 ms, QtGui 28 ms) | `./venv/bin/python -X importtime -c "import ui"` |
| Local Only Mode live check | text served locally; vision refused `LocalOnlyError`; config restored | `core.inference.route_for` + `models.call` |
| Full suite (shared tree, incl. parallel Phase 4 tests) | **410 passed**, 34.7 s | `./venv/bin/python -m pytest tests/ -q` |
| `import main` (startup import cost, no app start) | **560.8 ms** total — google.genai 266.9 ms (types 227.6), sounddevice 72.0, ui 68.6, numpy 45.9 | `./venv/bin/python -X importtime -c "import main"` |

## Known bottlenecks to profile in Phase 12
1. `core/models.call` worst-case: candidates × keys sequential failures before success.
2. Three co-resident runtimes (LM Studio Electron + Ollama + in-process MLX).
3. `MissionHUD` 40 ms repaint timer; `ui.py` monolith start-up import cost.
4. Whole-file JSON memory writes; per-call config parses outside `core/models.py` cache.
5. Vision-per-step screen/browser loops.

## Local-model target budget (Qwen3-8B Q4_K_M, 8K ctx, M5/16 GB)
Weights ~4.9 GB + KV ~0.4–0.8 GB + runtime ~0.5 GB ≈ **6 GB**; plus macOS ~3.5 GB, app ~1.5 GB, browser 1–2 GB ⇒ fits, ~3 GB headroom. Benchmark tokens/s + TTFT **after install** (Phase 5) — record in `research/model-evaluations/`. Do not publish estimates as measurements.

## Start-up (2026-12-15)
`venv/bin/python tools/startup_bench.py --native` runs the real interface in real but unseen windows, with the camera, microphone, network and config writes stubbed. Before = commit 3fd69de. Two or three runs each on a busy Mac (9-11 GB of swap in use).

| | Before | After |
|---|---|---|
| Boot sequence first on screen after launch | 3.3-4.1 s | 0.30-0.46 s |
| Its frame rate | 14-43 fps | 60 fps |
| Longest freeze in it | 0.77-1.4 s | 28 ms (none over 33 ms) |
| Interface blocked by the hand-tracking import | 0.75-1.4 s | 0 (worker thread) |
| Interface thread blocked in total, first 12 s | 1.1-1.4 s | 0.32-0.39 s |
| Reactor assembly, orb and hub | 29-30 fps | 60 fps |
| Memory at launch for the 4B router | about 2.5 GB | 0 until first used |

The "before" figures leave out the camera check that also ran on the interface thread, so the real thing was worse. Frame rate after is the helper process's display link; the animations themselves run in the window server.

