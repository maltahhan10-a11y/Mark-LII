"""The agent team: JARVIS as the boss of a crew of specialist agents.

"Build me a launch kit for my app: research competitors, a pitch deck, an
architecture diagram, a landing page and a 3D model of the logo."

JARVIS plans the mission -- which agents, what each one makes, who waits on
whom -- then runs them in parallel (three at a time), handing each one the
work of the agents it depends on:

    researcher  searches the web and writes sourced notes
    analyst     reasons through a problem and writes it up
    writer      documents (doc_studio: PDF, Word...) or a Markdown report
    designer    slide decks (make_presentation), diagrams (make_diagram)
    coder       writes a small codebase into the mission folder (never runs it)
    builder     3D models (model_3d)
    reviewer    checks the others' work; JARVIS sends at most two back once

Everything lands in ~/Documents/JARVIS/Missions/<mission>/ with a REPORT.md.
A mission-control HUD shows the team live (and on the Holo Desk). Budget: one
planning call, one to three per agent, one review, one report -- a mission
of five agents is roughly a dozen model calls.
"""
import json
import math
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED
from datetime import datetime
from pathlib import Path

from core import crew
from PyQt6.QtCore import QPointF, QRectF, Qt, QTimer
from PyQt6.QtGui import QColor, QPainter, QPainterPath, QPen, QRadialGradient
from PyQt6.QtWidgets import QApplication, QWidget

try:
    from plugins import _studio as S
except ImportError:
    import importlib.util as _u
    _s = _u.spec_from_file_location("plugins._studio", Path(__file__).with_name("_studio.py"))
    S = _u.module_from_spec(_s); _s.loader.exec_module(S)

PRODUCES = ("notes", "analysis", "doc", "report", "slides", "diagram", "code", "model", "review",
            "brief", "sheet", "images", "video")
PIPELINE_FOR = {"brief": "research_report", "sheet": "data_to_chart", "images": "brief_to_image",
                "video": "brief_to_video"}
NAMES = ("ATLAS", "NOVA", "ORION", "VEGA", "LYRA", "TITAN", "ECHO")
MAX_AGENTS, PARALLEL, AGENT_TIMEOUT = 6, 4, 300
THEMES = ("nebula", "aurora", "sunset", "carbon", "jarvis", "paper", "mono")
CARD = """What each agent can make (pick the cheapest that does the job):
  notes     web research -> sourced Markdown notes (give 2-3 'queries')
  analysis  reasoning on known facts -> Markdown, no web
  report    a Markdown write-up                doc   a designed document (format pdf | docx)
  slides    an animated deck + PowerPoint     diagram  a flowchart / mind map / timeline / ER / Gantt image
  code      a small codebase (files + README; never executed)   model  a 3D model (.stl/.obj)
  review    checks the others against their done_when
  brief     a CITED research brief from real web pages (citations checked) -- better than notes for a deliverable
  sheet     an Excel workbook + chart from data (a Markdown table from an earlier agent, or web figures)
  images    1-4 art-directed images + contact sheet (uses image quota)
  video     a short narrated MP4 with captions (slow: only when a video was asked for)"""

PLUGIN = {
    "name": "agent_team",
    "description": (
        "Run a TEAM of specialist agents under your command for big multi-part jobs (research + documents + slides + "
        "diagrams + code + 3D models together): action='start' with goal; 'status' for progress; 'stop' to cancel; "
        "'open' to open the last mission's folder. Use when the user asks for several deliverables at once, or says "
        "'get your agents / team on it'. For a single deck, document, diagram or model call that tool directly."),
    "parameters": {"type": "OBJECT", "properties": {
        "action": {"type": "STRING", "description": "start | status | stop | open"},
        "goal": {"type": "STRING", "description": "the mission, in the user's words, with any details"},
    }},
}
M: dict = {}                                    # the current / last mission
_CTX = None


