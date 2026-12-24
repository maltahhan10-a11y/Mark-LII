"""Route a request to the cheapest thing that does it well.

    direct    one existing tool call (web_search, creator, make_diagram...)
    pipeline  a multi-stage pipeline from core.pipelines
    team      the agent team, for several deliverables in one ask

Deterministic keyword rules, no model call: routing must cost nothing, so a
simple ask ("draw a cat", "what's the capital of Peru") stays one tool call.
A pipeline is chosen only when the ask needs its extra stages (sources,
citations, data + chart, several art-directed variants, a narrated video).
"""
from __future__ import annotations

import re

_W = lambda *ws: re.compile(r"\b(?:" + "|".join(ws) + r")\b", re.I)  # noqa: E731

DELIVERABLES = {
    "report": _W(r"report", r"brief", r"write[- ]?up", r"white ?paper", r"literature review", r"memo"),
    "deck": _W(r"deck", r"slides?", r"presentation", r"pitch"),
    "diagram": _W(r"diagram", r"flow ?chart", r"mind ?map", r"timeline", r"gantt", r"architecture chart"),
    "sheet": _W(r"spreadsheet", r"excel", r"xlsx", r"workbook", r"csv", r"table of"),
    "chart": _W(r"chart", r"graph", r"plot", r"visuali[sz]e (?:the |this |my )?data"),
    "video": _W(r"video", r"clip", r"explainer", r"trailer", r"reel", r"short film", r"animation"),
    "image": _W(r"image", r"picture", r"photo", r"poster", r"illustration", r"artwork", r"render", r"draw",
                r"logo", r"wallpaper", r"concept art"),
    "model3d": _W(r"3d model", r"stl", r"obj file", r"cad", r"3d print"),
    "doc": _W(r"document", r"pdf", r"word doc", r"docx", r"essay", r"letter", r"resume", r"cv", r"invoice"),
}
RESEARCH = _W(r"research", r"sources?", r"cite[ds]?", r"citations?", r"references", r"literature", r"evidence",
              r"compare", r"comparison", r"state of", r"landscape", r"deep dive", r"investigate", r"fact[- ]check")
WATCH = _W(r"watch", r"youtube", r"summari[sz]e (?:this|the|that) video", r"transcript")
VARIANTS = _W(r"variants?", r"variations?", r"options", r"versions", r"concepts", r"several", r"a few", r"\d+ (?:images|pictures|logos|posters)",
              r"art[- ]directed", r"moodboard")
DATA_IN = re.compile(r"(?:\.csv|\.xlsx|\.tsv|\.json)\b|\|.*\|.*\||\bmy data\b|\bthis data\b|\bthe data\b|\bnumbers\b|"
                     r"\bfigures\b|\bstatistics\b|\bstats\b|\bby (?:year|month|country|region|quarter)\b", re.I)
TEAM = _W(r"team", r"agents", r"launch kit", r"everything for", r"full package")

DIRECT_TOOL = {"deck": "make_presentation", "diagram": "make_diagram", "model3d": "model_3d", "doc": "doc_studio",
               "image": "creator(action=image)", "sheet": "creator(kind=xlsx)", "report": "doc_studio"}


def found(text: str) -> list[str]:
    return [k for k, rx in DELIVERABLES.items() if rx.search(text)]


def route(text: str) -> dict:
    t = " ".join(str(text or "").split())
    kinds = found(t)
    # a chart is part of the data pipeline, not a separate deliverable
    distinct = set(kinds) - ({"chart"} if "sheet" in kinds else set())
    if "video" in kinds and WATCH.search(t):
        return {"kind": "direct", "target": "video_watch", "reason": "understanding an existing video"}
    if len(distinct - {"image"}) >= 3 or (TEAM.search(t) and len(distinct) >= 2):
        return {"kind": "team", "target": "agent_team", "reason": f"several deliverables: {', '.join(sorted(distinct))}"}
    if "video" in kinds:
        return {"kind": "pipeline", "target": "brief_to_video", "reason": "a new narrated video needs storyboard, "
                "frames, voice and an edit"}
    if ("chart" in kinds or "sheet" in kinds) and (DATA_IN.search(t) or "chart" in kinds):
        return {"kind": "pipeline", "target": "data_to_chart", "reason": "data needs cleaning, a workbook and a chart"}
    if RESEARCH.search(t) and ("report" in kinds or "doc" in kinds or not kinds):
        if "report" in kinds or "doc" in kinds or re.search(r"\bwith (?:sources|citations)\b|\bcited\b", t, re.I):
            return {"kind": "pipeline", "target": "research_report", "reason": "a sourced, cited write-up"}
        return {"kind": "direct", "target": "web_search", "reason": "a question, not a document"}
    if "image" in kinds and VARIANTS.search(t):
        return {"kind": "pipeline", "target": "brief_to_image", "reason": "several art-directed variants"}
    if len(distinct) == 2 and "image" not in distinct:
        return {"kind": "team", "target": "agent_team", "reason": f"two deliverables: {', '.join(sorted(distinct))}"}
    for k in ("deck", "diagram", "model3d", "doc", "report", "sheet", "image"):
        if k in kinds:
            return {"kind": "direct", "target": DIRECT_TOOL[k], "reason": f"one {k}, one tool call"}
    return {"kind": "direct", "target": "answer", "reason": "no deliverable: just answer"}
