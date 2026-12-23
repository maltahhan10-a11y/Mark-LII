"""Smart file finder: find files by what's IN them -- "the PDF about
photosynthesis", "my essay on the French revolution from last month".

Uses the Mac's own Spotlight index (it already reads PDFs, Word, slides,
text...), so nothing is uploaded to build an index. Only your request, and a
few hundred characters from the best dozen candidates for the final ranking,
go to the model. Then "open the second one" / "show it in Finder".
"""
import sys
import json
import re
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

PLUGIN = {
    "name": "find_files",
    "description": (
        "Find the user's own FILES by meaning/content ('the PDF about photosynthesis', 'my chemistry notes from last "
        "week', 'that spreadsheet with the budget'). action='find' with query; then action='open' or 'reveal' with "
        "pick (1-based, from the last results). Use instead of file_controller when they describe what's IN a file "
        "rather than its exact name or path."),
    "parameters": {"type": "OBJECT", "properties": {
        "action": {"type": "STRING", "description": "find | open | reveal"},
        "query": {"type": "STRING", "description": "what the file is about, in the user's words"},
        "pick": {"type": "INTEGER", "description": "which result, 1-based (for open / reveal)"},
    }},
}
HOME = Path.home()
ROOTS = [HOME / "Documents", HOME / "Desktop", HOME / "Downloads", HOME / "Library" / "Mobile Documents" / "com~apple~CloudDocs"]
if sys.platform == "win32":
    ROOTS = ROOTS[:3] + [HOME / "OneDrive", HOME / "iCloudDrive"]
KINDS = {"pdf": ["com.adobe.pdf"], "word": ["org.openxmlformats.wordprocessingml.document", "com.microsoft.word.doc", "com.apple.iwork.pages.sffpages"],
         "slides": ["org.openxmlformats.presentationml.presentation", "com.apple.iwork.keynote.sffkey"],
         "sheet": ["org.openxmlformats.spreadsheetml.sheet", "com.apple.iwork.numbers.sffnumbers", "public.comma-separated-values-text"],
         "image": ["public.image"], "text": ["public.plain-text", "net.daringfireball.markdown"], "code": ["public.source-code"]}
STOP = set("a an the my me i of on in at to for about from with and or that this file files document find where is was it".split())
LAST: list[dict] = []


def _model(prompt: str) -> dict:
    from core import models
    r = models.call("fast", prompt, config_overrides={"response_mime_type": "application/json",
                                                     "thinking_config": {"thinking_budget": 0}})
    txt = getattr(r, "text", "") or ""
    m = re.search(r"\{.*\}", txt, re.S)
    return json.loads(m.group(0) if m else txt)


def plan(query: str, ask=None) -> dict:
    """The request -> search words (with synonyms), a kind, a time window."""
    try:
        d = (ask or _model)(
            "Plan a Spotlight search for a file the user describes. JSON only: {\"keywords\": [\"...\"], \"kind\": "
            "\"pdf|word|slides|sheet|image|text|code|any\", \"since_days\": null}. 4-8 keywords: the topic words, "
            "synonyms and closely related terms likely to appear INSIDE such a file (single words or 2-word phrases). "
            f"since_days only if they gave a time ('last week' = 7).\nRequest: {query}")
        kws = [str(k).strip() for k in d.get("keywords") or [] if str(k).strip()][:8]
        kind = d.get("kind") if d.get("kind") in KINDS else "any"
        since = d.get("since_days")
        since = int(since) if isinstance(since, (int, float)) and since > 0 else None
    except Exception:
        kws, kind, since = [], "any", None
    if not kws:
        kws = [w for w in re.findall(r"[\w']+", query.lower()) if w not in STOP and len(w) > 2][:6]
    return {"keywords": kws, "kind": kind, "since_days": since}


def _q(s: str) -> str:
    return s.replace("\\", "").replace('"', "")


def spotlight(keyword: str, kind: str = "any", since_days=None, limit: int = 120) -> list[str]:
    if sys.platform == "win32":
        from core.win import search
        return search.find(keyword, [r for r in ROOTS if r.exists()], kind, since_days, limit)
    cond = f'(kMDItemTextContent == "*{_q(keyword)}*"cd || kMDItemDisplayName == "*{_q(keyword)}*"cd)'
    if kind in KINDS:
        cond += " && (" + " || ".join(f'kMDItemContentTypeTree == "{t}"' for t in KINDS[kind]) + ")"
    if since_days:
        cond += f" && kMDItemFSContentChangeDate >= $time.today(-{int(since_days)})"
    args = ["mdfind"] + sum((["-onlyin", str(r)] for r in ROOTS if r.exists()), []) + [cond]
    try:
        out = subprocess.run(args, capture_output=True, text=True, timeout=12).stdout
    except Exception:
        return []
    return [l for l in out.splitlines() if l and "/." not in l][:limit]