def _plugin(name: str):
    mod = sys.modules.get(f"plugins.{name}")
    if mod is None:
        import importlib.util as u
        s = u.spec_from_file_location(f"plugins.{name}", Path(__file__).with_name(f"{name}.py"))
        mod = u.module_from_spec(s); sys.modules[s.name] = mod; s.loader.exec_module(mod)
    return mod


def _push_mission(ctx) -> None:
    """Push the current mission to the Command Center view, if one exists.

    Runs on the GUI thread via ctx.gui so the QWidget is touched safely.
    """
    try:
        win = getattr(getattr(ctx, "win", None), "_command_view", None)
        if win is not None and M.get("agents"):
            win.set_mission({
                "title": M.get("title", ""),
                "theme": M.get("theme", "jarvis"),
                "agents": M.get("agents", []),
            })
    except Exception:
        pass


# ── the boss plans ─────────────────────────────────────────────────────────
def plan(goal: str, ask=None) -> dict:
    d = (ask or (lambda pr: S.llm_json(pr, "fast", 4000)))(
        "You are JARVIS, leading a team of AI agents. Plan this mission as JSON only:\n"
        '{"title": "short mission name", "theme": "one of ' + "|".join(THEMES) + '", "agents": [{"id": "a1", "role": '
        '"researcher|analyst|writer|designer|coder|builder|reviewer", "task": "precise, self-contained instructions with '
        f'every detail the agent needs", "produces": "{"|".join(PRODUCES)}", "format": "pdf|docx (doc only)", "queries": '
        '["web searches (notes only)"], "done_when": "1-2 checkable criteria", "depends_on": ["a0"]}]}\n'
        f"{CARD}\nRules: 2-{MAX_AGENTS} agents, as FEW as do the job well; one deliverable each; maximise parallel work -- "
        "only depend on an agent whose output you truly need; research first when facts are needed; finish with one "
        "reviewer when there are 3+ deliverables; no cycles. The theme styles every visual, so they match.\n"
        f"Mission: {goal}")
    agents, seen = [], set()
    for i, a in enumerate((d.get("agents") or [])[:MAX_AGENTS + 1]):
        if not isinstance(a, dict):
            continue
        aid = str(a.get("id") or f"a{i + 1}")
        if aid in seen:
            aid = f"a{i + 1}"
        seen.add(aid)
        prod = a.get("produces") if a.get("produces") in PRODUCES else "report"
        agents.append({"id": aid, "role": str(a.get("role") or "agent"), "task": str(a.get("task") or goal),
                       "produces": prod, "format": str(a.get("format") or ""), "depends_on": [str(x) for x in a.get("depends_on") or []],
                       "name": NAMES[len(agents) % len(NAMES)], "status": "queued", "step": "", "out": [], "summary": "",
                       "queries": [str(q) for q in a.get("queries") or []][:3], "done_when": str(a.get("done_when") or "")})
    ids = {a["id"] for a in agents}
    for a in agents:                                           # drop unknown / later links: always a DAG
        order = [x["id"] for x in agents]
        a["depends_on"] = [x for x in a["depends_on"] if x in ids and order.index(x) < order.index(a["id"])]
    if not agents:
        raise ValueError("the plan had no agents")
    theme = d.get("theme") if d.get("theme") in THEMES else "nebula"
    return {"title": str(d.get("title") or goal[:50]), "agents": agents, "theme": theme}


# ── the workers ────────────────────────────────────────────────────────────
def _context(a: dict) -> str:
    deps = [x for x in M["agents"] if x["id"] in a["depends_on"]]
    return "\n\n".join(f"### From {x['name']} ({x['role']}):\n{x['summary'][:6000]}" for x in deps if x["summary"])


