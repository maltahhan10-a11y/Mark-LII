"""Pipelines as a voice tool: route an ask, run a multi-stage pipeline in the
background, report what was really made.

The model calls `pipeline` with action='route' when unsure whether an ask
needs a pipeline at all (simple asks go straight to their one tool), and
action='run' for research reports, data -> spreadsheet -> chart, art-directed
image sets and narrated videos. Status is read from the run's manifest on
disk, so JARVIS can only ever repeat what the pipeline verified.
"""
from __future__ import annotations

import json
from pathlib import Path

PLUGIN = {
    "name": "pipeline",
    "description": (
        "Multi-stage MAKING pipelines that produce verified files: pipeline='research_report' (researched, CITED "
        "brief from real web sources -> Markdown + designed HTML + Word/PDF), 'data_to_chart' (a CSV/Excel/JSON file "
        "or pasted table -> clean Excel workbook with formulas and a native chart + PNG chart), 'brief_to_image' "
        "(art-directed prompt + several image variants + contact sheet), 'brief_to_video' (storyboard -> keyframes "
        "-> narration -> edited MP4 with captions). action='run' with pipeline + request (+ path/table for data, "
        "variants, shots); 'status' for progress of the current/last run; 'stop'; 'list' recent runs; 'open' the "
        "last run's folder; 'route' with request to decide if an ask needs a pipeline at all. Do NOT use for "
        "simple asks: one picture -> creator, a quick fact -> web_search, one deck -> make_presentation, several "
        "deliverables at once -> agent_team."),
    "parameters": {"type": "OBJECT", "properties": {
        "action": {"type": "STRING", "description": "run | status | stop | list | open | route"},
        "pipeline": {"type": "STRING", "description": "research_report | data_to_chart | brief_to_image | brief_to_video"},
        "request": {"type": "STRING", "description": "what the user wants, in their words, with every detail"},
        "path": {"type": "STRING", "description": "data file for data_to_chart (csv/xlsx/json)"},
        "table": {"type": "STRING", "description": "pasted table text for data_to_chart"},
        "chart": {"type": "STRING", "description": "bar | line | pie | scatter (optional)"},
        "variants": {"type": "INTEGER", "description": "images to make, 1-4 (brief_to_image)"},
        "shots": {"type": "INTEGER", "description": "shots in the video, 2-6 (brief_to_video)"},
        "theme": {"type": "STRING", "description": "report theme: paper | mono | nebula | carbon ..."},
        "files": {"type": "STRING", "description": "research_report: comma-separated paths of the user's own "
                  "documents (pdf, docx, pptx, xlsx, md, txt) to use as sources"},
        "web": {"type": "BOOLEAN", "description": "research_report: false = use only the given files"},
    }, "required": ["action"]},
}

_CTX = None
_LAST: dict = {}


def start(ctx):
    global _CTX
    _CTX = ctx


def stop(ctx):
    from core import pipelines
    pipelines.cancel_all()


def _tell(player, text: str) -> None:
    if _CTX is not None:
        _CTX.say(f"Tell the user briefly: {text}")
    elif player is not None:
        try:
            player.write_log(f"JARVIS: {text}")
        except Exception:
            pass


def _pretty(p: str) -> str:
    try:
        return "~/" + str(Path(p).resolve().relative_to(Path.home()))
    except Exception:
        return p


def describe(d: dict) -> str:
    """One honest sentence from a manifest: status, stages, warnings, files."""
    stages = ", ".join(f"{s['name']} {s['status']}" for s in d.get("stages", []))
    files = [a for a in d.get("artefacts", []) if a["kind"] not in ("json", "text", "csv")]
    out = f"{d['pipeline']} is {d['status']}" + (f" ({stages})" if stages else "")
    if d.get("status") in ("done", "degraded"):
        out += f". {d.get('summary', '')} Files in {_pretty(d['dir'])}: " + ", ".join(a["label"] for a in files)
    if d.get("warnings"):
        out += ". Caveats: " + "; ".join(d["warnings"])[:400]
    if d.get("error"):
        out += f". Error: {d['error'][:200]}"
    return out


def run(parameters, player=None, session_memory=None):
    from core import pipelines
    from core.pipelines import engine
    p = parameters or {}
    action = str(p.get("action") or "run").lower()
    try:
        if action == "route":
            r = pipelines.route(p.get("request") or "")
            return json.dumps(r)
        if action == "list":
            runs = engine.latest_runs(5)
            return "\n".join(describe(d) for d in runs) or "No pipeline runs yet."
        if action == "status":
            live = pipelines.active()
            if live:
                return describe(live[-1].to_dict())
            runs = engine.latest_runs(1)
            return describe(runs[0]) if runs else "No pipeline has run yet."
        if action == "stop":
            n = pipelines.cancel_all()
            return f"Stopping {n} pipeline(s) at the next stage boundary." if n else "Nothing is running."
        if action == "open":
            runs = engine.latest_runs(1)
            if not runs:
                return "No pipeline runs yet."
            import subprocess
            subprocess.Popen(["open", runs[0]["dir"]])
            return f"Opened {_pretty(runs[0]['dir'])}."
        name = str(p.get("pipeline") or "").strip()
        request = str(p.get("request") or "").strip()
        if not request:
            return "Tell me what to make."
        if name not in pipelines.PIPELINES:
            r = pipelines.route(request)
            if r["kind"] != "pipeline":
                return (f"This doesn't need a pipeline: use {r['target']} ({r['reason']}).")
            name = r["target"]
        if pipelines.active():
            return "A pipeline is already running; ask for its status or stop it first."
        allowed = pipelines.PIPELINES[name]["inputs"]
        inputs = {k: p[k] for k in allowed if p.get(k) not in (None, "")}
        if name == "research_report" and isinstance(inputs.get("files"), str):
            for f in [x.strip() for x in inputs["files"].split(",") if x.strip()]:
                if not Path(f).expanduser().exists():
                    return f"I can't find {f}; give me the full path."

        def done(r):
            d = r.to_dict()
            _LAST.update(d)
            if d["status"] in ("done", "degraded"):
                try:
                    import subprocess
                    subprocess.Popen(["open", d["dir"]])
                except Exception:
                    pass
            _tell(player, describe(d))
        r = pipelines.start(name, request, on_done=done, **inputs)
        return (f"Started the {name.replace('_', ' ')} pipeline ({pipelines.PIPELINES[name]['calls']}). I'll report "
                f"when its files are verified; ask for status any time. Working folder: {_pretty(str(r.dir))}.")
    except Exception as exc:
        return f"The pipeline tool failed: {exc}"