def candidates(p: dict, search=spotlight) -> list[dict]:
    kws = p["keywords"]
    with ThreadPoolExecutor(max_workers=6) as ex:
        found = list(ex.map(lambda k: search(k, p["kind"], p["since_days"]), kws))
    score: dict[str, float] = {}
    for k, paths in zip(kws, found):
        for path in paths:
            score[path] = score.get(path, 0) + 1 + (1.5 if k.lower() in Path(path).name.lower() else 0)
    now, out = time.time(), []
    for path, s in score.items():
        try:
            st = Path(path).stat()
        except OSError:
            continue
        if Path(path).is_dir():
            continue
        age_days = (now - st.st_mtime) / 86400
        out.append({"path": path, "name": Path(path).name, "score": s + max(0.0, 1 - age_days / 365), "mtime": st.st_mtime})
    out.sort(key=lambda r: -r["score"])
    return out[:12]


def snippet(path: str, n: int = 420) -> str:
    p = Path(path)
    ext = p.suffix.lower()
    try:
        if ext == ".pdf":
            from core import pdf
            txt = pdf.text(path, 4000)
        elif ext == ".docx":
            import docx
            txt = " ".join(par.text for par in docx.Document(path).paragraphs[:60])
        elif ext == ".pptx":
            import pptx
            txt = " ".join(sh.text_frame.text for sl in list(pptx.Presentation(path).slides)[:12] for sh in sl.shapes if sh.has_text_frame)
        elif p.stat().st_size < 2_000_000:
            txt = p.read_text(errors="ignore")[:4000]
        else:
            txt = ""
    except Exception:
        txt = ""
    return " ".join(txt.split())[:n]


def rank(query: str, cands: list[dict], ask=None) -> list[dict]:
    if len(cands) <= 1:
        return cands
    listing = "\n".join(f"{i}. {c['name']} ({Path(c['path']).parent.name}): {snippet(c['path'])}" for i, c in enumerate(cands))
    try:
        d = (ask or _model)(
            "Which of these files best match what the user is looking for? JSON only: {\"picks\": [{\"i\": 0, \"why\": "
            "\"under 10 words\"}]} -- best first, at most 5, only real matches.\n"
            f"Looking for: {query}\nFiles:\n{listing}")
        out = []
        for pk in d.get("picks") or []:
            i = pk.get("i") if isinstance(pk, dict) else None
            if isinstance(i, int) and 0 <= i < len(cands) and cands[i] not in out:
                out.append(dict(cands[i], why=str(pk.get("why") or "")[:80]))
        return out or cands[:5]
    except Exception:
        return cands[:5]


def _when(ts: float) -> str:
    d = (time.time() - ts) / 86400
    return "today" if d < 1 else "yesterday" if d < 2 else f"{int(d)} days ago" if d < 30 else time.strftime("%b %Y", time.localtime(ts))


def run(parameters, player=None):
    global LAST
    p = parameters or {}
    action = str(p.get("action") or "find").lower()
    if action in ("open", "reveal"):
        try:
            hit = LAST[max(1, int(p.get("pick") or 1)) - 1]
        except (IndexError, ValueError, TypeError):
            return "Find something first, then tell me which one."
        from core import opener
        opener.reveal(hit["path"]) if action == "reveal" else opener.open_path(hit["path"])
        return f"{'Showing' if action == 'reveal' else 'Opening'} {hit['name']}."
    query = str(p.get("query") or "").strip()
    if not query:
        return "What's the file about?"
    pl = plan(query)
    hits = rank(query, candidates(pl))
    LAST = hits
    if not hits:
        return f"I couldn't find a file about that (searched for: {', '.join(pl['keywords'])})."
    lines = [f"{i + 1}. {h['name']} in {Path(h['path']).parent.name}, {_when(h['mtime'])}" + (f" -- {h['why']}" if h.get("why") else "")
             for i, h in enumerate(hits[:5])]
    return "Found: " + "; ".join(lines) + ". Say 'open' or 'show in the folder' with a number."