def _step(a, text):
    """Cooperative cancellation point between an agent's phases.

    Phase 1 repair: the old watchdog marked a timed-out agent "failed" but
    its worker thread kept running to completion (wasted model calls, files
    written after the mission reported failure). Threads cannot be killed,
    so each phase boundary now checks the mission cancel flag and the
    agent deadline and aborts the work cooperatively.
    """
    if M.get("cancel") is not None and M["cancel"].is_set():
        raise RuntimeError("mission stopped")
    t0 = a.get("t0")
    if t0 is not None and time.time() - t0 > AGENT_TIMEOUT:
        raise TimeoutError("agent deadline exceeded")
    a["step"] = text


def _work(a: dict, folder: Path) -> None:
    ctx_text, task, kind = _context(a), a["task"], a["produces"]
    brief = task + (f"\n\nUse this input from the team:\n{ctx_text}" if ctx_text else "")
    if a.get("feedback"):
        brief += f"\n\nThe reviewer asked for these fixes: {a['feedback']}"
    if a.get("done_when"):
        brief += f"\n\nIt is done when: {a['done_when']}"
    theme = M.get("theme", "nebula")
    if kind == "notes":
        qs = a.get("queries") or [task[:200]]
        _step(a, f"searching the web ×{len(qs)}")
        with ThreadPoolExecutor(max_workers=len(qs)) as ex:            # every query at once
            found = "\n\n".join(f"## Results for: {q}\n{r[:7000]}" for q, r in zip(qs, ex.map(_web, qs)))
        _step(a, "writing notes")
        notes = S.llm_text(f"Write tight research notes in Markdown: key facts and numbers first, then detail; cite as "
                           f"[n] with a Sources list of URLs where given. Task:\n{task}\n\nSearch results:\n{found[:18000]}", "fast", 5000)
        _save(a, folder / f"{a['name']} notes.md", notes)
    elif kind in ("analysis", "report"):
        _step(a, "thinking it through")
        _save(a, folder / f"{a['name']} {'analysis' if kind == 'analysis' else 'report'}.md",
              S.llm_text(f"Write a clear, well-structured Markdown {'analysis' if kind == 'analysis' else 'report'}.\n{brief}", "text", 9000))
    elif kind == "doc":
        ds = _plugin("doc_studio")
        _step(a, "writing the document")
        doc = ds.plan("document", brief, "", "", None)
        _step(a, "designing the layout")
        fmt = a["format"] if a["format"] in ds.FORMATS else "pdf"
        path = ds.build(doc, "document", fmt, theme if theme in ("paper", "mono") else "paper")
        _keep(a, path, ds.to_markdown(doc))
    elif kind == "slides":
        sl = _plugin("slides")
        _step(a, "planning the deck")
        deck = sl.plan(task, ctx_text, 9)
        _step(a, "designing slides")
        res = sl.build(deck, theme, {"html", "pptx"})
        _keep(a, res["html"], json.dumps([{k: s.get(k) for k in ("title", "bullets", "text")} for s in deck["slides"]])[:4000])
        a["out"].append(res["pptx"])
    elif kind == "diagram":
        dg = _plugin("diagrams")
        _step(a, "drawing")
        title, code = dg.write_code(brief, "auto")
        res = dg.make(code, title, theme)
        if res.get("error"):
            _t, code = dg.write_code(brief, "auto", res["error"], code)
            res = dg.make(code, title, theme)
        if res.get("error"):
            raise RuntimeError(res["error"][:120])
        _keep(a, res["png"], f"Diagram '{title}':\n{code}")
    elif kind == "code":
        _step(a, "writing code")
        d = S.llm_json("Write a small, complete, working codebase for this task. JSON only: {\"files\": [{\"path\": "
                       "\"relative/path.ext\", \"content\": \"...\"}], \"how_to_run\": \"...\"}. At most 12 files.\n" + brief,
                       "code", 30000)
        root = folder / f"{a['name']} code"
        written = write_files(root, d.get("files") or [])
        (root / "README.md").write_text(f"# {a['task'][:80]}\n\n## How to run\n{d.get('how_to_run', '')}\n")
        _keep(a, root, "Files: " + ", ".join(written) + f"\nHow to run: {d.get('how_to_run', '')}")
    elif kind == "model":
        c3 = _plugin("cad3d")
        _step(a, "modelling in 3D")
        res = c3.build_builtin(brief[:2000], False)
        _keep(a, res["main"], f"3D model '{res['title']}': {res['note']}")
    elif kind in PIPELINE_FOR:
        _pipeline_work(a, kind, brief, ctx_text, folder, theme)
    elif kind == "review":
        _step(a, "reviewing the team's work")
        others = [x for x in M["agents"] if x["id"] != a["id"] and x["status"] == "done"]
        listing = "\n\n".join(f"[{x['id']}] {x['name']} ({x['produces']}; done when: {x.get('done_when') or 'n/a'}): "
                                f"{x['summary'][:2500]}" for x in others)
        d = S.llm_json("Review this team's work against the mission. JSON only: {\"score\": 0-10, \"notes\": \"what's good, what's "
                       "missing\", \"revise\": [{\"id\": \"a1\", \"fix\": \"specific instruction\"}]} -- revise at most 2, only "
                       f"for real problems.\nMission: {M['goal']}\n\n{listing}", "text", 4000)
        a["review"] = d
        _save(a, folder / f"{a['name']} review.md", f"# Review -- {d.get('score', '?')}/10\n\n{d.get('notes', '')}\n")
    a["status"], a["secs"] = "done", round(time.time() - a.get("t0", time.time()))
    a["step"] = f"done in {a['secs']}s"


