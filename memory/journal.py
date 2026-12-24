"""The journal: what JARVIS and the user did, by day -- and what it quietly learned.

Two halves:

  journal   memory/journal/YYYY-MM.json, one entry per day:
              {"summary": one short paragraph for the whole day,
               "episodes": [{"time": "14:05", "summary": "...", "topics": [...]}],
               "topics": [...]}
            Recall is a dictionary lookup -- "what did we do on 5 October"
            costs a file read and returns a few hundred characters, never the
            conversation itself. Kept for good (~1 KB a day).

  learning  digest() turns a stretch of conversation into one episode, an
            updated day summary, and at most a few durable facts the user
            stated about themselves. Facts are only ever ADDED (never
            overwriting something the user saved on purpose) and anything
            secret-shaped is refused outright.

Nothing here is put in the live prompt. The journal is read only when the
user asks about the past; learned facts join the ordinary memory block,
which the prompt tells the model to use quietly, never to recite.
"""
from __future__ import annotations

import json
import re
import threading
from datetime import date, datetime, timedelta
from pathlib import Path

from core.timefmt import strf

BASE_DIR = Path(__file__).resolve().parent.parent
JOURNAL_DIR = BASE_DIR / "memory" / "journal"
DAY_CHARS = 480
EPISODE_CHARS = 240
MAX_FACTS = 4
_lock = threading.Lock()

_MONTHS = {m: i for i, m in enumerate(
    ("january", "february", "march", "april", "may", "june", "july", "august", "september",
     "october", "november", "december"), 1)}
_MONTHS.update({k[:3]: v for k, v in list(_MONTHS.items())})
_MONTHS["sept"] = 9
_WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")

# Never learned silently, whatever the conversation says.
_SECRET = re.compile(r"pass(word|code|phrase)?|\bpin\b|\bssn\b|social security|credit card|card number|"
                     r"\bcvv\b|bank|iban|routing|account number|api key|token|secret|seed phrase|"
                     r"private key|login|otp|2fa|verification code", re.I)
LEARN_CATEGORIES = ("identity", "preferences", "projects", "relationships", "wishes", "notes")


# ── storage ───────────────────────────────────────────────────────────────────
def _file(d: date, root: Path | None = None) -> Path:
    return (root or JOURNAL_DIR) / f"{d:%Y-%m}.json"


