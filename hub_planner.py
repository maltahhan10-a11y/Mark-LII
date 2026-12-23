"""PLANNER: timers, alarms, focus, stopwatch and routines -- one tab.

Everything the voice can do with core.scheduler and actions.routines, with
buttons: live countdown dials (pause, +1 min, cancel), one line that
understands "10m pasta", "7:30 weekdays wake up" or "focus 50/10", a
stopwatch, the alarm list and your routines with Run.

Cost: repaints at 10 Hz only while the tab is on screen and something is
counting; lists are rebuilt only when the schedule actually changes.
"""
from __future__ import annotations

import re
import time

from PyQt6.QtCore import QRectF, Qt, QTimer
from PyQt6.QtGui import QColor, QPainter, QPen
from PyQt6.QtWidgets import (QGridLayout, QHBoxLayout, QScrollArea, QVBoxLayout, QWidget)

from core import scheduler as sch
import theme
from hub_cards import C, FlowLayout, GlassCard, button, icon_button, label, line_edit, scroll_qss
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
    """One running countdown: a ring of the time left around the figures."""

    def __init__(self, item_id: str, view, parent=None):
        super().__init__(parent)
        self.item_id, self.view = item_id, view
        self.setFixedSize(176, 214)
        lay = QVBoxLayout(self); lay.setContentsMargins(10, 158, 10, 10)
        row = QHBoxLayout(); row.setSpacing(4)
        self.b_pause = icon_button("pause", "Pause", 28); self.b_more = button("+1 min", "quiet", h=28); self.b_x = icon_button("x", "Cancel", 28)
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
        col = QColor(c.ACC if urgent else c.PRI)
        p = QPainter(self); p.setRenderHint(QPainter.RenderHint.Antialiasing)
        cx, cy, R = self.width() / 2, 84, 62
        box = QRectF(cx - R, cy - R, 2 * R, 2 * R)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor(c.BAR_BG), 5)); p.drawEllipse(box)
        p.setPen(QPen(col if not paused else QColor(c.TEXT_DIM), 5, cap=Qt.PenCapStyle.RoundCap))
        p.drawArc(box, 90 * 16, int(-frac_left * 360 * 16))
        p.setPen(QColor(c.WHITE)); p.setFont(F(17, display=True))
        p.drawText(QRectF(0, cy - 18, self.width(), 30), Qt.AlignmentFlag.AlignCenter, sch.clock_text(rem))
        name = ("Focus, " + it.data.get("phase", "work").replace("_", " ")) if it.kind == "focus" else it.label
        p.setPen(QColor(c.TEXT_MED)); p.setFont(F(8.5))
        p.drawText(QRectF(8, cy + 14, self.width() - 16, 18), Qt.AlignmentFlag.AlignCenter,
                   p.fontMetrics().elidedText("Paused" if paused else name, Qt.TextElideMode.ElideRight, 96))
        p.end()
        if paused != getattr(self, "_shown_paused", None):
            self._shown_paused = paused
            theme.set_icon(self.b_pause, "play" if paused else "pause", "TEXT_MED", 16)