def _pipeline_work(a: dict, kind: str, brief: str, ctx_text: str, folder: Path, theme: str) -> None:
    """Hand a deliverable to a core.pipelines pipeline and keep only what it verified."""
    import re as _re
    from core import pipelines
    pid = PIPELINE_FOR[kind]
    _step(a, f"running the {pid.replace('_', ' ')} pipeline")
    kw: dict = {}
    if kind == "sheet":
        m = _re.search(r"(?:^\|.*\|[ \t]*\n){3,}", ctx_text or "", _re.M)     # a Markdown table from a teammate
        if m:
            kw["table"] = m.group(0)
    elif kind == "brief":
        kw["theme"] = theme if theme in ("paper", "mono") else "paper"
    elif kind == "images":
        kw["variants"] = 2
    elif kind == "video":
        kw["shots"] = 4
    r = pipelines.run(pid, brief[:3000], out_root=folder / f"{a['name']} {kind}", **kw)
    if r.status not in ("done", "degraded"):
        raise RuntimeError(f"{pid} {r.status}: {r.error[:160]}")
    files = [Path(x["path"]) for x in r.artefacts if x["kind"] not in ("json", "text", "csv")]
    main = files[0] if files else Path(r.artefacts[0]["path"])
    note = f" Caveats: {'; '.join(r.warnings)}" if r.warnings else ""
    body = ""
    md = r.dir / "report.md"
    if md.exists():
        body = "\n" + md.read_text(encoding="utf-8")[:5000]
    _keep(a, main, f"{pid} {r.status}: {r.summary}{note}{body}")
    a["out"].extend(f for f in files[1:])


def _web(query: str) -> str:
    try:
        from actions import web_search as ws
        return str(ws.web_search({"query": query}))
    except Exception as exc:
        return f"(web search unavailable: {exc})"


def _save(a, path: Path, text: str) -> None:
    path.write_text(text, encoding="utf-8")
    _keep(a, path, text)


def _keep(a, path, summary: str) -> None:
    a["out"].append(Path(path))
    a["summary"] = summary


def write_files(root: Path, files: list) -> list[str]:
    """Write model-written files under root only: no absolute paths, no '..'."""
    root.mkdir(parents=True, exist_ok=True)
    out = []
    for f in files[:12]:
        rel = str((f or {}).get("path") or "").strip().lstrip("/\\")
        if not rel or ".." in Path(rel).parts or rel.startswith("~"):
            continue
        dest = (root / rel).resolve()
        if root.resolve() not in dest.parents:
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(str(f.get("content") or "")[:200_000], encoding="utf-8")
        out.append(rel)
    return out


