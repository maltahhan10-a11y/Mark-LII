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
from PyQt6.QtWidgets import (QGridLayout, QHBoxLayout, QLabel, QScrollArea, QVBoxLayout, QWidget)

from core import scheduler as sch
import hub_theme as T
from hub_cards import C, Card, button, icon_button, label, line_edit, scroll_qss, set_icon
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


class Dial(Card):
    """One running countdown: the time left as an arc, and in figures."""

    def __init__(self, item_id: str, view, parent=None):
        super().__init__(parent)
        self.item_id, self.view = item_id, view
        self.setFixedSize(184, 222)
        lay = QVBoxLayout(self); lay.setContentsMargins(12, 178, 12, 10)
        row = QHBoxLayout(); row.setSpacing(4)
        self.b_pause = icon_button("pause", "Pause", 30); self.b_more = button("+1 min", "quiet", h=30); self.b_x = icon_button("x", "Cancel", 30)
        row.addWidget(self.b_pause); row.addWidget(self.b_more, 1); row.addWidget(self.b_x)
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
        rem = it.remaining(sch.get().clock())
        left = max(0.0, min(1.0, rem / max(it.duration, 1)))
        paused = it.paused_left is not None
        col = QColor(c.ACC2 if rem < 10.5 and not paused else c.TEXT_DIM if paused else c.PRI)
        p = QPainter(self); p.setRenderHint(QPainter.RenderHint.Antialiasing)
        cx, cy, R = self.width() / 2, 92, 68
        box = QRectF(cx - R, cy - R, 2 * R, 2 * R)
        p.setPen(QPen(QColor(c.BAR_BG), 5)); p.drawEllipse(box)
        pen = QPen(col, 5); pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(pen); p.drawArc(box, 90 * 16, int(-left * 360 * 16))
        p.setPen(QColor(c.TEXT)); p.setFont(F(18, 600))
        p.drawText(QRectF(0, cy - 22, self.width(), 32), Qt.AlignmentFlag.AlignCenter, sch.clock_text(rem))
        name = ("Focus" if it.data.get("phase", "work") == "work" else "Break") if it.kind == "focus" else it.label
        p.setPen(QColor(c.TEXT_MED)); p.setFont(F(8))
        p.drawText(QRectF(cx - R + 12, cy + 10, 2 * R - 24, 18), Qt.AlignmentFlag.AlignCenter,
                   "Paused" if paused else p.fontMetrics().elidedText(name, Qt.TextElideMode.ElideRight, int(2 * R - 30)))
        p.end()
        want = "play" if paused else "pause"
        if self.b_pause._icon[0] != want:
            set_icon(self.b_pause, want, "TEXT_MED", 16); self.b_pause.setToolTip("Carry on" if paused else "Pause")


