# Pipelines

**Added:** 2026-12-09 · **Code:** `core/pipelines/`, `plugins/pipelines.py` · **Tests:** `tests/test_pipelines.py`

Multi-stage workflows that turn one ask into finished, checked files. They sit
between a single tool call (`creator`, `make_diagram`, `web_search`) and the
agent team (`agent_team`), and the agent team can call them too.

## Routing: simple stays simple

`core.pipelines.route(text)` (and the voice tool `pipeline action=route`) is a
keyword router with **no model call**. It returns `{kind, target, reason}`:

| Ask | Route |
|---|---|
| A fact or a quick comparison | `web_search` / answer |
| One picture, deck, diagram, document, 3D model | that one tool |
| Research written up with sources | `research_report` |
| A data file or pasted table to a spreadsheet or chart | `data_to_chart` |
| Options or variants of a picture | `brief_to_image` |
| A new video | `brief_to_video` (watching an existing one goes to `video_watch`) |
| Three or more deliverables, or "get the team on it" | `agent_team` |

The tool refuses to start a pipeline for an ask the router sends elsewhere.
20 labelled asks route correctly in the tests.

## The four pipelines

| Pipeline | Stages | Outputs | Model calls |
|---|---|---|---|
| `research_report` | read files (optional) · plan · gather · write · verify · publish | `report.md` with a Sources list, `report.html` (doc_studio theme), `report.docx`, `report.pdf` when the GUI is running, `sources.json` | 2 |
| `data_to_chart` | load · clean · chart spec · workbook · png | `workbook.xlsx` (Data table, Summary with live formulas, native Chart, Notes), `chart.png`, `data.csv` | 0 with data given, 1 when extracting from the web |
| `brief_to_image` | art direction · generate · contact sheet | `image-N.png`, `contact-sheet.png`, `prompt.txt` | 1 text + 1 image per variant |
| `brief_to_video` | storyboard · keyframes · narration · render | `video.mp4` (1080p H.264 + AAC + caption track), `captions.srt`, `shot-N.png`, `storyboard.json` | 1 text + 1 image per shot |

Every run writes to `~/Documents/JARVIS/Pipelines/<time> <pipeline> - <ask>/`
(override with `JARVIS_PIPELINE_OUT`) and keeps `run.json` up to date after
every stage.

### research_report

- Up to 4 searches (ddgs), pages read in parallel, PDFs through pypdf
  (25-page cap), HTML through trafilatura with a BeautifulSoup fallback.
- Sources are ranked user file > primary (.gov/.edu/.int) > reference
  (journals, wires, encyclopaedias) > .org > commercial, and the tier is
  shown in the prompt and in the Sources list.
- Fetching is http(s) only, public addresses only (checked on every redirect),
  9 s timeout, 3 MB cap. Page text goes to the model inside delimiters as
  data; delimiter look-alikes in the page are neutralised.
- The model may only cite numbered sources. Citations to numbers that do not
  exist are deleted and counted. No readable source means no report.
- `files=` takes the user's own PDF, Word, PowerPoint, Excel, Markdown, text
  or HTML files as sources; `web=false` uses only those.

### data_to_chart

- Input: `path` (csv, tsv, xlsx, json), `table` (CSV, TSV or Markdown table),
  or neither. With neither, the model extracts rows from web pages and every
  row must name its page; rows without a valid source are dropped. That run is
  always "degraded" and the workbook's Notes sheet says the data is
  model-extracted.
- Cleaning handles thousands separators, currency, `%`, `k/m/b`, empty rows
  and columns; whole-number floats become integers (so years stay `2024`).
- The chart is chosen by rule: time on x gives a line chart, categories give
  a bar chart (horizontal past 12), pie only on request with one series. A
  second series 20x larger or smaller goes on a right-hand axis in both the
  Excel chart and the PNG.

### brief_to_image

A short brief becomes one 60-110 word production prompt; a prompt of 35+
words is used as written. Variants ask for different compositions. Partial
failures make the run degraded; total failure claims nothing.

### brief_to_video

Storyboard of 2-6 shots, a generated keyframe per shot (cropped to
1920x1080), narration with macOS `say` (offline), a push-in or pull-out per
shot with fades, then concat, narration mux and a soft caption track. When
an image cannot be generated (quota), that shot becomes a typographic title
card of its line and the run is degraded with the reason. ffprobe must find
video and audio streams with a real duration.

## Honesty rules (enforced by `engine.py`)

- An artefact is recorded only if the file exists, is non-empty and passes
  its check: an image opens and verifies, a video or audio file has the right
  streams and a duration, a workbook is a valid zip with its sheets and
  chart XML, a Word file has `word/document.xml`, text is not empty.
- A stage is `done` only if its block finished; `degraded` if it fell back,
  with the reason in `note` and in the run's `warnings`; `failed` if it raised.
- A run with no verified artefact is never `done`.
- The voice tool reports only from `run.json`, so JARVIS cannot claim more
  than the pipeline verified.
- Model calls are capped at 120 s (180 s for images) so a stalled request
  fails the stage instead of hanging the run.

## Agent team

`agent_team` can now assign four more products, each run through the
matching pipeline inside the mission folder:

| Product | Pipeline |
|---|---|
| `brief` | `research_report` (a cited brief; `notes` stays the quick option) |
| `sheet` | `data_to_chart` (uses a teammate's Markdown table when there is one) |
| `images` | `brief_to_image` (2 variants) |
| `video` | `brief_to_video` (4 shots) |

The agent keeps only the verified files, its summary carries the pipeline's
caveats for the reviewer, and a failed pipeline fails the agent.

## Network note: broken IPv6 on this Mac

Measured 2026-12-09: the Mac has an IPv6 default route that carries no
traffic. curl falls back quickly; Python does not, so every new connection
waited out its timeout on the IPv6 address and Gemini calls took minutes.
`core/pipelines/net.py` probes IPv6 once (1.5 s) and, only if it is broken,
makes `getaddrinfo` list IPv4 addresses first. IPv6 stays in the list. It
runs when a pipeline starts, and because it is process-wide it also speeds
up JARVIS's other calls once a pipeline has run. A permanent fix belongs at
startup in `main.py` or in the network settings.

## Running by hand

```bash
./venv/bin/python -c "from core import pipelines; r = pipelines.run('data_to_chart', 'sales by region', path='sales.csv'); print(r.status, r.dir)"
```

```bash
./venv/bin/python -m pytest tests/test_pipelines.py -q
```

## Measured runs (2026-12-09, this Mac)

| Run | Result | Time |
|---|---|---|
| `research_report` "heat pumps below -15C" (live web + Gemini) | done: 4 sources, 17 citations to 3 of them, md + html + docx | 65 s (gather 55 s) |
| `data_to_chart` inline 4-row table | done: workbook with 4 sheets and 1 native chart, PNG with right-hand axis | under 1 s |
| `brief_to_video` "why the sky is blue" (3 shots, live) | degraded: image quota used up, 3 title cards, 17.5 s MP4 with narration and captions | 29 s |
| `brief_to_image` | covered by tests with a fake image model; live run blocked by the daily image quota | n/a |