# ── the run ────────────────────────────────────────────────────────────────
def execute(folder: Path, work=_work, ctx=None) -> None:
    agents, cancel = M["agents"], M["cancel"]
    done = lambda x: x["status"] in ("done", "failed")
    with ThreadPoolExecutor(max_workers=PARALLEL) as ex:
        running = {}
        while not cancel.is_set():
            for a in agents:
                if a["status"] == "queued" and len(running) < PARALLEL and all(
                        done(x) for x in agents if x["id"] in a["depends_on"]):
                    a["status"], a["t0"] = "working", time.time()
                    running[ex.submit(_guarded, work, a, folder)] = a
            if not running:
                break
            finished, _ = wait(list(running), timeout=0.5, return_when=FIRST_COMPLETED)
            for fu in finished:
                running.pop(fu)
                if ctx is not None:
                    try:
                        ctx.gui(lambda: _push_mission(ctx))
                    except Exception:
                        pass
            for fu, a in list(running.items()):                    # a stuck agent never holds the mission
                if time.time() - a.get("t0", time.time()) > AGENT_TIMEOUT:
                    a["status"], a["step"], a["error"] = "failed", "timed out", "timed out"
                    running.pop(fu)
                    if ctx is not None:
                        try:
                            ctx.gui(lambda: _push_mission(ctx))
                        except Exception:
                            pass
        for a in agents:
            if a["status"] in ("queued", "working") and cancel.is_set():
                a["status"], a["step"] = "failed", "stopped"
    rev = next((a for a in agents if a["produces"] == "review" and a.get("review")), None)
    redo = [r for r in (rev or {}).get("review", {}).get("revise", []) or [] if isinstance(r, dict)][:2]
    if redo and not cancel.is_set():                         # one round of fixes, at most two agents, side by side
        fix = [(a, r) for r in redo for a in agents if a["id"] == r.get("id") and a["produces"] != "review"]
        for a, r in fix:
            a.update(status="working", step="revising", feedback=str(r.get("fix") or ""), out=[], t0=time.time())
        with ThreadPoolExecutor(max_workers=2) as ex:
            list(ex.map(lambda ar: _guarded(work, ar[0], folder), fix))


def _guarded(work, a, folder):
    try:
        work(a, folder)
    except Exception as exc:
        a["status"], a["step"], a["error"] = "failed", f"failed: {str(exc)[:60]}", str(exc)


