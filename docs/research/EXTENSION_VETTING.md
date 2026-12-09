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