class Row(Card):
    """A list row: glyph, title, detail, and buttons on the right."""

    def __init__(self, glyph: str, title: str, detail: str, buttons):
        super().__init__()
        self.setFixedHeight(T.pad(54))
        lay = QHBoxLayout(self); lay.setContentsMargins(14, 6, 10, 6); lay.setSpacing(10)
        from hub_icons import PREFIX, is_icon, pixmap
        if is_icon(glyph):
            g = QLabel(); g.setPixmap(pixmap(glyph[len(PREFIX):], C().TEXT_MED, 16)); g.setStyleSheet("background: transparent;")
        else:
            g = label(glyph, 12)
        g.setFixedWidth(20)
        lay.addWidget(g)
        col = QVBoxLayout(); col.setSpacing(0)
        col.addWidget(label(title, 9, weight=500))
        col.addWidget(label(detail, 8, "TEXT_DIM"))
        lay.addLayout(col, 1)
        for text, cb, kind in buttons:
            b = button(text, kind="quiet" if kind == "ghost" else kind, h=28)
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
        self.setObjectName("Planner"); self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        T.css(self, lambda: f"QWidget#Planner {{ background: {T.C.BG}; }}")
        outer = QVBoxLayout(self); outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea(); scroll.setWidgetResizable(True); T.css(scroll, scroll_qss)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        outer.addWidget(scroll)
        body = QWidget(); scroll.setWidget(body)
        root = QVBoxLayout(body); root.setContentsMargins(T.pad(28), T.pad(22), T.pad(28), T.pad(22)); root.setSpacing(T.pad(12))

        top = QHBoxLayout()
        top.addWidget(label("Planner", 15, weight=600))
        top.addStretch()
        self._hint = label("", 8.5, "TEXT_MED")
        top.addWidget(self._hint)
        root.addLayout(top)

        # quick add
        qa = QHBoxLayout(); qa.setSpacing(8)
        self._quick = line_edit("Try “10m pasta”, “7:30 weekdays wake up” or “focus 50/10”", 38)
        self._quick.returnPressed.connect(self._add_quick)
        qa.addWidget(self._quick, 1)
        add = button("Add", kind="solid", h=38); add.clicked.connect(self._add_quick); qa.addWidget(add)
        root.addLayout(qa)
        chips = QHBoxLayout(); chips.setSpacing(6)
        for text, secs in (("1 min", 60), ("5 min", 300), ("10 min", 600), ("25 min", 1500), ("1 hour", 3600)):
            b = button(text, h=28); b.clicked.connect(lambda _=False, s=secs: self._timer(s, "")); chips.addWidget(b)
        f = button("Focus 25/5", h=28, icon="target"); f.clicked.connect(lambda: self._focus(25, 5)); chips.addWidget(f)
        chips.addStretch()
        root.addLayout(chips)

        # now: dials
        root.addWidget(self._section("Counting down"))
        self._dial_row = QHBoxLayout(); self._dial_row.setSpacing(12)
        self._empty = label("Nothing yet.", 8.5, "TEXT_DIM")
        self._dial_row.addWidget(self._empty); self._dial_row.addStretch()
        root.addLayout(self._dial_row)

        # stopwatch
        sw = Card(); sw.setFixedHeight(T.pad(64))
        swl = QHBoxLayout(sw); swl.setContentsMargins(18, 6, 14, 6); swl.setSpacing(8)
        swl.addWidget(label("Stopwatch", 9, "TEXT_MED")); swl.addSpacing(14)
        self._sw = label("00:00.0", 16, weight=600)
        swl.addWidget(self._sw, 1)
        self._sw_go = button("Start", kind="solid", h=30); self._sw_lap = button("Lap", h=30); self._sw_reset = button("Reset", "quiet", h=30)
        for b in (self._sw_go, self._sw_lap, self._sw_reset):
            swl.addWidget(b)
        self._sw_go.clicked.connect(self._sw_toggle)
        self._sw_lap.clicked.connect(lambda: (sch.get().stopwatch_lap(), self.refresh(force=True)))
        self._sw_reset.clicked.connect(lambda: (sch.get().stopwatch_reset(), self.refresh(force=True)))
        root.addWidget(sw)
        self._laps = label("", 8.5, "TEXT_DIM", wrap=True)
        root.addWidget(self._laps)

        # alarms + routines side by side
        cols = QGridLayout(); cols.setHorizontalSpacing(T.pad(22)); cols.setVerticalSpacing(8)
        cols.addWidget(self._section("Alarms and schedule"), 0, 0)
        cols.addWidget(self._section("Routines"), 0, 1)
        self._alarms = QVBoxLayout(); self._alarms.setSpacing(6); self._alarms.setContentsMargins(0, 0, 0, 0)
        self._routines = QVBoxLayout(); self._routines.setSpacing(6); self._routines.setContentsMargins(0, 0, 0, 0)
        aw, rw = QWidget(), QWidget()
        aw.setLayout(self._alarms); rw.setLayout(self._routines)
        cols.addWidget(aw, 1, 0, Qt.AlignmentFlag.AlignTop); cols.addWidget(rw, 1, 1, Qt.AlignmentFlag.AlignTop)
        cols.setColumnStretch(0, 1); cols.setColumnStretch(1, 1)
        root.addLayout(cols)

        # new routine
        root.addWidget(self._section("New routine"))
        row = QHBoxLayout(); row.setSpacing(8)
        self._r_name = line_edit("Name, like “study mode”")
        self._r_time = line_edit("Time, if any: 07:30"); self._r_time.setFixedWidth(190)
        save = button("Save", h=34); save.clicked.connect(self._save_routine)
        row.addWidget(self._r_name, 1); row.addWidget(self._r_time); row.addWidget(save)
        root.addLayout(row)
        self._r_steps = line_edit("Steps, with ; between them: open Notes; set volume to 20; focus mode")
        self._r_steps.returnPressed.connect(self._save_routine)
        root.addWidget(self._r_steps)
        root.addStretch()

        self._tick = QTimer(self); self._tick.timeout.connect(self._step)

    @staticmethod
    def _section(text: str):
        w = label(text, 9, "TEXT_MED", weight=500)
        w.setContentsMargins(0, T.pad(8), 0, 0)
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
        s = sch.get()
        e = s.stopwatch_elapsed()
        m, sec = divmod(e, 60)
        self._sw.setText(f"{int(m):02d}:{sec:04.1f}")
        self._sw_go.setText("Stop" if s.stopwatch["start"] else "Start")
        self._n = getattr(self, "_n", 0) + 1
        if self._n % 5 == 0:                          # an arc moves by the second, not ten times in it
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
            self._alarms.addWidget(Row(glyph, i.label if i.kind == "alarm" else f"Routine: {i.label}", f"{when}{rep}",
                                       [("Cancel", lambda _=False, k=i.id: (s.cancel(k), self.refresh(force=True)), "ghost")]))
        if not sched:
            self._alarms.addWidget(label("No alarms.", 8.5, "TEXT_DIM"))

        self._clear(self._routines)
        from actions import routines as rt
        data = rt._load()
        for key, r in sorted(data.items()):
            title = r.get("title") or key
            self._routines.addWidget(Row("icon:play", title, f"{len(r.get('steps', []))} steps, run {r.get('runs', 0)} times",
                                         [("Run", lambda _=False, n=key: self._run_routine(n), "solid"),
                                          ("Delete", lambda _=False, n=key: self._delete_routine(n), "ghost")]))
        if not data:
            self._routines.addWidget(label("No routines yet. Make one below, or just say it.", 8.5, "TEXT_DIM", wrap=True))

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