def report(folder: Path) -> Path:
    lines = [f"# {M['title']}", "", f"*Mission:* {M['goal']}", f"*Ran:* {datetime.fromtimestamp(M['started']):%d %B %Y %H:%M}"
             f" · {(M.get('ended', time.time()) - M['started']) / 60:.1f} min", "", "## The team"]
    for a in M["agents"]:
        mark = {"done": "Done:", "failed": "Failed:"}.get(a["status"], "-")
        links = ", ".join(f"[{Path(p).name}](<{Path(p).relative_to(folder) if folder in Path(p).parents else p}>)" for p in a["out"])
        lines.append(f"- {mark} **{a['name']}** ({a['role']}) -- {a['task'][:140]}" + (f"\n  → {links}" if links else "")
                     + (f"\n  → error: {a['error'][:120]}" if a.get("error") else ""))
    rev = next((a.get("review") for a in M["agents"] if a.get("review")), None)
    if rev:
        lines += ["", f"## Review ({rev.get('score', '?')}/10)", str(rev.get("notes", ""))]
    if M.get("summary"):
        lines[2:2] = ["", "## Executive summary", M["summary"], ""]
    path = folder / "REPORT.md"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def _mission(ctx, goal: str) -> None:
    try:
        M.update(plan(goal))
        ctx.gui(lambda: _push_mission(ctx))
        folder = S.OUT / "Missions" / f"{datetime.now():%Y-%m-%d %H-%M} {S.safe_name(M['title'], 40)}"
        folder.mkdir(parents=True, exist_ok=True)
        M["folder"], M["phase"] = folder, "working"
        crew.say(f"team.{len(M['agents'])}")
        execute(folder, ctx=ctx)
        M["ended"], M["phase"] = time.time(), "done"
        ctx.gui(lambda: _push_mission(ctx))
        try:                                                   # the boss's own word on what was delivered
            M["summary"] = S.llm_text("You led this mission. In 4-6 crisp bullets, say what was delivered and the key "
                                      f"findings/decisions -- no fluff.\nMission: {goal}\n\n" + "\n\n".join(
                                          f"{a['name']} ({a['produces']}, {a['status']}): {a['summary'][:1500]}" for a in M["agents"]), "fast", 800)
        except Exception:
            pass
        rp = report(folder)
        from core import plugin_host
        plugin_host.emit("reactor", "MISSION COMPLETE")
        ok = sum(a["status"] == "done" for a in M["agents"])
        S.open_file(folder)
        said = crew.say("team.stop" if M["cancel"].is_set() else "team.done" if ok == len(M["agents"]) else "team.partial" if ok else "team.failed")
        if said:
            ctx.log(f"Mission “{M['title']}”: {ok} of {len(M['agents'])} agents delivered. It is in Documents › JARVIS › Missions.")
            return
        ctx.say(f"Tell the user briefly: the team finished “{M['title']}” -- {ok} of {len(M['agents'])} agents delivered; "
                f"everything is in Documents › JARVIS › Missions, with a report ({rp.name}).")
    except Exception as exc:
        M["phase"], M["error"] = "failed", str(exc)
        crew.say("team.failed")
        ctx.say(f"Tell the user briefly that the mission couldn't run: {str(exc)[:120]}")
    finally:
        M.setdefault("ended", time.time())
        ctx.gui(lambda: QTimer.singleShot(9000, lambda: _hud(ctx, False)))


# ── mission control: the team, drawn ───────────────────────────────────────
# Mission theme palettes. Each theme tints the boss centre, the agent dots,
# the dependency links and the packet flow so a mission reads as one visual
# identity rather than a default-colour diagram.
_THEME_COL = {
    "nebula":  ("#7c4dff", "#00d4ff"),   # purple -> cyan
    "aurora":  ("#00ff88", "#00d4ff"),   # green -> cyan
    "sunset":  ("#ff6b00", "#ff3355"),   # orange -> red
    "carbon":  ("#5a6b7a", "#3a8a9a"),   # slate -> steel
    "jarvis":  ("#00d4ff", "#007a99"),   # cyan -> dim cyan
    "paper":   ("#ffcc00", "#e8fbff"),   # gold -> ice
    "mono":    ("#ffffff", "#d8f8ff"),   # white -> pale
}
_COL = {"queued": QColor(120, 140, 160), "working": None, "done": QColor("#3dffa2"), "failed": QColor("#ff5577")}


def _theme_pair(theme: str) -> tuple[QColor, QColor]:
    a, b = _THEME_COL.get(theme, _THEME_COL["jarvis"])
    return QColor(a), QColor(b)


