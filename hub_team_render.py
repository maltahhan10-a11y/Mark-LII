"""Paints the Agent Team panel from CommandCenter's cached snapshot.

Who is on the team and what each is doing; the one you clicked, in full; every
task by stage; and the event log as it was written. It calls no backend and
starts no timer. Nothing here is decorative: a bar moves only under an agent
whose task is RUNNING, and the counts are the task engine's own.
"""
from __future__ import annotations

import sys
import time

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import QColor, QPainter, QPen

import hub_theme as T
from hub_fonts import F

WORDS = {"idle": ("Idle", "TEXT_DIM"), "queued": ("Waiting", "TEXT_MED"), "working": ("Working", "PRI"), "done": ("Done", "GREEN"), "failed": ("Failed", "RED")}
LANES = (("QUEUED", "Queued"), ("ACTIVE", "Running"), ("ATTENTION", "Needs you"), ("DONE", "Finished"))
EVENT_ROLE = {"FAILED": "RED", "VERIFICATION_FAILED": "RED", "BLOCKED": "ACC2", "RETRY_SCHEDULED": "ACC2", "WAITING_FOR_APPROVAL": "ACC2",
              "COMPLETED": "GREEN", "RUNNING": "PRI"}
_V = Qt.AlignmentFlag.AlignVCenter
_R = Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight


def _ink(role: str) -> QColor:
    return QColor(getattr(T.C, role))


def _say(p: QPainter, r: QRectF, text, role="TEXT", size=8.5, weight=None, align=_V, mono=False) -> None:
    p.setFont(F(size, weight, mono=mono)); p.setPen(_ink(role))
    p.drawText(r, align, p.fontMetrics().elidedText(str(text), Qt.TextElideMode.ElideRight, int(max(0, r.width()))))


def _card(p: QPainter, r: QRectF, hot=False, on=False) -> None:
    p.setPen(QPen(_ink("PRI" if on else "BORDER_B" if hot else "BORDER"), 1))
    p.setBrush(_ink("PANEL2" if hot or on else "PANEL")); p.drawRoundedRect(r, T.radius("m"), T.radius("m"))


def _event_words(e: dict) -> tuple[str, str]:
    kind = str(e.get("kind") or e.get("event") or e.get("type") or "")
    if kind.lower().startswith("status:"):
        kind = kind.split(":", 1)[1]
    return kind.replace("_", " ").capitalize(), EVENT_ROLE.get(kind.upper(), "TEXT_MED")


def _detail(e: dict) -> str:
    d = e.get("detail") or e.get("data") or e.get("message") or ""
    if isinstance(d, dict):
        d = d.get("message") or d.get("error") or d.get("reason") or d.get("agent") or ", ".join(f"{k}: {v}" for k, v in list(d.items())[:3])
    return " ".join(str(d).split())


def paint_team_panel(w) -> None:
    p = QPainter(w)
    if not p.isActive():
        return
    try:
        _paint(p, w)
    finally:
        p.end()


