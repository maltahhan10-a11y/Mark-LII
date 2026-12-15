"""PLANNER: timers, alarms, focus, stopwatch and routines -- one tab.

Everything the voice can do with core.scheduler and actions.routines, with
buttons: live countdown dials (pause, +1 min, cancel), one line that
understands "10m pasta", "7:30 weekdays wake up" or "focus 50/10", a
stopwatch, the alarm list and your routines with Run.

Cost: repaints at 10 Hz only while the tab is on screen and something is
counting; lists are rebuilt only when the schedule actually changes.
"""
from __future__ import annotations

import math
import re
import time

from PyQt6.QtCore import QPointF, QRectF, Qt, QTimer
from PyQt6.QtGui import QColor, QConicalGradient, QPainter, QPen, QRadialGradient
from PyQt6.QtWidgets import (QGridLayout, QHBoxLayout, QLabel, QLineEdit, QScrollArea, QVBoxLayout, QWidget)

from core import scheduler as sch
from hub_cards import C, GlassCard, button, label, line_edit, qc, scroll_qss
from hub_fonts import F

_DUR = re.compile(r"(?:(\d+(?:\.\d+)?)\s*h(?:ours?|rs?)?)?\s*(?:(\d+(?:\.\d+)?)\s*m(?:in(?:ute)?s?)?)?\s*"
                  r"(?:(\d+)\s*s(?:ec(?:ond)?s?)?)?$", re.I)
_REPEATS = ("daily", "weekdays", "weekends", "mon", "tue", "wed", "thu", "fri", "sat", "sun")


def parse_quick(text: str) -> dict | None:
    """One line -> what to schedule.

    "10m pasta" / "pasta 1h30m" / "90s"      -> timer
    "7:30 weekdays wake up" / "6pm gym"      -> alarm
    "focus" / "focus 50/10" / "focus 50 10"  -> focus session
    """
    t = " ".join(str(text or "").split())
    if not t:
        return None
    low = t.lower()
    if low.startswith(("focus", "pomodoro")):
        nums = [int(n) for n in re.findall(r"\d+", low)]
        return {"kind": "focus", "work": nums[0] if nums else 25, "break": nums[1] if len(nums) > 1 else 5}
    words = t.split()
    for i, w in enumerate(words):                               # a clock time anywhere -> alarm
        if re.fullmatch(r"\d{1,2}(:\d{2})?\s*(am|pm)?|\d{1,2}(am|pm)", w.lower()) and (":" in w or w.lower()[-2:] in ("am", "pm")):
            hm = sch.parse_clock(w)
            if hm:
                rest = words[:i] + words[i + 1:]
                rep = [r for r in rest if r.lower().rstrip(",") in _REPEATS]
                label_ = " ".join(r for r in rest if r not in rep and r.lower() not in ("at", "every"))
                return {"kind": "alarm", "hm": hm, "repeat": ",".join(r.lower().rstrip(",") for r in rep),
                        "label": label_ or "Alarm"}
    for i in range(len(words), 0, -1):                          # duration first or last
        for chunk, rest in ((" ".join(words[:i]), words[i:]), (" ".join(words[-i:]), words[:-i])):
            m = _DUR.fullmatch(chunk.replace(" ", ""))
            if m and any(m.groups()):
                h, mi, s = (float(g) if g else 0.0 for g in m.groups())
                secs = h * 3600 + mi * 60 + s
                if secs > 0:
                    return {"kind": "timer", "seconds": secs, "label": " ".join(rest)}
    if re.fullmatch(r"\d+(\.\d+)?", low):                       # a bare number = minutes
        return {"kind": "timer", "seconds": float(low) * 60, "label": ""}
    return None