def paint_team(p: QPainter, r: QRectF, col: QColor, now: float) -> None:
    from hub_fonts import F
    if not M.get("agents"):
        p.setFont(F(8, mono=True)); p.setPen(col)
        p.drawText(r, Qt.AlignmentFlag.AlignCenter, "PLANNING THE MISSION…" if M.get("phase") == "planning" else "NO MISSION")
        return
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    agents = M["agents"]
    theme = M.get("theme", "jarvis")
    tcol, tcol2 = _theme_pair(theme)
    # Mission-coloured boss centre overrides the passed-in hub accent.
    boss = tcol
    c = QPointF(r.center().x(), r.center().y() + 8)
    R = min(r.width() * .38, r.height() * .36)
    pos = {a["id"]: QPointF(c.x() + R * math.cos(-math.pi / 2 + 2 * math.pi * i / len(agents)),
                            c.y() + R * .82 * math.sin(-math.pi / 2 + 2 * math.pi * i / len(agents))) for i, a in enumerate(agents)}
    for a in agents:                                            # dependency links
        for d in a["depends_on"]:
            pen = QPen(QColor(tcol.red(), tcol.green(), tcol.blue(), 70), 1, Qt.PenStyle.DashLine); p.setPen(pen)
            p.drawLine(pos[d], pos[a["id"]])
    for a in agents:                                            # command lines from the boss, with packets
        q, live = pos[a["id"]], a["status"] == "working"
        acol = _COL.get(a["status"]) or tcol
        p.setPen(QPen(QColor(acol.red(), acol.green(), acol.blue(), 160 if live else 55), 1.6 if live else 1)); p.drawLine(c, q)
        if live:
            for k in range(3):
                f = (now * .7 + k / 3) % 1
                p.setPen(Qt.PenStyle.NoPen); p.setBrush(tcol.lighter(150))
                p.drawEllipse(QPointF(c.x() + (q.x() - c.x()) * f, c.y() + (q.y() - c.y()) * f), 2.6, 2.6)
    g = QRadialGradient(c, 34); g.setColorAt(0, boss.lighter(170)); g.setColorAt(1, QColor(boss.red(), boss.green(), boss.blue(), 0))
    p.setPen(Qt.PenStyle.NoPen); p.setBrush(g); p.drawEllipse(c, 34, 34)
    p.setPen(QPen(boss, 1.5)); p.setBrush(QColor(3, 14, 22)); p.drawEllipse(c, 17 + 1.5 * math.sin(now * 3), 17 + 1.5 * math.sin(now * 3))
    p.setFont(F(7, mono=True)); p.setPen(QColor("#e8fbff"))
    p.drawText(QRectF(c.x() - 40, c.y() - 7, 80, 14), Qt.AlignmentFlag.AlignCenter, "JARVIS")
    for a in agents:
        q, st = pos[a["id"]], a["status"]
        k = _COL.get(st) or tcol
        # status ring: pulses while working, steady when done/failed.
        if st == "working":
            ring = 13 + 3 * (.5 + .5 * math.sin(now * 5))
            p.setPen(QPen(QColor(k.red(), k.green(), k.blue(), 90), 5)); p.setBrush(Qt.BrushStyle.NoBrush); p.drawEllipse(q, ring, ring)
        p.setPen(QPen(k, 1.6)); p.setBrush(QColor(3, 14, 22)); p.drawEllipse(q, 11, 11)
        p.setPen(Qt.PenStyle.NoPen); p.setBrush(k); p.drawEllipse(q, 4, 4)
        p.setFont(F(7.5)); p.setPen(QColor("#e8fbff"))
        p.drawText(QRectF(q.x() - 70, q.y() + 13, 140, 13), Qt.AlignmentFlag.AlignCenter, f"{a['name']} · {a['role'].upper()}")
        p.setFont(F(6.5, mono=True)); p.setPen(QColor(k.red(), k.green(), k.blue(), 220))
        p.drawText(QRectF(q.x() - 75, q.y() + 26, 150, 12), Qt.AlignmentFlag.AlignCenter,
                   p.fontMetrics().elidedText(a["step"] or st, Qt.TextElideMode.ElideRight, 150))
    done = sum(a["status"] in ("done", "failed") for a in agents)
    p.setFont(F(7, mono=True)); p.setPen(QColor(col.red(), col.green(), col.blue(), 200))
    p.drawText(QRectF(r.left(), r.top(), r.width(), 14), Qt.AlignmentFlag.AlignLeft,
               p.fontMetrics().elidedText(M.get("title", "").upper(), Qt.TextElideMode.ElideRight, int(r.width() - 60)))
    p.setFont(F(7, mono=True)); p.setPen(QColor(tcol.red(), tcol.green(), tcol.blue(), 210))
    p.drawText(QRectF(r.left(), r.top(), r.width(), 14), Qt.AlignmentFlag.AlignRight,
               p.fontMetrics().elidedText(f"{done}/{len(agents)}  {theme.upper()}", Qt.TextElideMode.ElideRight, int(r.width() - 60)))


