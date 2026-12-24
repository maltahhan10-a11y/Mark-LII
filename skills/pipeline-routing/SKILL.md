---
name: pipeline-routing
description: Decides how much machinery a making request needs - answer directly, one tool call, a multi-stage pipeline, or the agent team - and how to report results honestly. Use whenever a request asks JARVIS to make, research, chart, design or film something and the right tool is not obvious.
version: 1.0.0
license: MIT
allowed-tools: [pipeline, agent_team]
---

# Routing making requests

`pipeline action=route request=<ask>` returns `{kind, target, reason}` with
no model call. Follow it unless the user said otherwise.

| Ask | Route |
|---|---|
| A fact, a definition, a quick comparison | answer / `web_search` |
| One picture | `creator` (image) |
| Options / variants / concepts of a picture | `pipeline` brief_to_image |
| One deck / diagram / document / 3D model | `make_presentation` / `make_diagram` / `doc_studio` / `model_3d` |
| Research written up with sources | `pipeline` research_report |
| Data (file, pasted table) to spreadsheet / chart | `pipeline` data_to_chart |
| A new video | `pipeline` brief_to_video |
| Understanding an existing video | `video_watch` |
| Three or more deliverables, or "get the team on it" | `agent_team` |

## Rules

- Simple stays simple: never start a pipeline for something one tool call
  does. Speed matters more than ceremony.
- One pipeline at a time. Long runs work in the background: say it started,
  then let the completion report speak. Use `action=status` when asked.
- Report from the run manifest only: status, files, caveats. "degraded"
  means it worked with a named compromise; "failed" means nothing usable.
- Never say a file exists, a source was read, or a chart shows a trend
  unless the run says so.
