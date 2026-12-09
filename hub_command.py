"""COMMAND CENTER: the agentic team's orchestration surface.

One hub view over three real sources -- never mock data:

* ``core.inference``      -- Local Only switch, served model, queue, latency
* ``core.agent_registry`` -- the eight specialists, accents, enabled state
* ``core.task_engine``    -- persistent tasks + the append-only event feed

Missions pushed by ``plugins.agent_team`` (via ``set_mission``) add the
current job's title, theme and per-agent steps.

Cost model (spec: docs/ui/AGENTIC_COMMAND_CENTER.md): no always-on repaint
loop. A 500 ms timer runs only while the tab is visible (showEvent /
hideEvent), the paint is a pure function of a cached snapshot, and the
widget repaints only when a signature of that snapshot changes. The event
feed advances by sequence cursor over the public ``recent_events`` API.
"""
from __future__ import annotations

import time
from collections import deque

from PyQt6.QtCore import QPointF, QRectF, Qt, QTimer
from PyQt6.QtGui import QColor, QFont, QLinearGradient, QPainter, QPainterPath, QPen, QRadialGradient
from PyQt6.QtWidgets import QWidget

from hub_fonts import F as _F
from hub_cards import qc


def _C():
    from ui import C as _C
    return _C


# Status colours shared with the orb launcher so the two read as one crew.
STATUS_COL = {
    "idle":    QColor(110, 125, 140),
    "queued":  QColor(120, 140, 160),
    "working": None,            # the agent's own accent at paint time
    "done":    QColor("#3dffa2"),
    "failed":  QColor("#ff5577"),
}

MISSION_THEMES = {
    "nebula":  ("#7c4dff", "#00d4ff"),
    "aurora":  ("#00ff88", "#00d4ff"),
    "sunset":  ("#ff6b00", "#ff3355"),
    "carbon":  ("#5a6b7a", "#3a8a9a"),
    "jarvis":  ("#00d4ff", "#007a99"),
    "paper":   ("#ffcc00", "#e8fbff"),
    "mono":    ("#ffffff", "#d8f8ff"),
}

# Pipeline meta-groups over the 12 engine states (verbatim namespaces).
PIPELINE = (
    ("QUEUED",  ("CREATED", "PLANNING", "QUEUED")),
    ("ACTIVE",  ("ASSIGNED", "RUNNING", "VERIFYING")),
    ("ATTENTION", ("BLOCKED", "WAITING_FOR_APPROVAL", "RETRYING", "FAILED")),
    ("DONE",    ("COMPLETED", "CANCELLED")),
)

REFRESH_MS = 500


def _theme_pair(theme: str) -> tuple[QColor, QColor]:
    a, b = MISSION_THEMES.get(theme, MISSION_THEMES["jarvis"])
    return QColor(a), QColor(b)


def _status_col(status: str, theme_col: QColor) -> QColor:
    st = STATUS_COL.get(status)
    return st if st is not None else theme_col


def paint_mission_header(p: QPainter, r: QRectF, title: str, theme: str,
                         done: int, total: int) -> None:
    """The current mission: title, theme band, progress arc on the right."""
    c = _C()
    tcol, _tcol2 = _theme_pair(theme)

    band = QLinearGradient(r.left(), r.top(), r.right(), r.top())
    band.setColorAt(0, QColor(tcol.red(), tcol.green(), tcol.blue(), 110))
    band.setColorAt(1, QColor(tcol.red(), tcol.green(), tcol.blue(), 0))
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(band)
    p.drawRect(QRectF(r.left(), r.top(), r.width(), 6))

    p.setFont(_F(9, QFont.Weight.Bold))
    p.setPen(QColor(c.TEXT))
    fm = p.fontMetrics()
    p.drawText(QRectF(r.left() + 12, r.top() + 10, r.width() - 120, 18),
               Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
               fm.elidedText(title, Qt.TextElideMode.ElideRight, int(r.width() - 120)))

    p.setFont(_F(7))
    p.setPen(QColor(c.TEXT_DIM))
    p.drawText(QRectF(r.left() + 12, r.top() + 30, 200, 12),
               Qt.AlignmentFlag.AlignLeft, f"THEME · {theme.upper()}")
    p.drawText(QRectF(r.left() + 12, r.top() + 44, 200, 12),
               Qt.AlignmentFlag.AlignLeft,
               f"{done}/{total} agents" if total else "team idle")

    cx, cy, rad = r.right() - 44, r.center().y(), 20
    frac = (done / total) if total else 0.0
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.setPen(QPen(QColor(c.BORDER), 3))
    p.drawEllipse(QPointF(cx, cy), rad, rad)
    if frac > 0:
        p.setPen(QPen(tcol, 4))
        p.drawArc(QRectF(cx - rad, cy - rad, rad * 2, rad * 2),
                  90 * 16, int(-frac * 360 * 16))