class Dial(GlassCard):
    """One running countdown: a lit arc of the time left, a comet head, big digits."""

    def __init__(self, item_id: str, view, parent=None):
        super().__init__(parent, radius=16)
        self.item_id, self.view = item_id, view
        self.setFixedSize(176, 214)
        lay = QVBoxLayout(self); lay.setContentsMargins(10, 158, 10, 10)
        row = QHBoxLayout(); row.setSpacing(4)
        self.b_pause = button("❚❚", h=24); self.b_more = button("+1m", h=24); self.b_x = button("✕", h=24)
        for b in (self.b_pause, self.b_more, self.b_x):
            row.addWidget(b)
        lay.addLayout(row)
        s = sch.get()
        self.b_pause.clicked.connect(self._toggle)
        self.b_more.clicked.connect(lambda: (s.extend(self.item_id, 60), view.refresh(force=True)))
        self.b_x.clicked.connect(lambda: (s.cancel(self.item_id), view.refresh(force=True)))

    def _item(self):
        return next((i for i in sch.get().items() if i.id == self.item_id), None)

    def _toggle(self):
        s, it = sch.get(), self._item()
        if it is None:
            return
        (s.resume if it.paused_left is not None else s.pause)(self.item_id)
        self.view.refresh(force=True)

    def paintEvent(self, e):
        super().paintEvent(e)
        it = self._item()
        if it is None:
            return
        c = C()
        now = sch.get().clock()
        rem = it.remaining(now)
        frac_left = max(0.0, min(1.0, rem / max(it.duration, 1)))
        paused = it.paused_left is not None
        urgent = rem < 10.5 and not paused
        col = QColor("#ff8a3d") if urgent else QColor(c.PRI if it.kind == "timer" else "#9d7bff")
        p = QPainter(self); p.setRenderHint(QPainter.RenderHint.Antialiasing)
        cx, cy, R = self.width() / 2, 84, 62
        box = QRectF(cx - R, cy - R, 2 * R, 2 * R)
        # tick ring
        p.save(); p.translate(cx, cy)
        for k in range(60):
            major = k % 5 == 0
            p.setPen(QPen(qc(col.name(), 120 if major else 45), 1.6 if major else 1))
            p.drawLine(QPointF(0, -R - 7), QPointF(0, -R - (12 if major else 9)))
            p.rotate(6)
        p.restore()
        p.setPen(QPen(QColor(255, 255, 255, 18), 6)); p.drawEllipse(box)
        # the time left, as a lit arc (clockwise from 12) with a comet head
        span = -frac_left * 360
        cg = QConicalGradient(QPointF(cx, cy), 90)
        cg.setColorAt(0.0, col.lighter(160)); cg.setColorAt(max(0.001, frac_left), qc(col.name(), 70))
        cg.setColorAt(min(1.0, frac_left + 0.001), qc(col.name(), 0)); cg.setColorAt(1.0, col.lighter(160))
        pulse = 0.65 + 0.35 * math.sin(time.monotonic() * (10 if urgent else 3)) if (urgent or paused) else 1.0
        p.setOpacity(pulse)
        for w, a in ((14, 0.18), (6, 1.0)):
            pen = QPen(col, w); pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            if a == 1.0:
                pen = QPen(cg, w); pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            p.setOpacity(pulse * a)
            p.setPen(pen); p.drawArc(box, 90 * 16, int(span * 16))
        p.setOpacity(1.0)
        if frac_left > 0.002:
            ang = math.radians(90 - frac_left * 360)
            hx, hy = cx + R * math.cos(ang), cy - R * math.sin(ang)
            g = QRadialGradient(QPointF(hx, hy), 12)
            g.setColorAt(0, QColor(255, 255, 255, 230)); g.setColorAt(0.35, qc(col.name(), 200)); g.setColorAt(1, qc(col.name(), 0))
            p.setPen(Qt.PenStyle.NoPen); p.setBrush(g); p.drawEllipse(QPointF(hx, hy), 12, 12)
        # digits + label
        p.setPen(QColor(c.WHITE)); p.setFont(F(19, display=True))
        p.drawText(QRectF(0, cy - 18, self.width(), 30), Qt.AlignmentFlag.AlignCenter, sch.clock_text(rem))
        name = ("FOCUS · " + it.data.get("phase", "work").replace("_", " ").upper()) if it.kind == "focus" else it.label.upper()
        p.setPen(qc(col.name(), 230)); p.setFont(F(7.5, mono=True))
        p.drawText(QRectF(8, cy + 14, self.width() - 16, 18), Qt.AlignmentFlag.AlignCenter,
                   p.fontMetrics().elidedText(name, Qt.TextElideMode.ElideRight, self.width() - 40))
        if paused:
            p.setPen(QColor(c.TEXT_DIM)); p.drawText(QRectF(0, cy + 30, self.width(), 14), Qt.AlignmentFlag.AlignCenter, "PAUSED")
        p.end()
        self.b_pause.setText("▶" if paused else "❚❚")


