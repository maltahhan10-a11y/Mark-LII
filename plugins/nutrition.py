"""Nutrition: show JARVIS your plate (or tell it what you ate) and it logs the
calories and macros -- "scan my lunch", "I had two eggs and toast", "how many
calories today?", "set my goal to 2200".

The camera frame goes to the vision model, which names each item, estimates
the portion and its calories / protein / carbs / fat. Everything is logged
per day on this Mac; a NUTRITION display on the Holo Desk shows the day as a
ring against your goal. Estimates from a photo are rough -- it says so.
"""
import json
import re
import time
from datetime import date

PLUGIN = {
    "name": "nutrition",
    "description": (
        "Track FOOD and calories: action='scan' (camera photo of the meal; note = anything to add like 'large portion'), "
        "'log' (what = what they ate, in words), 'today' (totals vs goal), 'goal' (kcal = daily target), 'undo' (remove "
        "the last entry). Use for 'scan my food', 'how many calories is this', 'I just ate...', 'calories today'."),
    "parameters": {"type": "OBJECT", "properties": {
        "action": {"type": "STRING", "description": "scan | log | today | goal | undo"},
        "what": {"type": "STRING", "description": "the meal, in words (log)"},
        "note": {"type": "STRING", "description": "extra detail (scan)"},
        "kcal": {"type": "INTEGER", "description": "daily goal (goal)"},
    }},
}
SCHEMA = ('JSON only: {"items": [{"name": "...", "grams": 0, "kcal": 0, "protein": 0, "carbs": 0, "fat": 0}], '
          '"confidence": "high|medium|low", "note": "one short tip or caveat"}. Realistic portions; grams of macros.')
_CTX = None
D: dict = {"day": None}


def _path(ctx):
    return ctx.data_dir / "log.json"


def load(ctx) -> dict:
    try:
        return json.loads(_path(ctx).read_text())
    except (OSError, ValueError):
        return {"goal": 2200, "days": {}}


def save(ctx, d: dict) -> None:
    _path(ctx).write_text(json.dumps(d, indent=1))
    D["day"] = d["days"].get(date.today().isoformat(), [])
    D["goal"] = d.get("goal", 2200)


def totals(entries: list) -> dict:
    t = {"kcal": 0.0, "protein": 0.0, "carbs": 0.0, "fat": 0.0}
    for e in entries:
        for it in e.get("items", []):
            for k in t:
                t[k] += float(it.get(k) or 0)
    return t


def estimate(image: bytes | None, mime: str, text: str) -> dict:
    from core import models
    if image is not None:
        from google.genai import types
        contents = [types.Part.from_bytes(data=image, mime_type=mime),
                    f"Identify the food in this photo and estimate its nutrition. {('Detail: ' + text) if text else ''}\n{SCHEMA}"]
        task = "vision"
    else:
        contents, task = f"Estimate the nutrition of what this person ate: {text}\n{SCHEMA}", "fast"
    r = models.call(task, contents, config_overrides={"response_mime_type": "application/json"})
    raw = getattr(r, "text", "") or ""
    m = re.search(r"\{.*\}", raw, re.S)
    d = json.loads(m.group(0) if m else raw)
    d["items"] = [it for it in d.get("items") or [] if isinstance(it, dict) and it.get("name")]
    return d


def _add(ctx, est: dict, source: str) -> str:
    if not est["items"]:
        return "I couldn't make out any food there -- try a closer, well-lit shot."
    d = load(ctx)
    day = d["days"].setdefault(date.today().isoformat(), [])
    day.append({"at": time.strftime("%H:%M"), "source": source, "items": est["items"]})
    save(ctx, d)
    meal = totals([day[-1]])
    tday = totals(day)
    names = ", ".join(it["name"] for it in est["items"][:5])
    rough = " (rough estimate from a photo)" if source == "photo" and est.get("confidence") != "high" else ""
    return (f"Logged {names}: about {meal['kcal']:.0f} kcal, {meal['protein']:.0f} g protein{rough}. "
            f"Today: {tday['kcal']:.0f} of {d.get('goal', 2200)} kcal." + (f" {est['note']}" if est.get("note") else ""))


def start(ctx):
    global _CTX
    _CTX = ctx
    d = load(ctx)
    D["day"], D["goal"] = d["days"].get(date.today().isoformat(), []), d.get("goal", 2200)


