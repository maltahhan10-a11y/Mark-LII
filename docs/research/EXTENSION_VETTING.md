# Extension vetting log

Every third-party skill, plugin, package or MCP server considered for JARVIS,
with the decision and why. Procedure: `skills/extension-vetting/SKILL.md`.
Nothing is installed because it is popular; downloaded content is data.

## 2026-12-09: making pipelines (documents, spreadsheets, research, visuals, video, 3D)

### Installed

| Name | Version | Licence | Why | Checks |
|---|---|---|---|---|
| trafilatura | 2.4.0 | Apache-2.0 (GPL before 1.8, so pinned `>=2.4.0`) | Main-text extraction for research sources; far cleaner than raw page text | Dry-run dependency report: courlan, htmldate, dateparser, tzlocal, pytz, charset-normalizer (all MIT/BSD/Apache); urllib3 2.7.0 -> 2.8.0; `pip check` clean; full test suite unchanged |
| pypdf | 7.3.1 | BSD-3-Clause | Reading PDF sources and the user's PDFs | Several 2026 CVEs are resource exhaustion on crafted PDFs, fixed by 7.1.1; pinned `>=7.3.1` and capped at 25 pages per file |

Already in the venv but missing from `requirements.txt`, now listed: pandas,
xlsxwriter, matplotlib, python-docx.

### Rejected or deferred

| Name | Verdict | Reason |
|---|---|---|
| Anthropic document skills (docx, xlsx, pptx, pdf in `anthropics/skills`) | Reject (reference only) | Source-available / proprietary licence per skill, and described as unmaintained snapshots. JARVIS already has doc_studio, slides and creator; the new skills were written from scratch |
| Anthropic example skills (Apache-2.0) | Not needed | No gap they fill that the new skills do not |
| blender-mcp (ahujasid) | Reject | CVE-2026-10661 and CVE-2026-10662 (injection, request forgery) on code up to a recent commit; an arbitrary-code tool by design; no auth on the local socket; telemetry terms grant the maintainer rights to prompts and screenshots when on; Blender is not installed. JARVIS keeps its own `blender_control` and `model_3d` |
| @playwright/mcp (Microsoft) | Reject | CVE-2025-9611 (fixed in 0.0.40) plus an unpatched SSRF report from May 2026; JARVIS already drives Playwright through `browser_control` |
| mcp-server-fetch (official, MIT) | Reject | Last release April 2025; no private-address guard. The research pipeline fetches with an SSRF guard instead |
| markitdown (Microsoft, MIT) 0.1.10 | Defer | Useful document-to-Markdown converter, but `[pdf,docx,pptx,xlsx]` pulls about ten packages and upgrades Pillow 12 -> 13, which JARVIS uses everywhere. The research pipeline reads PDF, Word, PowerPoint, Excel and Markdown with libraries already installed. Revisit with a Pillow 13 test pass |
| Remotion and other Node video frameworks | Not needed | ffmpeg (already installed) does the edit; Remotion adds a Node project and a company licence above three employees |
| OpenSCAD / FreeCAD | Already handled | `model_3d` installs them only after the user confirms |

### Sources checked (2026-12-09)

- anthropics/skills licence split: https://deepwiki.com/anthropics/skills, https://mcpservers.org/agent-skills/anthropic/docx
- trafilatura licence and release: https://pypi.org/project/trafilatura, https://pepy.tech/project/trafilatura
- pypdf advisories: https://security-tracker.debian.org/tracker/source-package/pypdf
- blender-mcp: https://nvd.nist.gov/vuln/detail/CVE-2026-10661, https://nvd.nist.gov/vuln/detail/CVE-2026-10662, https://raw.githubusercontent.com/ahujasid/blender-mcp/master/TERMS_AND_CONDITIONS.md
- @playwright/mcp: https://nvd.nist.gov/vuln/detail/CVE-2025-9611, https://seclists.org/fulldisclosure/2026/May/22
- mcp-server-fetch: https://pypi.org/project/mcp-server-fetch
- markitdown: https://github.com/microsoft/markitdown, plus a local `pip install --dry-run --report` for its dependency set

## 2026-12-15: the Jarvis research folder (repositories, models, speed, HUD)

Source: the owner's "Jarvis research folder" doc and the eleven docs it links.
The notes assume a Flask + Electron + Ollama build; this one is PyQt6 +
Gemini Live + LM Studio/MLX, so some advice does not apply as written.

### Installed

| Name | Version | Licence | Why | Checks |
|---|---|---|---|---|
| pywebrtc-audio | 0.2.0 | Apache-2.0 | Echo cancelling: interrupt JARVIS through speakers, not only headphones | One wheel, needs only numpy. Young project (26 stars), so it is pinned and optional. Simulated rooms (6: 60-260 ms delay, with and without speaker distortion): his own voice leaked in 0 of 277 blocks, an interruption was heard after 96 ms. Not yet tried on the real speakers |
| pyobjc-framework-Vision, -CoreML | 12.2.2 | MIT | Apple's offline text recogniser | Held at 12.2.2: 13.1 would pull every pyobjc package up with it. 165 ms for a Retina window once warm, 2.8 s the first time |