class MissionHUD(QWidget):
    def __init__(self):
        super().__init__(None)
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.Tool
                            | Qt.WindowType.WindowTransparentForInput | Qt.WindowType.NoDropShadowWindowHint)
        for at in (Qt.WidgetAttribute.WA_TranslucentBackground, Qt.WidgetAttribute.WA_TransparentForMouseEvents,
                   Qt.WidgetAttribute.WA_ShowWithoutActivating):
            self.setAttribute(at)
        g = QApplication.primaryScreen().availableGeometry()
        self.setGeometry(g.right() - 470, g.top() + 40, 450, 330)
        self._t = QTimer(self, timeout=self.update)
        self._t.start(40)

    def paintEvent(self, _):
        try:
            from ui import C
            col = QColor(C.PRI)
        except Exception:
            col = QColor("#00d4ff")
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(2, 2, -2, -2)
        path = QPainterPath(); path.addRoundedRect(r, 18, 18)
        p.fillPath(path, QColor(3, 12, 20, 210)); p.setPen(QPen(QColor(col.red(), col.green(), col.blue(), 120), 1)); p.drawPath(path)
        paint_team(p, r.adjusted(16, 12, -16, -12), col, time.monotonic())
        p.end()


def _hud(ctx, on: bool) -> None:
    w = ctx.state.get("hud")
    if on and w is None:
        ctx.state["hud"] = w = MissionHUD()
        w.show()
    elif not on and w is not None and M.get("phase") != "working":
        ctx.state.pop("hud").close()


HOLO = {"agents": ("AGENT TEAM", paint_team)}


def start(ctx):
    global _CTX
    _CTX = ctx


def stop(ctx):
    if M.get("cancel"):
        M["cancel"].set()


def run(parameters, player=None):
    ctx = _CTX
    p = parameters or {}
    action = str(p.get("action") or "start").lower()
    if action == "status":
        if not M:
            return "No mission has run yet."
        rows = "; ".join(f"{a['name']} ({a['role']}): {a['status']}{' -- ' + a['step'] if a['status'] == 'working' else ''}"
                         for a in M.get("agents", []))
        return f"Mission “{M.get('title', '…')}” is {M.get('phase')}. {rows}"
    if action == "stop":
        if M.get("phase") in ("planning", "working"):
            M["cancel"].set()
            return "Stopping the team after their current steps."
        return "No mission is running."
    if action == "open":
        if M.get("folder"):
            S.open_file(M["folder"])
            return "Opened the mission folder."
        return "No mission folder yet."
    goal = str(p.get("goal") or "").strip()
    if not goal:
        return "What's the mission?"
    if M.get("phase") in ("planning", "working"):
        return "The team is still on the last mission -- ask for status, or stop it first."
    if ctx is None:
        return "The agent team isn't running."
    M.clear()
    M.update(goal=goal, phase="planning", started=time.time(), cancel=threading.Event(), agents=[], title="")
    ctx.gui(lambda: _hud(ctx, True))
    ctx.gui(lambda: _push_mission(ctx))
    threading.Thread(target=_mission, args=(ctx, goal), daemon=True, name="agent-team").start()
    words = crew.say("team.start")
    if words:
        return crew.answered(words, "The team is planning now and mission control is on screen. The end will be announced too.")
    return ("The team is assembling: I'm planning the mission and briefing the agents now -- mission control is on screen. "
            "Tell the user that in one line; I'll announce when they're done.")