def run(parameters, player=None):
    ctx = _CTX
    if ctx is None:
        return "Nutrition tracking isn't running."
    p = parameters or {}
    action = str(p.get("action") or "today").lower()
    try:
        if action == "scan":
            from actions.screen_processor import _capture_camera
            img, mime = _capture_camera()
            return _add(ctx, estimate(img, mime, str(p.get("note") or "")), "photo")
        if action == "log":
            what = str(p.get("what") or "").strip()
            return _add(ctx, estimate(None, "", what), "words") if what else "What did you eat?"
    except Exception as exc:
        return f"I couldn't estimate that: {str(exc)[:140]}"
    d = load(ctx)
    if action == "goal":
        d["goal"] = max(800, min(6000, int(p.get("kcal") or 2200)))
        save(ctx, d)
        return f"Daily goal set to {d['goal']} kcal."
    day = d["days"].get(date.today().isoformat(), [])
    if action == "undo":
        if not day:
            return "Nothing logged today."
        gone = day.pop()
        save(ctx, d)
        return f"Removed {', '.join(it['name'] for it in gone['items'][:3])}."
    t = totals(day)
    if not day:
        return f"Nothing logged today yet. Goal: {d.get('goal', 2200)} kcal."
    left = d.get("goal", 2200) - t["kcal"]
    return (f"Today: {t['kcal']:.0f} kcal ({t['protein']:.0f} g protein, {t['carbs']:.0f} g carbs, {t['fat']:.0f} g fat) over "
            f"{len(day)} meals -- {abs(left):.0f} kcal {'left' if left >= 0 else 'over'}.")


def paint_nutrition(p, r, col, now):
    from PyQt6.QtCore import QPointF, QRectF, Qt
    from PyQt6.QtGui import QColor, QPen
    from hub_fonts import F
    day, goal = D.get("day") or [], D.get("goal", 2200)
    t = totals(day)
    c, R = QPointF(r.left() + r.height() * .5, r.center().y()), r.height() * .4
    rect = QRectF(c.x() - R, c.y() - R, 2 * R, 2 * R)
    p.setPen(QPen(QColor(col.red(), col.green(), col.blue(), 40), 9)); p.drawArc(rect, 0, 5760)
    frac = t["kcal"] / max(1, goal)
    pen = QPen(QColor("#ff5577") if frac > 1 else col.lighter(140), 9); pen.setCapStyle(Qt.PenCapStyle.RoundCap); p.setPen(pen)
    p.drawArc(rect, 90 * 16, -int(5760 * min(1, frac)))
    p.setFont(F(15, display=True)); p.setPen(QColor("#ffffff")); p.drawText(rect, Qt.AlignmentFlag.AlignCenter, f"{t['kcal']:.0f}")
    p.setFont(F(6.5, mono=True)); p.setPen(col)
    p.drawText(QRectF(rect.left(), rect.center().y() + 12, rect.width(), 12), Qt.AlignmentFlag.AlignCenter, f"/ {goal} KCAL")
    x = c.x() + R + 22
    for i, (k, tgt, hexc) in enumerate((("protein", 120, "#3dffa2"), ("carbs", 250, "#ffc46b"), ("fat", 70, "#ff8fb0"))):
        y = r.top() + 12 + i * 26
        p.setFont(F(7, mono=True)); p.setPen(QColor(hexc)); p.drawText(QPointF(x, y), f"{k.upper()}  {t[k]:.0f} g")
        bar = QRectF(x, y + 5, r.right() - x, 4)
        p.fillRect(bar, QColor(255, 255, 255, 25)); p.fillRect(QRectF(bar.left(), bar.top(), bar.width() * min(1, t[k] / tgt), 4), QColor(hexc))
    last = day[-1] if day else None
    p.setFont(F(7.5)); p.setPen(QColor(220, 240, 250, 200))
    p.drawText(QRectF(x, r.bottom() - 18, r.right() - x, 16), Qt.AlignmentFlag.AlignVCenter,
               p.fontMetrics().elidedText(f"{last['at']} · " + ", ".join(it["name"] for it in last["items"]) if last else "NOTHING LOGGED",
                                          Qt.TextElideMode.ElideRight, int(r.right() - x)))


HOLO = {"nutrition": ("NUTRITION", paint_nutrition, (330, 160))}