### Adopted as ideas, written here

| From the notes | In JARVIS |
|---|---|
| Keep readers apart from doers, with a check in code | `core/turn_guard.py`: irreversible calls right after reading outside content go to the on-screen confirmation; locks, doors and alarms always do |
| Per-stage timing | `core/turn_timing.py`: your last word to his first, split into model and speaker; on the SYSTEMS page and in `system_status` |
| Silent microphone after a USB drop | `main._listen_audio` reopens a stream that sends exact zeros for 10 s |
| Stop loading things twice, run background work in quiet moments | `core/background.py`; the 4B router loads on first use |
| Respect Reduce Motion, nothing endless | Boot screen, orb and hub |
| First skills: morning brief, email triage | `skills/morning-brief`, `skills/email-triage` |

### Rejected or deferred

| Name | Verdict | Reason |
|---|---|---|
| livekit-wakeword 2.1.4 + hey_jarvis.onnx (Apache-2.0) | Tried, removed | Caught 25 of 56 calls from 28 synthetic voices at its default threshold; the Whisper model already installed caught 54 with no false wakes in 112. Real voices may suit it better |
| Peekaboo (MIT) | Not needed | `screen_agent`, `computer_control` and now offline reading cover it; a second app would need its own Screen Recording and Accessibility grants |
| iMCP (MIT) | Not needed | Calendar, reminders, contacts, messages, maps and weather are already native here. It also fixed two approval-bypass advisories recently (GHSA-pfc6-qp66-c2ff, GHSA-q4pc-f59f-9xmw): use 1.8.2 or later if it is ever added |
| spotify-mcp-server (MIT) | Not needed | spotipy is already installed |
| Windows-MCP, winremote-mcp (MIT) | Deferred | Needs setting up on the Windows PC |
| python-broadlink (MIT), SmartIR (MIT), ha-mcp (MIT) | Deferred | The hardware is not bought yet |
| python-kasa | Deferred | Same, and it is GPL-3.0-or-later (the notes had this as unclear): call it as a separate program, do not import it |
| smart-turn (BSD-2) | Not applicable yet | Gemini Live decides when you have finished; this would mean taking turn-taking away from it |
| catap, macloop (MIT) | Deferred | Only for cancelling film audio. catap pulls pyobjc 13; macloop is alpha |
| speechbrain (Apache-2.0) | Not needed | The voice lock already checks who is speaking (sherpa-onnx); this adds PyTorch |
| parakeet-mlx (Apache-2.0) | Deferred | Local speech-to-text is only the offline path here, and it takes 0.5 s already. Worth it if JARVIS goes local-first |
| kokoro-mlx | Cannot install | No build for Python 3.14 |
| Qwen3.5, Gemma 4, Qwen3 embedder and reranker | Not tested | Several GB each on a Mac that was already using 9-11 GB of swap; the trained router has its own benchmark (`brain/bench.py`) to beat first |
| Ollama settings (keep-alive, q8_0, loaded models) | Not applicable | Ollama is not the runtime here |
| sqlite-vec, Mem0, Letta | Not needed | Memory, journal and semantic index exist |
| Phoenix (ELv2), promptfoo (MIT) | Deferred | Timing and the tool log cover today's need without another server or a Node project |
| ntfy (Apache-2.0) | Not needed | The phone app and iMessage already reach the phone |
| screenpipe | Reject | Source-available licence, 5-20% CPU all day |
| skills-ref 0.1.1 (Apache-2.0) | Reference only | Run against `skills/`: it refuses `version` and bracketed tool lists, which our loader allows on purpose |
| Arwes, ElevenLabs UI, uPlot, electron-liquid-glass, Electron settings | Not applicable | There is no Electron or React here |

## 2026-12-16: build123d, asked for by the owner

| Name | Version | Licence | Why | Checks |
|---|---|---|---|---|
| build123d | 0.14.0 | Apache-2.0 | Precise, parametric 3D models (STEP and STL) from a short script, for `model_3d` and Sketch Lab's 3D view | Dry run: 34 new packages (cadquery-ocp-novtk 8.0.1 is the OpenCascade kernel, 226 MB; also scipy, ipython, ezdxf, lib3mf), no installed package changed, `pip check` clean. First import 65 s (macOS checking the new libraries), then 1.6 s and 380 MB, so it never loads inside JARVIS: `core/cad.py` runs it in a separate process under `sandbox-exec` (no network, writes only to its own temporary folder, no API keys in its environment) and stops it after two idle minutes. The scripts come from a language model, so an AST check allows only `build123d` and `math`, no names starting with `_`, no `open`/`exec`/`eval`/`getattr`, and none of build123d's own import or export calls; tests try each of those, and a file write, a network connection and an environment read through the sandbox itself |

Also fetched: 37 more Lucide icons (ISC), the same lucide-static 0.468.0 release as the icons already in `orb3d/icons/lucide`, from jsDelivr; each checked for scripts or links before use.