def paint_agent_chip(p: QPainter, r: QRectF, name: str, role: str,
                     status: str, accent: str, short: str = "") -> None:
    """One specialist in the roster: accent dot, short code, name, status."""
    c = _C()
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    rect = QRectF(r).adjusted(3, 3, -3, -3)
    col = QColor(accent or c.PRI)
    st = _status_col(status, col)

    path = QPainterPath()
    path.addRoundedRect(rect, 8, 8)
    body = QLinearGradient(rect.topLeft(), rect.bottomLeft())
    body.setColorAt(0, QColor(8, 24, 34, 200))
    body.setColorAt(1, QColor(2, 9, 14, 210))
    p.fillPath(path, body)
    p.setPen(QPen(qc(col.name(), 55), 1))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawPath(path)

    # Accent bar + status dot (working pulses brighter).
    p.fillRect(QRectF(rect.left() + 1.5, rect.top() + 6, 2.0, rect.height() - 12),
               qc(col.name(), 235 if status == "working" else 120))
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(st.red(), st.green(), st.blue(),
                      235 if status == "working" else 150))
    p.drawEllipse(QPointF(rect.left() + 11, rect.center().y()), 4.5, 4.5)

    fm = p.fontMetrics()
    ix = rect.left() + 20
    iw = rect.width() - 96
    p.setFont(_F(8, QFont.Weight.Bold))
    p.setPen(QColor(c.TEXT))
    p.drawText(QRectF(ix, rect.top() + 4, iw, 14),
               Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
               fm.elidedText(name, Qt.TextElideMode.ElideRight, int(iw)))
    p.setFont(_F(6.5))
    p.setPen(QColor(c.TEXT_DIM))
    p.drawText(QRectF(ix, rect.top() + 18, iw, 12),
               Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
               fm.elidedText((short + " · " if short else "") + role.upper(),
                             Qt.TextElideMode.ElideRight, int(iw)))

    p.setFont(_F(7, QFont.Weight.Bold, mono=True))
    p.setPen(QColor(st.red(), st.green(), st.blue(), 230))
    p.drawText(QRectF(rect.right() - 74, rect.top(), 68, rect.height()),
               Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
               status.upper())