def _load_month(d: date, root: Path | None = None) -> dict:
    try:
        data = json.loads(_file(d, root).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_month(d: date, data: dict, root: Path | None = None) -> None:
    f = _file(d, root)
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
    tmp.replace(f)


def get_day(d: date, root: Path | None = None) -> dict | None:
    return _load_month(d, root).get(d.isoformat())


def add_episode(when: datetime, episode: str, day_summary: str = "", topics=(), root: Path | None = None) -> dict:
    """Record one stretch of conversation, and the day's updated summary."""
    d = when.date()
    with _lock:
        data = _load_month(d, root)
        day = data.setdefault(d.isoformat(), {"summary": "", "episodes": [], "topics": []})
        ep = " ".join(str(episode or "").split())[:EPISODE_CHARS]
        if ep:
            day["episodes"].append({"time": when.strftime("%H:%M"), "summary": ep,
                                    "topics": [str(t)[:30] for t in list(topics)[:5]]})
        day["episodes"] = day["episodes"][-40:]
        summary = " ".join(str(day_summary or "").split())[:DAY_CHARS]
        if summary:
            day["summary"] = summary
        elif ep and not day["summary"]:
            day["summary"] = ep
        seen = {t.lower() for t in day["topics"]}
        for t in topics or ():
            t = str(t)[:30]
            if t and t.lower() not in seen:
                day["topics"].append(t); seen.add(t.lower())
        day["topics"] = day["topics"][-12:]
        _save_month(d, data, root)
        return day


# ── dates people say ──────────────────────────────────────────────────────────
def resolve_dates(text: str, today: date | None = None) -> list[date]:
    """'yesterday', '2026-10-05', 'october 5th', '5 oct 2026', 'last monday',
    'last week', 'this week', '2026-10-01 to 2026-10-04' -> the days meant."""
    today = today or date.today()
    t = " ".join(str(text or "").lower().replace(",", " ").split())
    if not t or t in ("today", "now"):
        return [today]
    if t == "yesterday":
        return [today - timedelta(days=1)]
    if t in ("day before yesterday", "the day before yesterday"):
        return [today - timedelta(days=2)]
    if t in ("this week",):
        return [today - timedelta(days=i) for i in range(today.weekday(), -1, -1)]
    if t in ("last week", "past week", "the last week", "this past week"):
        return [today - timedelta(days=i) for i in range(7, 0, -1)]
    m = re.fullmatch(r"(?:last|past) (\d{1,2}) days", t)
    if m:
        return [today - timedelta(days=i) for i in range(int(m.group(1)), -1, -1)]
    parts = re.split(r"\s+(?:to|through|until|-)\s+", t)
    if len(parts) == 2:
        a, b = resolve_dates(parts[0], today), resolve_dates(parts[1], today)
        if a and b and a[0] <= b[-1] and (b[-1] - a[0]).days <= 62:
            return [a[0] + timedelta(days=i) for i in range((b[-1] - a[0]).days + 1)]
    m = re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})", t)
    if m:
        return _safe(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    for wd, name in enumerate(_WEEKDAYS):                     # "monday", "last monday"
        if t in (name, f"last {name}", f"on {name}", f"this {name}"):
            back = (today.weekday() - wd) % 7
            if back == 0 and t.startswith("last"):
                back = 7                                       # "last monday", said on a Monday
            return [today - timedelta(days=back)]
    words = re.sub(r"(\d+)(st|nd|rd|th)\b", r"\1", t).replace("of ", "").split()
    month = next((_MONTHS[w] for w in words if w in _MONTHS), None)
    nums = [int(w) for w in words if w.isdigit()]
    if month:
        day_n = next((n for n in nums if 1 <= n <= 31), None)
        year = next((n for n in nums if n > 1900), None)
        if day_n is None:                                     # a whole month
            y = year or (today.year if month <= today.month else today.year - 1)
            first = date(y, month, 1)
            nxt = date(y + (month == 12), month % 12 + 1, 1)
            return [first + timedelta(days=i) for i in range((min(nxt, today + timedelta(days=1)) - first).days)]
        if year is None:                                      # "october 5" = the most recent one
            year = today.year if (month, day_n) <= (today.month, today.day) else today.year - 1
        return _safe(year, month, day_n)
    return []


def _safe(y: int, m: int, d: int) -> list[date]:
    try:
        return [date(y, m, d)]
    except ValueError:
        return []


# ── recall: short by design ───────────────────────────────────────────────────
def recall(when: str, today: date | None = None, root: Path | None = None, budget: int = 1400) -> str:
    days = resolve_dates(when, today)
    if not days:
        return f"I couldn't tell which day '{when}' means -- give a date like 2026-10-05."
    out, found = [], 0
    detailed = len(days) == 1
    for d in days:
        day = get_day(d, root)
        if not day:
            continue
        found += 1
        head = f"{strf(d, '%A %-d %B %Y')}: {day.get('summary') or ''}".strip()
        if detailed:
            eps = "; ".join(f"{e['time']} {e['summary']}" for e in day.get("episodes", [])[-8:])
            head += f"\nThrough the day: {eps}" if eps else ""
        out.append(head)
    if not found:
        span = f"{strf(days[0], '%-d %B %Y')}" if len(days) == 1 else f"{strf(days[0], '%-d %b')} to {strf(days[-1], '%-d %b %Y')}"
        return f"Nothing in the journal for {span} -- we may not have talked then."
    text = "\n".join(out)
    return text if len(text) <= budget else text[:budget].rsplit(" ", 1)[0] + "…"


def search(query: str, root: Path | None = None, limit: int = 6) -> str:
    """Days whose summaries mention every word of the query, newest first."""
    words = [w for w in re.findall(r"\w+", query.lower()) if len(w) > 2]
    if not words:
        return "What should I look for?"
    hits = []
    for f in sorted((root or JOURNAL_DIR).glob("*.json"), reverse=True):
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            continue
        for iso, day in sorted(data.items(), reverse=True):
            hay = " ".join([day.get("summary", ""), *day.get("topics", []),
                            *(e.get("summary", "") for e in day.get("episodes", []))]).lower()
            if all(w in hay for w in words):
                hits.append(f"{iso}: {day.get('summary', '')}")
            if len(hits) >= limit:
                break
        if len(hits) >= limit:
            break
    return "\n".join(hits) if hits else f"Nothing in the journal mentions '{query}'."


def recent(n: int = 7, root: Path | None = None, today: date | None = None) -> str:
    today = today or date.today()
    lines = []
    for i in range(0, 62):
        if len(lines) >= n:
            break
        d = today - timedelta(days=i)
        day = get_day(d, root)
        if day and day.get("summary"):
            lines.append(f"{strf(d, '%a %-d %b')}: {day['summary']}")
    return "\n".join(lines) if lines else "The journal is empty so far."


def days_for_ui(limit: int = 60, root: Path | None = None) -> list[tuple[str, dict]]:
    out = []
    for f in sorted((root or JOURNAL_DIR).glob("*.json"), reverse=True):
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            continue
        out += sorted(data.items(), reverse=True)
        if len(out) >= limit:
            break
    return out[:limit]


# ── learning: one cheap model call per stretch of conversation ────────────────
def digest_prompt(turns: list[str], day_summary: str, known: str, lang: str = "English") -> str:
    convo = "\n".join(t[:400] for t in turns[-80:])
    return (
        "You keep a private journal for a personal assistant (JARVIS) and its user. Read this stretch of "
        "conversation and answer with JSON only:\n"
        '{"episode": "...", "day": "...", "topics": ["..."], "facts": [{"category": "...", "key": "...", "value": "..."}]}\n'
        f"- episode: ONE sentence (max 35 words) in {lang}: what the user did or asked for and what got done, concrete "
        "(names, files, apps, results). No filler like 'the user and JARVIS talked'.\n"
        f"- day: the WHOLE day so far in at most 3 sentences, merging this into the existing summary below.\n"
        "- topics: up to 4 short tags.\n"
        f"- facts: at most {MAX_FACTS} DURABLE things the user clearly said about themself -- preferences, ongoing "
        "projects, people in their life, goals, habits. Categories: identity | preferences | projects | relationships "
        "| wishes | notes. key = short snake_case. Skip guesses, one-off requests, moods, anything already known, and "
        "anything secret (passwords, codes, PINs, account or card numbers). Usually this is an empty list.\n\n"
        f"Existing summary of today: {day_summary or '(none yet)'}\n"
        f"Already known about the user: {known or '(little)'}\n\n"
        f"Conversation:\n{convo}"
    )


def parse_digest(raw: str) -> dict:
    raw = str(raw or "").strip()
    m = re.search(r"\{.*\}", raw, re.S)
    try:
        d = json.loads(m.group(0) if m else raw)
    except Exception:
        return {"episode": "", "day": "", "topics": [], "facts": []}
    return {"episode": str(d.get("episode") or ""), "day": str(d.get("day") or ""),
            "topics": [str(t) for t in (d.get("topics") or [])][:4],
            "facts": [f for f in (d.get("facts") or []) if isinstance(f, dict)][:MAX_FACTS]}


def safe_facts(facts: list[dict], memory: dict) -> dict:
    """The facts worth keeping, as an update_memory() payload: new keys only,
    known categories, short values, nothing secret-shaped."""
    out: dict = {}
    for f in facts[:MAX_FACTS]:
        cat = str(f.get("category") or "").strip().lower()
        key = re.sub(r"[^a-z0-9_]+", "_", str(f.get("key") or "").strip().lower()).strip("_")[:40]
        val = " ".join(str(f.get("value") or "").split())[:200]
        if cat not in LEARN_CATEGORIES or not key or len(val) < 2:
            continue
        if _SECRET.search(key) or _SECRET.search(val) or re.search(r"\d{4,}", val):
            continue                                       # codes, numbers, credentials: never silently
        if isinstance(memory.get(cat), dict) and key in memory[cat]:
            continue                                       # never overwrite what is already known
        out.setdefault(cat, {})[key] = {"value": val}
    return out


_FACT = {"type": "object", "order": ["category", "key", "value"], "required": ["category", "key", "value"], "properties": {
    "category": {"enum": ["identity", "preferences", "projects", "relationships", "wishes", "notes"]},
    "key": {"type": "string", "description": "two or three words, snake_case"}, "value": {"type": "string"}}}
_SHAPE = {"type": "object", "order": ["episode", "day", "topics", "facts"], "required": ["episode", "day", "topics", "facts"], "properties": {
    "episode": {"type": "string"}, "day": {"type": "string"}, "topics": {"type": "array", "items": {"type": "string"}, "maxItems": 4},
    "facts": {"type": "array", "items": _FACT, "maxItems": 4}}}


def grounded(value: str, said: str) -> bool:
    """Are a fact's words the user's own? Small models fill gaps, and a made-up memory is worse than none."""
    w = [x for x in re.findall(r"\w+", value.lower()) if len(x) > 3]
    have = set(re.findall(r"\w+", said.lower()))
    return bool(w) and sum(x in have or x.rstrip("s") in have for x in w) >= 0.6 * len(w)


def _on_device(prompt: str, turns: list[str]) -> str:
    from core import native
    r = native.part("brain").ask("pick", timeout=40, instructions="You keep a private journal. Write only what the conversation says.",
                                 prompt=prompt[-9000:], schema=_SHAPE, show_schema=False, max_tokens=500)
    d = json.loads(r["json"])
    said = " ".join(t for t in turns if "User:" in t)
    d["facts"] = [f for f in d.get("facts", []) if grounded(f.get("value", ""), said)]
    return json.dumps(d)


def digest(turns: list[str], when: datetime | None = None, lang: str = "English", call=None,
           memory: dict | None = None, root: Path | None = None) -> dict:
    """Summarise `turns` into the journal and return {"episode", "learned"}.

    `call(prompt) -> str` is the model; injectable for tests. Blocking: run it
    off the event loop.
    """
    when = when or datetime.now()
    if call is None:
        from core import models

        def call(p):
            try:
                return _on_device(p, turns)              # private, free, and the model is already in memory
            except Exception as exc:
                print(f"[Journal] on-device model: {exc}; using Gemini")
            r = models.call("fast", p, config_overrides={"response_mime_type": "application/json",
                                                          "thinking_config": {"thinking_budget": 0}})
            return getattr(r, "text", "") or ""
    from memory.memory_manager import format_memory_for_prompt, load_memory, update_memory
    memory = load_memory() if memory is None else memory
    day = get_day(when.date(), root) or {}
    known = format_memory_for_prompt(memory)[:600]
    d = parse_digest(call(digest_prompt(turns, day.get("summary", ""), known, lang)))
    if not d["episode"]:
        return {"episode": "", "learned": {}}
    add_episode(when, d["episode"], d["day"], d["topics"], root)
    learned = safe_facts(d["facts"], memory)
    if learned:
        update_memory(learned)
    return {"episode": d["episode"], "learned": learned}
