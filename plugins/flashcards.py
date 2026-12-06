"""Flashcards & quiz: "make flashcards on cell biology", "make a deck from my
last lecture", "quiz me on chemistry", then just answer out loud.

Decks come from a topic, a file (PDF, Word, text, Markdown) or the last
lecture_capture notes. Quizzing is spaced repetition (SM-2): cards you miss
come back soon, cards you know drift weeks out. Your spoken answer is graded
by meaning, not exact words. A FLASHCARD display on the Holo Desk shows the
card and flips it when you answer.
"""
import json
import re
import time
from datetime import date, timedelta
from pathlib import Path

PLUGIN = {
    "name": "flashcards",
    "description": (
        "FLASHCARDS and spoken QUIZZES with spaced repetition. action='make' (topic, or source = a file path / 'last "
        "lecture', count = cards); 'quiz' (deck name; asks the next due card); 'answer' (answer = what the user said -- "
        "call this with their reply to a quiz question); 'skip'; 'decks' (list with how many are due). While a quiz runs, "
        "send every reply the user gives to action='answer'."),
    "parameters": {"type": "OBJECT", "properties": {
        "action": {"type": "STRING", "description": "make | quiz | answer | skip | decks"},
        "topic": {"type": "STRING", "description": "topic (make) or deck name (quiz)"},
        "source": {"type": "STRING", "description": "file path or 'last lecture' (make)"},
        "count": {"type": "INTEGER", "description": "number of cards (make, default 15)"},
        "answer": {"type": "STRING", "description": "the user's answer (answer)"},
    }},
}
_CTX = None
Q: dict = {"deck": None, "card": None, "revealed": False, "verdict": "", "at": 0.0}


def _dir(ctx) -> Path:
    d = ctx.data_dir / "decks"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")[:40] or "deck"


def load(ctx, name: str) -> dict | None:
    f = _dir(ctx) / f"{_slug(name)}.json"
    if f.exists():
        return json.loads(f.read_text())
    for f in _dir(ctx).glob("*.json"):                       # loose match on the name
        d = json.loads(f.read_text())
        if _slug(name) in _slug(d["name"]) or _slug(d["name"]) in _slug(name):
            return d
    return None


def save(ctx, deck: dict) -> None:
    (_dir(ctx) / f"{_slug(deck['name'])}.json").write_text(json.dumps(deck, indent=1, ensure_ascii=False))


def sm2(card: dict, quality: int, today: date | None = None) -> dict:
    """SuperMemo-2: quality 0..5 -> next interval and ease."""
    today = today or date.today()
    ef, reps, iv = card.get("ef", 2.5), card.get("reps", 0), card.get("iv", 0)
    if quality < 3:
        reps, iv = 0, 1
    else:
        reps += 1
        iv = 1 if reps == 1 else 6 if reps == 2 else round(iv * ef)
    ef = max(1.3, ef + 0.1 - (5 - quality) * (0.08 + (5 - quality) * 0.02))
    card.update(ef=round(ef, 3), reps=reps, iv=iv, due=(today + timedelta(days=iv)).isoformat())
    return card


def due(deck: dict, today: date | None = None) -> list[dict]:
    t = (today or date.today()).isoformat()
    return [c for c in deck["cards"] if c.get("due", "0000") <= t]


def _source_text(source: str) -> str:
    s = source.strip()
    if s.lower() in ("last lecture", "lecture", "my lecture"):
        import sys
        lec = sys.modules.get("plugins.lecture_capture")
        try:
            last = json.loads((lec._CTX.data_dir / "last.json").read_text())
            return Path(last["notes"]).read_text()[:30000]
        except Exception:
            raise ValueError("there are no lecture notes yet")
    p = Path(s).expanduser()
    if not p.exists():
        raise ValueError(f"I can't find {s}")
    if p.suffix.lower() == ".pdf":
        import Quartz
        from Foundation import NSURL
        doc = Quartz.PDFDocument.alloc().initWithURL_(NSURL.fileURLWithPath_(str(p)))
        return (doc.string() or "")[:30000] if doc else ""
    if p.suffix.lower() == ".docx":
        import docx
        return "\n".join(par.text for par in docx.Document(str(p)).paragraphs)[:30000]
    return p.read_text(errors="ignore")[:30000]


def make(ctx, topic: str, source: str = "", count: int = 15) -> dict:
    from plugins import _studio as S
    material = _source_text(source) if source else ""
    d = S.llm_json(f"Write {count} flashcards. JSON only: {{\"name\": \"short deck name\", \"cards\": [{{\"q\": \"question\", "
                   "\"a\": \"short answer (max 15 words)\"}]}}. One fact per card; questions answerable out loud; cover the "
                   "most important ideas first; no duplicates.\n" + (f"Topic: {topic}\n" if topic else "")
                   + (f"Make them from this material only:\n{material}" if material else ""), "text", 8000)
    cards = [{"q": str(c["q"]).strip(), "a": str(c["a"]).strip(), "due": date.today().isoformat()}
             for c in d.get("cards") or [] if isinstance(c, dict) and c.get("q") and c.get("a")]
    if not cards:
        raise ValueError("no cards came back")
    deck = {"name": str(d.get("name") or topic or "Deck")[:50], "made": date.today().isoformat(), "cards": cards}
    save(ctx, deck)
    return deck