class Row(GlassCard):
    """A list row: glyph, title, detail, and buttons on the right."""

    def __init__(self, glyph: str, title: str, detail: str, buttons, accent: str | None = None):
        super().__init__(accent=accent, radius=10)
        self.setFixedHeight(48)
        lay = QHBoxLayout(self); lay.setContentsMargins(14, 6, 10, 6); lay.setSpacing(10)
        from hub_icons import PREFIX, is_icon, pixmap
        if is_icon(glyph):
            g = QLabel(); g.setPixmap(pixmap(glyph[len(PREFIX):], accent or C().PRI, 16)); g.setStyleSheet("background: transparent;")
        else:
            g = label(glyph, 12)
        g.setFixedWidth(20)
        lay.addWidget(g)
        col = QVBoxLayout(); col.setSpacing(0)
        col.addWidget(label(title, 9.5, color=C().WHITE))
        col.addWidget(label(detail, 7.5, mono=True, color=C().TEXT_DIM))
        lay.addLayout(col, 1)
        for text, cb, kind in buttons:
            b = button(text, kind=kind, h=24, accent=accent)
            b.clicked.connect(cb)
            lay.addWidget(b)


class PlannerView(QWidget):
    """The PLANNER tab. `run_text(text)` sends a routine's steps to JARVIS."""

    def __init__(self, run_text=None, notify=None, parent=None):
        super().__init__(parent)
        self.run_text = run_text or (lambda t: None)
        self.notify = notify or (lambda *a, **k: None)
        self._sig = None
        self._dials: dict[str, Dial] = {}
        c = C()
        self.setStyleSheet(f"background: {c.BG};")
        outer = QVBoxLayout(self); outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea(); scroll.setWidgetResizable(True); scroll.setStyleSheet(scroll_qss())
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        outer.addWidget(scroll)
        body = QWidget(); scroll.setWidget(body)
        root = QVBoxLayout(body); root.setContentsMargins(18, 14, 18, 14); root.setSpacing(12)

        top = QHBoxLayout()
        top.addWidget(label("PLANNER", 13, display=True, color=c.PRI))
        top.addStretch()
        self._clock = label("", 11, display=True, color=c.WHITE)
        top.addWidget(self._clock)
        root.addLayout(top)

        # quick add
        qa = QHBoxLayout(); qa.setSpacing(6)
        self._quick = line_edit("Add anything — “10m pasta”, “7:30 weekdays wake up”, “focus 50/10”")
        self._quick.returnPressed.connect(self._add_quick)
        qa.addWidget(self._quick, 1)
        add = button("Add", kind="solid", h=32); add.clicked.connect(self._add_quick); qa.addWidget(add)
        root.addLayout(qa)
        chips = QHBoxLayout(); chips.setSpacing(6)
        for text, secs in (("1 min", 60), ("5 min", 300), ("10 min", 600), ("25 min", 1500), ("1 hour", 3600)):
            b = button(text, h=24); b.clicked.connect(lambda _=False, s=secs: self._timer(s, "")); chips.addWidget(b)
        f = button("◎ Focus 25/5", h=24, accent="#9d7bff"); f.clicked.connect(lambda: self._focus(25, 5)); chips.addWidget(f)
        chips.addStretch()
        self._hint = label("", 8, color=c.TEXT_MED)
        chips.addWidget(self._hint)
        root.addLayout(chips)

        # now: dials
        root.addWidget(self._section("NOW"))
        self._dial_row = QHBoxLayout(); self._dial_row.setSpacing(10)
        self._empty = label("Nothing counting down. Pick a chip above, or say “set a timer for 10 minutes”.", 8.5,
                            color=c.TEXT_DIM)
        self._dial_row.addWidget(self._empty); self._dial_row.addStretch()
        root.addLayout(self._dial_row)

        # stopwatch
        sw = GlassCard(radius=12); sw.setFixedHeight(58)
        swl = QHBoxLayout(sw); swl.setContentsMargins(16, 6, 12, 6); swl.setSpacing(8)
        swl.addWidget(label("STOPWATCH", 8, mono=True, color=c.TEXT_DIM))
        self._sw = label("00:00.0", 17, display=True, color=c.WHITE)
        swl.addWidget(self._sw, 1)
        self._sw_go = button("Start", kind="solid", h=26); self._sw_lap = button("Lap", h=26); self._sw_reset = button("Reset", h=26)
        for b in (self._sw_go, self._sw_lap, self._sw_reset):
            swl.addWidget(b)
        self._sw_go.clicked.connect(self._sw_toggle)
        self._sw_lap.clicked.connect(lambda: (sch.get().stopwatch_lap(), self.refresh(force=True)))
        self._sw_reset.clicked.connect(lambda: (sch.get().stopwatch_reset(), self.refresh(force=True)))
        root.addWidget(sw)
        self._laps = label("", 7.5, mono=True, color=c.TEXT_DIM, wrap=True)
        root.addWidget(self._laps)

        # alarms + routines side by side
        cols = QGridLayout(); cols.setHorizontalSpacing(14); cols.setVerticalSpacing(8)
        cols.addWidget(self._section("ALARMS & SCHEDULE"), 0, 0)
        cols.addWidget(self._section("ROUTINES"), 0, 1)
        self._alarms = QVBoxLayout(); self._alarms.setSpacing(6)
        self._routines = QVBoxLayout(); self._routines.setSpacing(6)
        aw, rw = QWidget(), QWidget()
        aw.setLayout(self._alarms); rw.setLayout(self._routines)
        cols.addWidget(aw, 1, 0, Qt.AlignmentFlag.AlignTop); cols.addWidget(rw, 1, 1, Qt.AlignmentFlag.AlignTop)
        cols.setColumnStretch(0, 1); cols.setColumnStretch(1, 1)
        root.addLayout(cols)

        # new routine
        nr = GlassCard(radius=12, accent="#3ddc97")
        nl = QVBoxLayout(nr); nl.setContentsMargins(14, 10, 14, 12); nl.setSpacing(6)
        nl.addWidget(label("NEW ROUTINE", 8, mono=True, color="#3ddc97"))
        row = QHBoxLayout(); row.setSpacing(6)
        self._r_name = line_edit("Name — “study mode”")
        self._r_time = line_edit("Runs at (optional) — 07:30"); self._r_time.setFixedWidth(190)
        save = button("Save", kind="solid", h=32, accent="#3ddc97"); save.clicked.connect(self._save_routine)
        row.addWidget(self._r_name, 1); row.addWidget(self._r_time); row.addWidget(save)
        nl.addLayout(row)
        self._r_steps = line_edit("Steps, separated by ;  — open Notes; set volume to 20; focus mode")
        self._r_steps.returnPressed.connect(self._save_routine)
        nl.addWidget(self._r_steps)
        root.addWidget(nr)
        root.addStretch()

        self._tick = QTimer(self); self._tick.timeout.connect(self._step)

    @staticmethod
    def _section(text: str):
        w = label(text, 8, mono=True, color=C().PRI)
        w.setStyleSheet(w.styleSheet() + "padding-top: 4px; letter-spacing: 2px;")
        return w

    # ── visibility: nothing runs unless the tab is on screen ────────────────
    def showEvent(self, e):
        super().showEvent(e)
        self.refresh(force=True)
        self._tick.start(100)

    def hideEvent(self, e):
        super().hideEvent(e)
        self._tick.stop()

    def _step(self) -> None:
        self._clock.setText(time.strftime("%H:%M:%S"))
        s = sch.get()
        e = s.stopwatch_elapsed()
        m, sec = divmod(e, 60)
        self._sw.setText(f"{int(m):02d}:{sec:04.1f}")
        self._sw_go.setText("Stop" if s.stopwatch["start"] else "Start")
        for d in self._dials.values():
            d.update()
        self.refresh()

    # ── data -> widgets (rebuilt only when the schedule changes) ────────────
    def refresh(self, force: bool = False) -> None:
        s = sch.get()
        items = s.items()
        sig = tuple((i.id, round(i.due), i.paused_left is not None, i.label, i.repeat) for i in items) + \
            (len(s.stopwatch["laps"]), self._routine_sig())
        if sig == self._sig and not force:
            return
        self._sig = sig
        live = [i for i in items if i.kind in ("timer", "focus")]
        for iid in list(self._dials):
            if iid not in {i.id for i in live}:
                self._dials.pop(iid).deleteLater()
        for i in live:
            if i.id not in self._dials:
                d = Dial(i.id, self)
                self._dials[i.id] = d
                self._dial_row.insertWidget(self._dial_row.count() - 1, d)
        self._empty.setVisible(not live)

        laps = s.stopwatch["laps"]
        self._laps.setText("   ".join(f"Lap {n}: {sch.clock_text(v)}" for n, v in enumerate(laps[-8:], max(1, len(laps) - 7)))
                           if laps else "")
        self._laps.setVisible(bool(laps))

        self._clear(self._alarms)
        sched = [i for i in items if i.kind in ("alarm", "routine")]
        for i in sched:
            when = time.strftime("%a %H:%M", time.localtime(i.due))
            rep = f" · {i.repeat}" if i.repeat else ""
            glyph = "icon:alarm-clock" if i.kind == "alarm" else "icon:play"
            self._alarms.addWidget(Row(glyph, i.label if i.kind == "alarm" else f"Routine · {i.label}", f"{when}{rep}",
                                       [("✕", lambda _=False, k=i.id: (s.cancel(k), self.refresh(force=True)), "ghost")],
                                       accent="#ffb347" if i.kind == "alarm" else "#3ddc97"))
        if not sched:
            self._alarms.addWidget(label("No alarms. Try “7:30 weekdays wake up” above.", 8.5, color=C().TEXT_DIM))

        self._clear(self._routines)
        from actions import routines as rt
        data = rt._load()
        for key, r in sorted(data.items()):
            title = r.get("title") or key
            self._routines.addWidget(Row("▶", title, f"{len(r.get('steps', []))} steps · run {r.get('runs', 0)}×",
                                         [("Run", lambda _=False, n=key: self._run_routine(n), "solid"),
                                          ("✕", lambda _=False, n=key: self._delete_routine(n), "ghost")],
                                         accent="#3ddc97"))
        if not data:
            self._routines.addWidget(label("No routines yet — make one below, or say “make a routine called…”.", 8.5,
                                           color=C().TEXT_DIM, wrap=True))

    @staticmethod
    def _routine_sig():
        from actions import routines as rt
        try:
            return rt.STORE.stat().st_mtime
        except OSError:
            return 0

    @staticmethod
    def _clear(lay) -> None:
        while lay.count():
            it = lay.takeAt(0)
            if it.widget():
                it.widget().deleteLater()

    # ── actions ─────────────────────────────────────────────────────────────
    def _say(self, text: str) -> None:
        self._hint.setText(text)
        QTimer.singleShot(4000, lambda: self._hint.text() == text and self._hint.setText(""))

    def _timer(self, secs: float, label_: str) -> None:
        it = sch.get().add_timer(secs, label_)
        self._say(f"✓ {it.label} — {sch.fmt_duration(secs)}")
        self.refresh(force=True)

    def _focus(self, work: int, brk: int) -> None:
        sch.get().start_focus(work, brk)
        self._say(f"✓ Focus {work}/{brk} started")
        self.refresh(force=True)

    def _add_quick(self) -> None:
        q = parse_quick(self._quick.text())
        if q is None:
            self._say("Try “10m pasta”, “7:30 weekdays wake up” or “focus 50/10”.")
            return
        if q["kind"] == "timer":
            self._timer(q["seconds"], q["label"])
        elif q["kind"] == "focus":
            self._focus(q["work"], q["break"])
        else:
            it = sch.get().add_alarm(*q["hm"], q["label"], q["repeat"])
            self._say(f"✓ {it.label} — {time.strftime('%a %H:%M', time.localtime(it.due))}"
                      + (f" · {it.repeat}" if it.repeat else ""))
            self.refresh(force=True)
        self._quick.clear()

    def _sw_toggle(self) -> None:
        s = sch.get()
        s.stopwatch_stop() if s.stopwatch["start"] else s.stopwatch_start()

    def _run_routine(self, name: str) -> None:
        from actions.routines import routine
        text = routine({"action": "run", "name": name})
        if text.startswith("[ROUTINE"):
            self.run_text(text)
            self._say(f"▶ Running {name}…")
        else:
            self._say(text)
        self.refresh(force=True)

    def _delete_routine(self, name: str) -> None:
        from actions.routines import routine
        self._say(routine({"action": "delete", "name": name}))
        self.refresh(force=True)

    def _save_routine(self) -> None:
        from actions.routines import routine
        p = {"action": "create", "name": self._r_name.text(), "steps": self._r_steps.text()}
        if self._r_time.text().strip():
            p["time"] = self._r_time.text().strip()
        msg = routine(p)
        self._say(msg.split(" Say ")[0])
        if msg.startswith("Saved"):
            for w in (self._r_name, self._r_steps, self._r_time):
                w.clear()
        self.refresh(force=True)
