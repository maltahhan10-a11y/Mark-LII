"""JARVIS pipelines: multi-stage workflows that make real, verified files.

    from core import pipelines
    pipelines.route("research solid-state batteries and write a cited report")
    run = pipelines.run("research_report", "solid-state batteries in 2026")
    run.status, run.artefacts            # derived from checked files, never asserted

Each pipeline lives in its own module; this file is only the registry and the
background runner. See docs/operations/PIPELINES.md.
"""
from __future__ import annotations

import threading
from typing import Callable, Optional

from core.pipelines import engine
from core.pipelines.router import route  # noqa: F401  (public API)


def _research(run, **kw):
    from core.pipelines import research
    return research.pipeline(run, **kw)


def _data(run, **kw):
    from core.pipelines import data
    return data.pipeline(run, **kw)


def _image(run, **kw):
    from core.pipelines import media
    return media.image_pipeline(run, **kw)


def _video(run, **kw):
    from core.pipelines import media
    return media.video_pipeline(run, **kw)


PIPELINES: dict[str, dict] = {
    "research_report": {"fn": _research, "inputs": ("theme", "max_sources", "files", "web"),
                        "about": "question -> 2-4 searches -> read up to 8 sources -> cited brief (citations checked) "
                                 "-> Markdown + designed HTML + Word (+ PDF with the GUI up)",
                        "calls": "2 model calls"},
    "data_to_chart": {"fn": _data, "inputs": ("path", "table", "chart", "title"),
                      "about": "CSV/Excel/JSON/inline table (or web-extracted, flagged) -> clean -> Excel with a table, "
                               "live formulas and a native chart -> PNG chart",
                      "calls": "0 model calls with data given; 1 when extracting from the web"},
    "brief_to_image": {"fn": _image, "inputs": ("variants", "refine"),
                       "about": "brief -> art-directed prompt -> 1-4 images -> contact sheet",
                       "calls": "1 text call + 1 image call per variant"},
    "brief_to_video": {"fn": _video, "inputs": ("shots", "seconds", "voice", "narrate"),
                       "about": "brief -> storyboard -> keyframe per shot -> offline narration -> ffmpeg edit with "
                                "push-ins, captions track -> verified MP4",
                       "calls": "1 text call + 1 image call per shot"},
}

_ACTIVE: dict[str, engine.Run] = {}
_LOCK = threading.Lock()


def _net() -> None:
    try:
        from core.pipelines import net
        net.ensure()
    except Exception:
        pass


def run(pipeline: str, request: str, on_progress: Optional[Callable[[dict], None]] = None, out_root=None,
        **inputs) -> engine.Run:
    """Run a pipeline to completion on this thread."""
    spec = PIPELINES.get(pipeline)
    if spec is None:
        raise KeyError(f"unknown pipeline {pipeline!r}; have {', '.join(PIPELINES)}")
    _net()
    return engine.execute(pipeline, spec["fn"], request, out_root=out_root, on_progress=on_progress, **inputs)


def start(pipeline: str, request: str, on_done: Optional[Callable[[engine.Run], None]] = None,
          on_progress: Optional[Callable[[dict], None]] = None, **inputs) -> engine.Run:
    """Start a pipeline on a daemon thread; returns the live Run at once."""
    spec = PIPELINES.get(pipeline)
    if spec is None:
        raise KeyError(f"unknown pipeline {pipeline!r}")
    _net()
    r = engine.Run(pipeline, request, on_progress=on_progress)
    with _LOCK:
        _ACTIVE[pipeline] = r

    def work():
        engine.execute(pipeline, spec["fn"], request, run=r, **inputs)
        if on_done:
            try:
                on_done(r)
            except Exception:
                pass
    threading.Thread(target=work, name=f"pipeline-{pipeline}", daemon=True).start()
    return r


def active() -> list[engine.Run]:
    with _LOCK:
        return [r for r in _ACTIVE.values() if r.status in (engine.QUEUED, engine.RUNNING)]


def cancel_all() -> int:
    n = 0
    for r in active():
        r.cancel()
        n += 1
    return n