def grade(question: str, answer: str, said: str, ask=None) -> tuple[int, str]:
    """-> (SM-2 quality 0..5, one-line feedback). Meaning counts, wording doesn't."""
    if not said.strip():
        return 0, f"The answer: {answer}."
    from plugins import _studio as S
    try:
        d = (ask or (lambda pr: S.llm_json(pr, "fast", 300)))(
            "Grade a spoken flashcard answer by MEANING (ignore wording, filler and transcription slips). JSON only: "
            '{"score": "correct|partial|wrong", "feedback": "max 14 words"}\n'
            f"Question: {question}\nExpected: {answer}\nThey said: {said}")
        q = {"correct": 5, "partial": 3, "wrong": 1}.get(str(d.get("score")), 1)
        return q, str(d.get("feedback") or "")
    except Exception:
        ok = any(w in said.lower() for w in re.findall(r"[a-z]{4,}", answer.lower()))
        return (4 if ok else 1), ("" if ok else f"The answer: {answer}.")


def _next(ctx, deck: dict) -> str:
    cards = due(deck)
    if not cards:
        Q.update(card=None)
        nxt = min((c.get("due", "") for c in deck["cards"]), default="")
        return f"That's every due card in {deck['name']} done! Next review: {nxt}. Say well done in one line."
    card = cards[0]
    Q.update(deck=deck["name"], card=card, revealed=False, verdict="", at=time.monotonic())
    return (f"Quiz ({len(cards)} due in {deck['name']}). Ask the user exactly this and wait for their answer: “{card['q']}” "
            "-- then call flashcards with action='answer' and what they said.")


def start(ctx):
    global _CTX
    _CTX = ctx


def run(parameters, player=None):
    ctx = _CTX
    if ctx is None:
        return "Flashcards aren't running."
    p = parameters or {}
    action = str(p.get("action") or "decks").lower()
    try:
        if action == "make":
            deck = make(ctx, str(p.get("topic") or ""), str(p.get("source") or ""), max(5, min(40, int(p.get("count") or 15))))
            return f"Made the deck “{deck['name']}” with {len(deck['cards'])} cards. Offer to quiz them now."
        if action == "decks":
            decks = [json.loads(f.read_text()) for f in _dir(ctx).glob("*.json")]
            if not decks:
                return "No decks yet -- say 'make flashcards on <topic>'."
            return "Decks: " + "; ".join(f"{d['name']} ({len(d['cards'])} cards, {len(due(d))} due)" for d in decks) + "."
        if action == "quiz":
            name = str(p.get("topic") or Q.get("deck") or "")
            deck = load(ctx, name) if name else None
            if deck is None:
                decks = sorted((json.loads(f.read_text()) for f in _dir(ctx).glob("*.json")), key=lambda d: -len(due(d)))
                deck = decks[0] if decks else None
            if deck is None:
                return "There are no decks yet -- I can make one on any topic first."
            return _next(ctx, deck)
        deck, card = load(ctx, Q.get("deck") or ""), Q.get("card")
        if deck is None or card is None:
            return "No quiz is running -- say 'quiz me'."
        live = next((c for c in deck["cards"] if c["q"] == card["q"]), None)
        if action == "skip":
            q, fb = 0, f"The answer: {card['a']}."
        else:
            q, fb = grade(card["q"], card["a"], str(p.get("answer") or ""))
        sm2(live, q)
        save(ctx, deck)
        Q.update(revealed=True, verdict={5: "CORRECT", 3: "CLOSE"}.get(q, "MISSED"), at=time.monotonic())
        lead = {5: "Correct.", 3: "Close."}.get(q, "Not quite.")
        return f"{lead} {fb} " + _next(ctx, deck)
    except Exception as exc:
        return f"Flashcards hit a problem: {str(exc)[:140]}"


def paint_card(p, r, col, now):
    from PyQt6.QtCore import Qt
    from PyQt6.QtGui import QColor, QPainterPath, QPen
    from hub_fonts import F
    card = Q.get("card")
    if not card:
        p.setFont(F(8, mono=True)); p.setPen(col); p.drawText(r, Qt.AlignmentFlag.AlignCenter, "SAY “QUIZ ME”"); return
    flip = min(1.0, (now - Q["at"]) / .45) if Q.get("revealed") else 1.0
    sx = abs(1 - 2 * flip) if Q.get("revealed") else 1.0                # the card turns over
    back = Q.get("revealed") and flip > .5
    c = r.center()
    p.save(); p.translate(c); p.scale(max(.02, sx), 1); p.translate(-c)
    box = r.adjusted(4, 2, -4, -2)
    path = QPainterPath(); path.addRoundedRect(box, 10, 10)
    tint = {"CORRECT": QColor("#3dffa2"), "CLOSE": QColor("#ffc46b"), "MISSED": QColor("#ff5577")}.get(Q.get("verdict"), col)
    p.fillPath(path, QColor(tint.red(), tint.green(), tint.blue(), 40 if back else 22)); p.setPen(QPen(tint if back else col, 1.4)); p.drawPath(path)
    p.setFont(F(6.5, mono=True)); p.setPen(tint if back else col)
    p.drawText(box.adjusted(10, 6, -10, 0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop,
               (Q.get("verdict") if back else "QUESTION") + f" · {Q.get('deck', '')[:24].upper()}")
    p.setFont(F(12 if back else 11)); p.setPen(QColor("#ffffff"))
    p.drawText(box.adjusted(12, 22, -12, -8), Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, card["a"] if back else card["q"])
    p.restore()


HOLO = {"flashcard": ("FLASHCARD", paint_card, (320, 180))}