def _paint(p: QPainter, w) -> None:
    W, H, m, g = w.width(), w.height(), T.pad(26), T.pad(12)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.fillRect(w.rect(), _ink("BG"))
    w._agent_rects = []
    lanes = w._pipeline_counts()
    roster = list(w._reg.get("agents") or [])

    # ── title, the model behind it, the four counts ─────────────────────────
    title = str(w._mission.get("title") or "").strip()
    bw = 84 if W > 620 else 62
    room = W - 2 * m - bw * len(LANES)
    _say(p, QRectF(m, m - 6, room, 30), title or "Agent Team", size=15, weight=600)
    _say(p, QRectF(m, m + 24, room, 20), "  ·  ".join(_status(w)), "TEXT_MED")
    x = W - m
    for key, name in reversed(LANES):
        n = len(lanes[key])
        x -= bw
        hot = key == "ATTENTION" and n or key == "ACTIVE" and n
        _say(p, QRectF(x, m - 8, bw, 30), n, ("ACC2" if key == "ATTENTION" else "PRI") if hot else "TEXT" if n else "TEXT_DIM", 16, 600, _R)
        _say(p, QRectF(x, m + 22, bw, 18), name, "TEXT_DIM", 8, align=_R)
        if x < W * .5:
            break

    top = m + 62
    # ── the team ────────────────────────────────────────────────────────────
    chosen = any(str(a.get("id")) == w._selected_agent for a in roster)
    side = 290 if W > 900 and chosen else 0           # the card on one agent appears with the agent
    grid_w = W - 2 * m - (side + g if side else 0)
    cols = max(1, min(4, int(grid_w // 190)))
    rows = -(-max(1, len(roster)) // cols)
    ch = 94.0
    cw = (grid_w - g * (cols - 1)) / cols
    grid_h = rows * ch + (rows - 1) * g
    if not roster:
        _card(p, QRectF(m, top, grid_w, ch))
        _say(p, QRectF(m + 20, top, grid_w - 40, ch), "No agents are registered yet." if w._flags["registry"] else "The agent registry could not be read.", "TEXT_DIM")
    for i, a in enumerate(roster):
        r = QRectF(m + (i % cols) * (cw + g), top + (i // cols) * (ch + g), cw, ch)
        aid = str(a.get("id") or "")
        w._agent_rects.append((r, a))
        _card(p, r, aid == w._hover_agent, aid == w._selected_agent)
        state = w._agent_status(aid) if a.get("enabled", True) else "idle"
        words, role = WORDS.get(state, (state, "TEXT_MED"))
        p.setPen(Qt.PenStyle.NoPen); p.setBrush(QColor(a.get("accent_hex") or T.C.PRI)); p.drawRoundedRect(QRectF(r.left() + 14, r.top() + 17, 8, 8), 2.5, 2.5)
        _say(p, QRectF(r.left() + 30, r.top() + 10, cw - 44, 22), a.get("display_name") or aid, size=9, weight=600)
        task = next((t for t in w._tasks if aid in (t.assigned_agents or []) and t.status in ("ASSIGNED", "RUNNING", "VERIFYING")), None)
        _say(p, QRectF(r.left() + 14, r.top() + 33, cw - 28, 20), task.objective if task is not None and getattr(task, "objective", "") else a.get("role") or "", "TEXT" if task else "TEXT_MED", 8)
        _say(p, QRectF(r.left() + 14, r.top() + 62, cw - 28, 20), words if a.get("enabled", True) else "Off", role, 8, 500)
        _say(p, QRectF(r.left() + 14, r.top() + 62, cw - 28, 20), (a.get("model") or {}).get("model_id") or "", "TEXT_DIM", 7.5, align=_R)
        if task is not None and task.status == "RUNNING":
            _bar(p, QRectF(r.left() + 14, r.bottom() - 9, cw - 28, 3), float(task.progress or 0), w._pulse_phase if not w._eco else None)
    if side:
        _selected(p, w, QRectF(W - m - side, top, side, max(grid_h, ch * 2 + g)), roster)
        grid_h = max(grid_h, ch * 2 + g)

    # ── tasks by stage ──────────────────────────────────────────────────────
    y = top + grid_h + g + 14
    room = H - y - m
    if room < 120:
        return
    lane_h = min(156.0, max(84.0, room * .42))
    busy = [x for x in LANES if lanes[x[0]]]          # a stage with nothing in it is a zero at the top, not an empty box
    if not busy:
        lane_h = -g - 10
    lw = (W - 2 * m - 3 * g) / 4
    for i, (key, name) in enumerate(busy):
        r = QRectF(m + i * (lw + g), y, lw, lane_h)
        _say(p, QRectF(r.left(), r.top(), lw, 20), name, "TEXT_MED", 8.5, 500)
        box = r.adjusted(0, 24, 0, 0); _card(p, box)
        shown = lanes[key][: max(1, int((box.height() - 8) // 36))]
        for j, t in enumerate(shown):
            ty = box.top() + 6 + j * 36
            _say(p, QRectF(box.left() + 12, ty, lw - 24, 18), getattr(t, "objective", "") or t.id, size=8)
            _say(p, QRectF(box.left() + 12, ty + 16, lw - 24, 16), _task_note(t), "RED" if t.status == "FAILED" else "TEXT_DIM", 7.5)

    # ── what happened, newest first ─────────────────────────────────────────
    y += lane_h + g + 10
    if H - y - m < 60:
        return
    _say(p, QRectF(m, y, 200, 20), "Activity", "TEXT_MED", 8.5, 500)
    if not w._flags["engine"]:
        _say(p, QRectF(m, y + 26, W - 2 * m, 20), "The task engine could not be read.", "RED")
        return
    y += 24
    events = list(w._feed)[::-1]
    for k, e in enumerate(events[: int((H - y - m) // 26)]):
        ry = y + k * 26
        p.setPen(QPen(_ink("BORDER"), 1)); p.drawLine(QPointF(m, ry), QPointF(W - m, ry))
        what, role = _event_words(e)
        at = e.get("at") or e.get("ts") or e.get("created_at")
        try:
            when = time.strftime("%H:%M:%S", time.localtime(float(at)))
        except (TypeError, ValueError):
            when = str(at or "")[-8:]
        _say(p, QRectF(m, ry, 70, 26), when, "TEXT_DIM", 8)
        _say(p, QRectF(m + 78, ry, 140, 26), what, role, 8, 500)
        _say(p, QRectF(m + 226, ry, W - 2 * m - 226, 26), _detail(e), "TEXT_MED", 8)
    if not events:
        _say(p, QRectF(m, y, W - 2 * m, 26), "Nothing yet. Say “have the team research…” to give them something.", "TEXT_DIM")


def _status(w) -> list[str]:
    if not w._flags["inference"] or not w._inf:
        return ["The local model service is not answering"]
    inf = w._inf
    out = [str(inf.get("active_model") or inf.get("active_provider") or "No model loaded"), ("This PC only" if sys.platform == "win32" else "This Mac only") if inf.get("local_only") else "Cloud allowed"]
    if inf.get("last_latency_ms"):
        out.append(f"last answer {inf['last_latency_ms'] / 1000:.1f} s")
    if not (inf.get("lmstudio") or {}).get("healthy"):
        out.append("LM Studio is not running")
    return out


def _task_note(t) -> str:
    bits = [str(t.status).replace("_", " ").capitalize()]
    if t.assigned_agents:
        bits.append(", ".join(str(a).replace("_", " ") for a in t.assigned_agents[:2]))
    if t.retry_count:
        bits.append(f"try {t.retry_count + 1}")
    if t.status == "RUNNING" and t.progress:
        bits.append(f"{t.progress * 100 if t.progress <= 1 else t.progress:.0f}%")
    return " · ".join(bits)


def _bar(p: QPainter, r: QRectF, frac: float, phase) -> None:
    p.setPen(Qt.PenStyle.NoPen); p.setBrush(_ink("BAR_BG")); p.drawRoundedRect(r, 1.5, 1.5)
    frac = frac / 100 if frac > 1 else frac
    p.setBrush(_ink("PRI"))
    if frac > 0:
        p.drawRoundedRect(QRectF(r.left(), r.top(), max(3.0, r.width() * min(1, frac)), r.height()), 1.5, 1.5)
    elif phase is not None:                                     # running, with no measure of how far: a travelling segment
        seg = r.width() * .28
        x = r.left() + (r.width() + seg) * ((phase * 3) % 1) - seg
        a, b = max(r.left(), x), min(r.right(), x + seg)
        if b > a:
            p.drawRoundedRect(QRectF(a, r.top(), b - a, r.height()), 1.5, 1.5)


def _selected(p: QPainter, w, r: QRectF, roster: list) -> None:
    _card(p, r)
    a = next((a for a in roster if str(a.get("id")) == w._selected_agent), None)
    x, wd = r.left() + 18, r.width() - 36
    if a is None:
        _say(p, QRectF(x, r.top() + 14, wd, 22), "Nobody selected", size=9, weight=600)
        p.setFont(F(8.5)); p.setPen(_ink("TEXT_DIM"))
        p.drawText(QRectF(x, r.top() + 42, wd, 60), int(Qt.TextFlag.TextWordWrap), "Click an agent to see its model, what it may touch and its record.")
        return
    _say(p, QRectF(x, r.top() + 14, wd, 22), a.get("display_name") or a.get("id"), size=10.5, weight=600)
    p.setFont(F(8.5)); p.setPen(_ink("TEXT_MED"))
    p.drawText(QRectF(x, r.top() + 40, wd, 38), int(Qt.TextFlag.TextWordWrap), str(a.get("role") or ""))
    model, stats, perm = a.get("model") or {}, a.get("stats") or {}, a.get("permissions") or {}
    health = a.get("health") or {}
    rows = [("Model", model.get("model_id") or "None"), ("Runs on", model.get("provider_id") or "—"),
            ("Health", str(health.get("status") or "unknown").capitalize()), ("May touch", str(perm.get("max_risk") or "—").capitalize()),
            ("Finished", stats.get("completed", 0)), ("Failed", stats.get("failed", 0)), ("Tried again", stats.get("retries", 0))]
    y = r.top() + 84
    for k, v in rows:
        if y > r.bottom() - 22:
            break
        _say(p, QRectF(x, y, wd, 20), k, "TEXT_DIM", 8.5); _say(p, QRectF(x + wd * .4, y, wd * .6, 20), v, "TEXT", 8.5, align=_R)
        y += 22
