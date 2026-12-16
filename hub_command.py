"""COMMAND CENTER: the agentic team's orchestration surface.

One hub view over three real sources -- never mock data:

* ``core.inference``      -- Local Only switch, served model, queue, latency
* ``core.agent_registry`` -- the eight specialists, accents, enabled state
* ``core.task_engine``    -- persistent tasks + the append-only event feed

Missions pushed by ``plugins.agent_team`` (via ``set_mission``) add the
current job's title, theme and per-agent steps.

Cost model (spec: docs/ui/AGENTIC_COMMAND_CENTER.md): no always-on repaint
loop. A 750 ms snapshot timer runs only while visible; a 42 ms paint timer
runs only during real RUNNING work and full graphics mode. Both stop on hide,
eco or pause. Painting is a pure function of a cached snapshot; the event
feed advances by sequence cursor over ``recent_events``.
"""
from __future__ import annotations

import time
from collections import deque

from PyQt6.QtCore import QPointF, QRectF, Qt, QTimer
from PyQt6.QtGui import QColor, QFont, QLinearGradient, QPainter, QPainterPath, QPen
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

REFRESH_MS = 750
INFERENCE_REFRESH_S = 2.0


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
        self._last_inf_at = 0.0
        self._pulse_phase = 0.0
        self._agent_rects: list[tuple[QRectF, dict]] = []
        self._selected_agent = ""
        self._hover_agent = ""
        self._eco = False
        self._paused = False
        self._flags = {"engine": True, "registry": True, "inference": True}
        self._sig = None
        self._tmr = QTimer(self)
        self._tmr.setInterval(REFRESH_MS)
        self._tmr.timeout.connect(self._step)
        self._anim = QTimer(self)
        self._anim.setInterval(42)
        self._anim.timeout.connect(self._animate)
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
        now = time.monotonic()
        if include_inference or now - self._last_inf_at >= INFERENCE_REFRESH_S:
            try:
                self._inf = self._get_inference() or {}
                self._flags["inference"] = True
            except Exception:
                self._flags["inference"] = False
                self._inf = {}
            finally:
                self._last_inf_at = now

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
        if self._paused:
            return
        self._refresh()
        self._sync_animation()
        sig = self._signature()
        if sig != self._sig:
            self._sig = sig
            self.update()

    # ── lifecycle: poll only while visible (no always-on loop) ───────────
    def showEvent(self, ev):
        super().showEvent(ev)
        self._step()
        if not self._paused:
            self._tmr.start()
            self._sync_animation()

    def hideEvent(self, ev):
        self._tmr.stop()
        self._anim.stop()
        super().hideEvent(ev)

    def _has_running_work(self) -> bool:
        return any(t.status == "RUNNING" for t in self._tasks)

    def _sync_animation(self) -> None:
        if self.isVisible() and self._has_running_work() and not self._eco and not self._paused:
            if not self._anim.isActive():
                self._anim.start()
        else:
            self._anim.stop()

    def _animate(self) -> None:
        # Time-based phase keeps motion smooth across small timer delays.
        self._pulse_phase = (time.monotonic() * 0.23) % 1.0
        self.update()

    def set_power_state(self, state: dict) -> None:
        """Follow the shared graphics policy: eco calms motion, paused stops polling."""
        state = state or {}
        self._eco = bool(state.get("eco"))
        self._paused = bool(state.get("paused"))
        if self._paused or not self.isVisible():
            self._tmr.stop()
            self._anim.stop()
        else:
            if not self._tmr.isActive():
                self._tmr.start()
            self._sync_animation()
        self.update()

    def mouseMoveEvent(self, ev):
        hit = next(((rect, agent) for rect, agent in self._agent_rects
                    if rect.contains(ev.position())), None)
        self.setCursor(Qt.CursorShape.PointingHandCursor if hit
                       else Qt.CursorShape.ArrowCursor)
        hovered = str(hit[1].get("id") or "") if hit else ""
        if hovered != self._hover_agent:
            self._hover_agent = hovered
            self.update()
        if hit:
            _rect, agent = hit
            model = agent.get("model") or {}
            stats = agent.get("stats") or {}
            self.setToolTip(
                f"{agent.get('display_name', 'Agent')} · "
                f"{model.get('provider_id', 'model')}/{model.get('model_id', 'unassigned')}\n"
                f"{stats.get('completed', 0)} completed · "
                f"{stats.get('failed', 0)} failed · "
                f"{stats.get('retries', 0)} retries")
        else:
            self.setToolTip("")
        super().mouseMoveEvent(ev)

    def mouseReleaseEvent(self, ev):
        hit = (next(((rect, agent) for rect, agent in self._agent_rects
                     if rect.contains(ev.position())), None)
               if ev.button() == Qt.MouseButton.LeftButton else None)
        if hit:
            self._selected_agent = str(hit[1].get("id") or "")
            self.update()
        super().mouseReleaseEvent(ev)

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

    # ── paint: pure function of the cached snapshot ─────────────────────
    def paintEvent(self, _):
        from hub_team_render import paint_team_panel
        paint_team_panel(self)
