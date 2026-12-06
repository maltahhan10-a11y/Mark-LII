"""Vision search: hold something up to the camera and ask about it --
"what am I holding?", "what plant is this?", "where can I buy this?",
"how much is this worth?", "what does this label say?".

One call does it: the camera frame and your question go to Gemini with
Google Search grounding, so the answer is about the real thing, current,
with sources. The snapshot and the answer appear on the Holo Desk's LENS
display, with a scan animation over what was seen.
"""
import re
import time
from pathlib import Path

PLUGIN = {
    "name": "vision_search",
    "description": (
        "Look through the CAMERA and identify / search what the user is showing: objects, products, plants, animals, "
        "landmarks, text, food, gadgets -- with live web results (prices, where to buy, specs, how to use). question = "
        "what they want to know (default: what is this). Use for 'what am I holding', 'what is this', 'find this "
        "online', 'how much is this'. NOT for the screen (screen_process) or recognising people (face_id)."),
    "parameters": {"type": "OBJECT", "properties": {"question": {"type": "STRING", "description": "what they want to know"}}},
}
SNAPS = Path.home() / "Pictures" / "JARVIS" / "Vision"
LAST: dict = {}

PROMPT = """Look at this camera photo and answer the user's question about what they are showing you, using Google Search
for current facts (names, models, prices, where to buy, care, how to use). Reply in exactly this shape:
OBJECT: <what it is, specific -- brand / model / species if you can tell>
CONFIDENCE: <high|medium|low>
ANSWER: <2-4 spoken sentences answering their question>
If nothing clear is held up, say what you can see and ask them to hold it closer.
Question: {q}"""


def ask(image: bytes, mime: str, question: str) -> dict:
    from google.genai import types
    from core import models
    r = models.call("search", [types.Part.from_bytes(data=image, mime_type=mime), PROMPT.format(q=question)],
                    config_overrides={"tools": [{"google_search": {}}], "thinking_config": {"thinking_budget": 0}})
    text = (getattr(r, "text", "") or "").strip()
    out = {"object": "", "confidence": "", "answer": text, "sources": []}
    for key in ("object", "confidence", "answer"):
        m = re.search(rf"^{key.upper()}:\s*(.+?)(?=^\w+:|\Z)", text, re.S | re.M)
        if m:
            out[key] = " ".join(m.group(1).split())
    try:
        meta = r.candidates[0].grounding_metadata
        out["sources"] = [c.web.title for c in (meta.grounding_chunks or [])[:4] if getattr(c, "web", None)]
    except Exception:
        pass
    return out


def run(parameters, player=None):
    q = str((parameters or {}).get("question") or "What is this?").strip()
    try:
        from actions.screen_processor import _capture_camera
        img, mime = _capture_camera()
    except Exception as exc:
        return f"I couldn't use the camera: {exc}"
    LAST.update(image=img, at=time.monotonic(), question=q, object="", answer="", busy=True)
    try:
        res = ask(img, mime, q)
    except Exception as exc:
        LAST["busy"] = False
        return f"I couldn't search that: {str(exc)[:140]}"
    LAST.update(res, busy=False, at=time.monotonic())
    try:
        SNAPS.mkdir(parents=True, exist_ok=True)
        label = re.sub(r"[^\w -]", "", res["object"])[:40]
        (SNAPS / f"{time.strftime('%Y-%m-%d %H-%M-%S')} {label}.jpg").write_bytes(img)
    except OSError:
        pass
    src = f" (sources: {', '.join(res['sources'][:2])})" if res["sources"] else ""
    return f"{res['object'] + ': ' if res['object'] else ''}{res['answer']}{src}"


# ── the LENS display ────────────────────────────────────────────────────────
def paint_lens(p, r, col, now):
    from PyQt6.QtCore import QPointF, QRectF, Qt
    from PyQt6.QtGui import QColor, QImage, QPen
    from hub_fonts import F
    if not LAST.get("image"):
        p.setFont(F(8, mono=True)); p.setPen(col)
        p.drawText(r, Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, "SAY “WHAT AM I HOLDING?”"); return
    if LAST.get("qimg_at") != LAST["at"]:
        LAST["qimg"], LAST["qimg_at"] = QImage.fromData(LAST["image"]), LAST["at"]
    img = LAST["qimg"]
    box = QRectF(r.left(), r.top(), r.width(), r.height() - 44)
    s = max(box.width() / max(1, img.width()), box.height() / max(1, img.height()))
    src = QRectF((img.width() - box.width() / s) / 2, (img.height() - box.height() / s) / 2, box.width() / s, box.height() / s)
    p.setOpacity(.85); p.drawImage(box, img, src); p.setOpacity(1)
    c, L = box.center(), min(box.width(), box.height()) * .32
    p.setPen(QPen(col.lighter(150), 2))                                 # reticle brackets
    for dx, dy in ((-1, -1), (1, -1), (-1, 1), (1, 1)):
        x, y = c.x() + dx * L, c.y() + dy * L
        p.drawLine(QPointF(x, y), QPointF(x - dx * 14, y)); p.drawLine(QPointF(x, y), QPointF(x, y - dy * 14))
    if LAST.get("busy"):                                                # scanning while it thinks
        y = box.top() + (now * .9 % 1) * box.height()
        p.fillRect(QRectF(box.left(), y - 1, box.width(), 2), col.lighter(170))
    p.setFont(F(10, display=True)); p.setPen(QColor("#ffffff"))
    p.drawText(QRectF(r.left(), r.bottom() - 40, r.width(), 18), Qt.AlignmentFlag.AlignVCenter,
               p.fontMetrics().elidedText((LAST.get("object") or ("SCANNING…" if LAST.get("busy") else "")).upper(), Qt.TextElideMode.ElideRight, int(r.width())))
    p.setFont(F(7.5)); p.setPen(QColor(220, 240, 250, 210))
    p.drawText(QRectF(r.left(), r.bottom() - 22, r.width(), 22), Qt.AlignmentFlag.AlignTop,
               p.fontMetrics().elidedText(LAST.get("answer", ""), Qt.TextElideMode.ElideRight, int(r.width() * 1.9)))


HOLO = {"lens": ("LENS", paint_lens, (300, 260))}