class Row(GlassCard):
    """A list row: icon, title, detail, and buttons on the right."""

    def __init__(self, icon: str, title: str, detail: str, buttons):
        super().__init__()
        self.setFixedHeight(54)
        lay = QHBoxLayout(self); lay.setContentsMargins(14, 6, 10, 6); lay.setSpacing(10)
        g = label(""); g.setFixedWidth(18); theme.set_icon(g, icon, "TEXT_MED", 16)
        lay.addWidget(g)
        col = QVBoxLayout(); col.setSpacing(0)
        col.addWidget(label(title, 9.5, color=C().WHITE))
        col.addWidget(label(detail, 8.5, color=C().TEXT_DIM))
        lay.addLayout(col, 1)
        for text, cb, kind in buttons:
            b = icon_button(text, "Delete", 28) if kind == "icon" else button(text, kind=kind, h=28)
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
        root = QVBoxLayout(body); root.setContentsMargins(22, 14, 22, 18); root.setSpacing(12)

        top = QHBoxLayout()
        top.addWidget(label("Planner", 14, display=True, color=c.WHITE))
        top.addStretch()
        self._clock = label("", 9, color=c.TEXT_DIM)
        top.addWidget(self._clock)
        root.addLayout(top)

        # quick add
        qa = QHBoxLayout(); qa.setSpacing(6)
        self._quick = line_edit("Add anything: 10m pasta, 7:30 weekdays wake up, focus 50/10")
        self._quick.returnPressed.connect(self._add_quick)
        qa.addWidget(self._quick, 1)
        add = button("Add", kind="solid", h=34); add.clicked.connect(self._add_quick); qa.addWidget(add)
        root.addLayout(qa)
        chip_box = QWidget(); chips = FlowLayout(chip_box, spacing=6)
        for text, secs in (("1 min", 60), ("5 min", 300), ("10 min", 600), ("25 min", 1500), ("1 hour", 3600)):
            b = button(text, h=30); b.clicked.connect(lambda _=False, s=secs: self._timer(s, "")); chips.addWidget(b)
        f = button("Focus 25/5", h=30, icon="target"); f.clicked.connect(lambda: self._focus(25, 5)); chips.addWidget(f)
        self._hint = label("", 8.5, color=c.TEXT_MED, wrap=True); self._hint.hide()
        root.addWidget(chip_box)
        root.addWidget(self._hint)

        # now: dials
        root.addWidget(self._section("Now"))
        self._dial_row = QHBoxLayout(); self._dial_row.setSpacing(10)
        self._empty = label("Nothing counting down. Pick a chip above, or say “set a timer for 10 minutes”.", 8.5,
                            color=c.TEXT_DIM, wrap=True)
        self._dial_row.addWidget(self._empty, 1); self._dial_row.addStretch()
        root.addLayout(self._dial_row)

        # stopwatch
        sw = GlassCard(); sw.setFixedHeight(58)
        swl = QHBoxLayout(sw); swl.setContentsMargins(16, 6, 12, 6); swl.setSpacing(8)
        swl.addWidget(label("Stopwatch", 9.5, color=c.TEXT))
        self._sw = label("00:00.0", 14, display=True, color=c.WHITE)
        swl.addWidget(self._sw, 1)
        self._sw_go = button("Start", h=30); self._sw_lap = button("Lap", "quiet", h=30); self._sw_reset = button("Reset", "quiet", h=30)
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
        cols.addWidget(self._section("Alarms and schedule"), 0, 0)
        cols.addWidget(self._section("Routines"), 0, 1)
        self._alarms = QVBoxLayout(); self._alarms.setSpacing(6)
        self._routines = QVBoxLayout(); self._routines.setSpacing(6)
        aw, rw = QWidget(), QWidget()
        aw.setLayout(self._alarms); rw.setLayout(self._routines)
        cols.addWidget(aw, 1, 0, Qt.AlignmentFlag.AlignTop); cols.addWidget(rw, 1, 1, Qt.AlignmentFlag.AlignTop)
        cols.setColumnStretch(0, 1); cols.setColumnStretch(1, 1)
        aw.setMinimumWidth(1); rw.setMinimumWidth(1)         # share the width evenly, however long a line is
        root.addLayout(cols)

        # new routine
        nr = GlassCard()
        nl = QVBoxLayout(nr); nl.setContentsMargins(14, 10, 14, 12); nl.setSpacing(6)
        nl.addWidget(label("New routine", 10, display=True, color=c.WHITE))
        row = QHBoxLayout(); row.setSpacing(6)
        self._r_name = line_edit("Name, such as study mode")
        self._r_time = line_edit("Time (optional)"); self._r_time.setMaximumWidth(190)
        save = button("Save", kind="solid", h=34); save.clicked.connect(self._save_routine)
        row.addWidget(self._r_name, 1); row.addWidget(self._r_time); row.addWidget(save)
        nl.addLayout(row)
        self._r_steps = line_edit("Steps, separated by ;  such as open Notes; volume 20")
        self._r_steps.returnPressed.connect(self._save_routine)
        nl.addWidget(self._r_steps)
        root.addWidget(nr)
        root.addStretch()

        self._tick = QTimer(self); self._tick.timeout.connect(self._step)

    @staticmethod
    def _section(text: str):
        w = label(text, 10, display=True, color=C().WHITE)
        w.setContentsMargins(0, 8, 0, 0)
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
        self._clock.setText(time.strftime("%A, %H:%M"))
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
            rep = f", {i.repeat}" if i.repeat else ""
            self._alarms.addWidget(Row("alarm-clock" if i.kind == "alarm" else "repeat", i.label, f"{when}{rep}",
                                       [("trash-2", lambda _=False, k=i.id: (s.cancel(k), self.refresh(force=True)), "icon")]))
        if not sched:
            self._alarms.addWidget(label("No alarms. Try “7:30 weekdays wake up” above.", 8.5, color=C().TEXT_DIM, wrap=True))

        self._clear(self._routines)
        from actions import routines as rt
        data = rt._load()
        for key, r in sorted(data.items()):
            title = r.get("title") or key
            n = len(r.get("steps", []))
            self._routines.addWidget(Row("repeat", title, f"{n} step{'s' * (n != 1)}",
                                         [("Run", lambda _=False, n=key: self._run_routine(n), "ghost"),
                                          ("trash-2", lambda _=False, n=key: self._delete_routine(n), "icon")]))
        if not data:
            self._routines.addWidget(label("No routines yet. Make one below, or say “make a routine called study mode”.", 8.5,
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
        self._hint.show()
        QTimer.singleShot(4000, lambda: self._hint.text() == text and self._hint.hide())

    def _timer(self, secs: float, label_: str) -> None:
        it = sch.get().add_timer(secs, label_)
        self._say(f"{it.label}: {sch.fmt_duration(secs)}")
        self.refresh(force=True)

    def _focus(self, work: int, brk: int) -> None:
        sch.get().start_focus(work, brk)
        self._say(f"Focus {work}/{brk} started")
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
            self._say(f"{it.label}: {time.strftime('%a %H:%M', time.localtime(it.due))}"
                      + (f", {it.repeat}" if it.repeat else ""))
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
            self._say(f"Running {name}")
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