class CommandCenter(QWidget):
    """The agentic Command Center view (pure paint over a cached snapshot)."""

    def __init__(self, parent=None, engine=None, registry=None,
                 inference_status=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        # Injectable for tests; defaults resolve lazily so import stays cheap.
        self._engine = engine
        self._registry = registry
        self._inference_status = inference_status
        self._mission = {"title": "", "theme": "jarvis", "agents": []}
        self._tasks: list = []
        self._reg: dict = {"version": -1, "agents": [], "orchestrator": {}}
        self._inf: dict = {}
        self._feed: deque = deque(maxlen=200)
        self._feed_seq = 0
        self._flags = {"engine": True, "registry": True, "inference": True}
        self._sig = None
        self._tmr = QTimer(self)
        self._tmr.setInterval(REFRESH_MS)
        self._tmr.timeout.connect(self._step)
        self._refresh(include_inference=False)   # data for a first paint
        self._tmr.stop()

    # ── sources ──────────────────────────────────────────────────────────
    def _get_engine(self):
        if self._engine is not None:
            return self._engine
        from core import task_engine as te
        return te.get()

    def _get_registry(self) -> dict:
        if self._registry is not None:
            return (self._registry() if callable(self._registry)
                    else self._registry) or {}
        from core import agent_registry as reg
        return reg.list_agents()

    def _get_inference(self) -> dict:
        if self._inference_status is not None:
            return (self._inference_status() if callable(self._inference_status)
                    else self._inference_status) or {}
        from core.inference import SERVICE
        return SERVICE.status()

    # ── refresh (GUI thread only) ────────────────────────────────────────
    def _refresh(self, include_inference: bool = True) -> None:
        try:
            eng = self._get_engine()
            self._tasks = eng.list_tasks()
            self._flags["engine"] = True
            rows = eng.recent_events(limit=50, after_seq=self._feed_seq)
            for ev in rows:
                self._feed.append(ev)
                self._feed_seq = max(self._feed_seq, int(ev.get("seq") or 0))
        except Exception:
            self._flags["engine"] = False
            self._tasks = []
        try:
            self._reg = self._get_registry() or {}
            self._flags["registry"] = True
        except Exception:
            self._flags["registry"] = False
            self._reg = {"version": -1, "agents": [], "orchestrator": {}}
        if include_inference:
            try:
                self._inf = self._get_inference() or {}
                self._flags["inference"] = True
            except Exception:
                self._flags["inference"] = False
                self._inf = {}

    def _signature(self):
        return (
            tuple((t.id, t.status, round(t.progress, 2), t.retry_count,
                   t.updated_at) for t in self._tasks),
            self._feed_seq, self._reg.get("version"),
            tuple(sorted(str(v) for v in self._inf.values())),
            self._mission.get("title"),
            tuple((a.get("id"), a.get("status")) for a in self._mission.get("agents") or []),
            tuple(sorted(self._flags.items())),
        )

    def _step(self) -> None:
        self._refresh()
        sig = self._signature()
        if sig != self._sig:
            self._sig = sig
            self.update()

    # ── lifecycle: poll only while visible (no always-on loop) ───────────
    def showEvent(self, ev):
        super().showEvent(ev)
        self._step()
        self._tmr.start()

    def hideEvent(self, ev):
        self._tmr.stop()
        super().hideEvent(ev)

    # ── data hooks (agent_team pushes via ctx.gui) ───────────────────────
    def set_mission(self, mission: dict) -> None:
        self._mission = dict(mission or {})
        self.update()

    # ── helpers ──────────────────────────────────────────────────────────
    def _agent_status(self, aid: str) -> str:
        st = {t.status for t in self._tasks
              if aid in (t.assigned_agents or [])}
        if st & {"ASSIGNED", "RUNNING", "VERIFYING"}:
            return "working"
        if st & {"QUEUED", "RETRYING", "PLANNING"}:
            return "queued"
        if "FAILED" in st:
            return "failed"
        if "COMPLETED" in st:
            return "done"
        return "idle"

    def _pipeline_counts(self) -> dict[str, list]:
        out: dict[str, list] = {name: [] for name, _ in PIPELINE}
        by_status = {s: name for name, states in PIPELINE for s in states}
        for t in self._tasks:
            group = by_status.get(t.status)
            if group:
                out[group].append(t)
        for rows in out.values():
            rows.sort(key=lambda t: t.updated_at, reverse=True)
        return out

    def _status_text(self) -> list[str]:
        """The status-bar strings (also asserted by tests, not only pixels)."""
        if not self._flags["inference"] or not self._inf:
            return ["inference unavailable"]
        inf = self._inf
        bits = ["LOCAL ONLY" if inf.get("local_only") else "CLOUD ALLOWED"]
        prov = inf.get("active_provider") or "idle"
        model = inf.get("active_model") or ""
        bits.append(f"{prov}/{model}" if model else prov)
        bits.append(f"active {inf.get('active', 0)} · queue {inf.get('queued', 0)}")
        if inf.get("last_latency_ms"):
            bits.append(f"{inf['last_latency_ms']:.0f} ms")
        lm = inf.get("lmstudio") or {}
        bits.append("LM Studio " + ("healthy" if lm.get("healthy") else "offline"))
        if inf.get("context_tokens"):
            bits.append(f"ctx {inf['context_tokens']}")
        return bits

    # ── paint: pure function of the snapshot ────────────────────────────
    def paintEvent(self, _):
        c = _C()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        W, H = self.width(), self.height()
        p.fillRect(self.rect(), qc(c.BG))
        fm = p.fontMetrics()

        # ── status bar (top) ────────────────────────────────────────────
        y = 8
        bits = self._status_text()
        p.setFont(_F(7, mono=True))
        x = 16
        for i, bit in enumerate(bits):
            col = c.PRI if (i == 0 and bit == "LOCAL ONLY") else c.TEXT_DIM
            if i == 0 and bit == "LOCAL ONLY":
                w = fm.horizontalAdvance(bit) + 14
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(qc(c.PRI, 40))
                p.drawRoundedRect(QRectF(x, y - 2, w, 14), 4, 4)
                p.setPen(QColor(c.PRI))
                p.drawText(QRectF(x + 7, y - 2, w, 14),
                           Qt.AlignmentFlag.AlignVCenter, bit)
                x += w + 10
            else:
                p.setPen(QColor(col))
                text = bit
                p.drawText(QRectF(x, y - 2, 400, 14),
                           Qt.AlignmentFlag.AlignVCenter, text)
                x += fm.horizontalAdvance(text) + 12
        if not self._flags["engine"]:
            p.setPen(QColor("#D65A5A"))
            p.drawText(QRectF(16, y + 12, 400, 12),
                       Qt.AlignmentFlag.AlignLeft, "task engine unavailable")

        # ── mission header ─────────────────────────────────────────────
        agents = self._mission.get("agents") or []
        title = self._mission.get("title") or "NO MISSION"
        theme = self._mission.get("theme") or "jarvis"
        done = sum(1 for a in agents if a.get("status") in ("done", "failed"))
        tcol, _t2 = _theme_pair(theme)
        paint_mission_header(p, QRectF(16, 24, W - 32, 80), title, theme,
                             done, len(agents))

        # ── specialist roster (two columns when wide) ─────────────────
        ry = 114
        p.setFont(_F(8, QFont.Weight.Bold))
        p.setPen(QColor(c.TEXT_DIM))
        p.drawText(QRectF(16, ry, 300, 14), Qt.AlignmentFlag.AlignLeft,
                   "TEAM · AGENTIC CREW")
        ry += 18
        roster = self._reg.get("agents") or []
        if not self._flags["registry"]:
            p.setFont(_F(7))
            p.setPen(QColor(c.TEXT_DIM))
            p.drawText(QRectF(16, ry, W - 32, 14), Qt.AlignmentFlag.AlignLeft,
                       "agent registry unavailable")
            ry += 20
        elif not roster:
            p.setFont(_F(7))
            p.setPen(QColor(c.TEXT_DIM))
            p.drawText(QRectF(16, ry, W - 32, 14), Qt.AlignmentFlag.AlignLeft,
                       "no agents registered")
            ry += 20
        else:
            gap = 8
            cols = 2 if W >= 620 else 1
            chip_h = 38
            chip_w = (W - 32 - gap * (cols - 1)) / cols
            for i, a in enumerate(roster[:8]):
                cx = 16 + (i % cols) * (chip_w + gap)
                cy = ry + (i // cols) * (chip_h + 6)
                paint_agent_chip(
                    p, QRectF(cx, cy, chip_w, chip_h),
                    a.get("display_name") or a.get("id", "Agent"),
                    a.get("role", "specialist") if a.get("enabled", True) else "disabled",
                    self._agent_status(str(a.get("id"))) if a.get("enabled", True) else "idle",
                    a.get("accent_hex") or tcol.name(), a.get("short_code") or "")
            rows = (min(len(roster), 8) + cols - 1) // cols
            ry += rows * (chip_h + 6) + 6

        # ── pipeline strip ───────────��────────────────────────────────
        p.setFont(_F(8, QFont.Weight.Bold))
        p.setPen(QColor(c.TEXT_DIM))
        p.drawText(QRectF(16, ry, 300, 14), Qt.AlignmentFlag.AlignLeft, "PIPELINE")
        ry += 18
        counts = self._pipeline_counts()
        box_gap = 8
        box_w = (W - 32 - box_gap * 3) / 4
        box_h = 64
        for i, (name, _states) in enumerate(PIPELINE):
            rows = counts.get(name, [])
            bx = 16 + i * (box_w + box_gap)
            path = QPainterPath()
            path.addRoundedRect(QRectF(bx, ry, box_w, box_h), 8, 8)
            p.fillPath(path, QColor(8, 18, 26, 170))
            p.setPen(QPen(qc(c.PRI if rows else c.BORDER, 40), 1))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawPath(path)
            p.setFont(_F(7, QFont.Weight.Bold, mono=True))
            p.setPen(QColor(c.TEXT if rows else c.TEXT_DIM))
            p.drawText(QRectF(bx + 8, ry + 4, box_w - 16, 13),
                       Qt.AlignmentFlag.AlignLeft, f"{name} · {len(rows)}")
            p.setFont(_F(6.5))
            p.setPen(QColor(c.TEXT_MED))
            for j, t in enumerate(rows[:3]):
                p.drawText(QRectF(bx + 8, ry + 18 + j * 13, box_w - 16, 12),
                           Qt.AlignmentFlag.AlignLeft,
                           fm.elidedText(f"{t.id} {t.objective}",
                                         Qt.TextElideMode.ElideRight,
                                         int(box_w - 16)))
        ry += box_h + 14

        # ── activity feed (fills the rest; clipped by the widget) ─────
        p.setFont(_F(8, QFont.Weight.Bold))
        p.setPen(QColor(c.TEXT_DIM))
        p.drawText(QRectF(16, ry, 300, 14), Qt.AlignmentFlag.AlignLeft,
                   "ACTIVITY FEED")
        ry += 16
        p.setFont(_F(6.5, mono=True))
        for ev in list(self._feed)[-14:]:
            if ry > H - 10:
                break
            at = ev.get("at") or 0
            when = time.strftime("%H:%M:%S", time.localtime(at)) if at else "--:--:--"
            p.setPen(QColor(c.TEXT_MED))
            p.drawText(QRectF(16, ry, W - 32, 12), Qt.AlignmentFlag.AlignLeft,
                       fm.elidedText(
                           f"{when}  {ev.get('task_id', '')[:8]}  {ev.get('kind', '')}  "
                           f"{ev.get('detail', '')}",
                           Qt.TextElideMode.ElideRight, int(W - 32)))
            ry += 12
        if not self._feed:
            p.setPen(QColor(c.TEXT_DIM))
            p.drawText(QRectF(16, ry, W - 32, 12), Qt.AlignmentFlag.AlignLeft,
                       "no activity yet")
        p.end()
