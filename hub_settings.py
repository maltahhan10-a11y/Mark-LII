"""Settings, Memory, Plugins, Audio and Phone, plus the two sheets that stop everything.

There is nothing to apply: a change shows at once and is saved as it is made.
The two exceptions say so, because they reconnect the voice: a different
microphone or speaker, and the parts of the voice style the model has to be told.
"""
from __future__ import annotations

import time

from PyQt6.QtCore import QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QPainter, QPen, QPixmap
from PyQt6.QtWidgets import (QAbstractButton, QColorDialog, QComboBox, QHBoxLayout, QLabel, QLineEdit, QListWidget,
                             QStackedWidget, QVBoxLayout, QWidget)

import hub_theme as T
from hub_cards import FlowLayout, Page, Segments, Switch, button, icon_button, label, line_edit, row, rule, slider
from hub_fonts import F, fit


# ── appearance ──────────────────────────────────────────────────────────────
class ThemeTile(QAbstractButton):
    """A theme, shown as the hub would look in it."""

    def __init__(self, key: str):
        super().__init__()
        self.key = key
        self.setFixedSize(164, 112); self.setCheckable(True); self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAccessibleName(T.NAMES[key])

    def paintEvent(self, _):
        m, on = T.palette(self.key), self.isChecked()
        p = QPainter(self); p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(1.5, 1.5, self.width() - 3, 82)
        p.setPen(QPen(QColor(T.C.PRI if on else T.C.TEXT_DIM if self.underMouse() else T.C.BORDER), 2 if on else 1))
        p.setBrush(QColor(m["BG"])); p.drawRoundedRect(r, 7, 7)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(m["DARK"])); p.drawRect(QRectF(r.left() + 2, r.top() + 8, 30, r.height() - 12))
        for i in range(4):
            p.setBrush(QColor(m["PRI"] if i == 0 else m["BORDER_B"])); p.drawRoundedRect(QRectF(r.left() + 8, r.top() + 16 + i * 11, 18 - i % 2 * 4, 3.5), 1.7, 1.7)
        p.setBrush(Qt.BrushStyle.NoBrush); p.setPen(QPen(QColor(m["PRI"]), 2.4)); p.drawEllipse(QRectF(r.left() + 56, r.top() + 24, 32, 32))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(m["PANEL"])); p.drawRoundedRect(QRectF(r.right() - 48, r.top() + 10, 40, r.height() - 20), 3, 3)
        for i, (k, w) in enumerate((("TEXT", 26), ("TEXT_MED", 30), ("TEXT_DIM", 20))):
            p.setBrush(QColor(m[k])); p.drawRoundedRect(QRectF(r.right() - 43, r.top() + 18 + i * 9, w, 3), 1.5, 1.5)
        p.setFont(F(8.5, 500 if on else None)); p.setPen(QColor(T.C.TEXT if on else T.C.TEXT_MED))
        p.drawText(QRectF(2, 88, self.width() - 4, 22), Qt.AlignmentFlag.AlignVCenter, T.NAMES[self.key])
        p.end()


class Dot(QAbstractButton):
    """A colour to pick. `colour` "" is "whatever the theme uses"."""

    def __init__(self, colour: str, tip: str, plus: bool = False):
        super().__init__()
        self.colour, self._plus = colour, plus
        self.setFixedSize(30, 30); self.setCheckable(not plus); self.setToolTip(tip); self.setAccessibleName(tip)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def paintEvent(self, _):
        p = QPainter(self); p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(5, 5, -5, -5)
        if self._plus:
            import hub_icons
            p.setPen(QPen(QColor(T.C.BORDER_B), 1)); p.drawEllipse(r)
            hub_icons.paint(p, "plus", r.adjusted(4, 4, -4, -4), QColor(T.C.TEXT_MED))
        else:
            p.setPen(Qt.PenStyle.NoPen); p.setBrush(QColor(self.colour)); p.drawEllipse(r)
            if self.isChecked():
                p.setBrush(Qt.BrushStyle.NoBrush); p.setPen(QPen(QColor(T.C.TEXT), 1.6)); p.drawEllipse(r.adjusted(-3.5, -3.5, 3.5, 3.5))
        p.end()


class AppearancePage(Page):
    def __init__(self, win, parent=None):
        super().__init__("Appearance", "", width=700, parent=parent)
        self._win = win
        self.section("Theme")
        box = QWidget(); box.setStyleSheet("background: transparent;"); fl = FlowLayout(box, 12)
        self._tiles = []
        for key in T.THEMES:
            t = ThemeTile(key); t.setChecked(key == T.look["theme"]); t.clicked.connect(lambda _c=False, k=key: self._theme(k))
            fl.addWidget(t); self._tiles.append(t)
        self.add(box)
        self._accents = QWidget(); self._accents.setStyleSheet("background: transparent;")
        self._al = QHBoxLayout(self._accents); self._al.setContentsMargins(0, 0, 0, 0); self._al.setSpacing(2)
        self.add(row("Accent", "Used for what is selected or live, and for the reactor's light.", self._accents))
        self._fill_accents()

        self.section("Text and spacing")
        self._seg("Text size", "", "scale", ((.9, "Small"), (1.0, "Default"), (1.15, "Large"), (1.3, "Larger")))
        self._seg("Typeface", "", "font", (("system", "San Francisco"), ("rajdhani", "Rajdhani")))
        self._seg("Spacing", "Applies as panels open.", "density", (("comfortable", "Comfortable"), ("compact", "Compact")))
        self._seg("Corners", "", "corners", (("square", "Square"), ("soft", "Soft"), ("round", "Round")))

        self.section("Layout")
        self._seg("Conversation", "Which side it sits on. Ctrl+] hides it.", "side", (("left", "Left"), ("right", "Right")))
        s = Switch(bool(T.look["labels"]), "Sidebar names"); s.toggled.connect(lambda v: win.set_look(labels=v))
        self.add(row("Names in the sidebar", "Off leaves only the icons.", s))

        self.section("Reactor")
        self._seg("Behind it", "", "backdrop", (("clean", "Plain"), ("grid", "Grid")))
        import overlay
        g = Segments([("exploded", "Helix Core"), ("clean", "Clean"), ("full", "Full")], overlay.hud_style()); g.picked.connect(lambda v: win._apply_control("hud_style", v))
        self.add(row("Detail", "The Helix Core is twelve moving layers; say \"show me the core\" to open it up. Clean keeps the housing, coils, core and one ring.", g))
        self._wind = QWidget(); self._wind.setStyleSheet("background: transparent;"); self._wl = QHBoxLayout(self._wind); self._wl.setContentsMargins(0, 0, 0, 0)
        self.add(row("Cell windings", "What the Helix Core's eighteen glass cells are wound with.", self._wind))
        self._parts = QWidget(); self._parts.setStyleSheet("background: transparent;")
        self._pl = QHBoxLayout(self._parts); self._pl.setContentsMargins(0, 0, 0, 0); self._pl.setSpacing(6)
        self.add(row("Materials", "For the Clean and Full looks: copper coils, brass fittings, steel housing, drum.", self._parts))
        self._fill_parts()

        self.section("Movement")
        self._seg("Animation", "Calm keeps the reactor still unless something happens. macOS Reduce Motion does this too.",
                  "motion", (("full", "Full"), ("calm", "Calm")))
        self.add(row("Start again", "Back to the Graphite theme and its defaults.", self._reset_button()))
        self.finish()

    def _reset_button(self):
        b = button("Reset appearance"); b.clicked.connect(self._reset)
        return b

    def _reset(self) -> None:
        from memory.config_manager import REACTOR_DEFAULTS
        self._win.set_look(**T.DEFAULTS)
        self._set_parts(dict(REACTOR_DEFAULTS))
        self._win.reload_panel("settings")

    def _seg(self, title, detail, key, options) -> None:
        cur = T.look[key]
        if key == "scale":
            cur = min((v for v, _t in options), key=lambda v: abs(v - float(cur)))
        g = Segments(options, cur); g.picked.connect(lambda v: self._win.set_look(**{key: v}))
        self.add(row(title, detail, g))

    def _theme(self, key: str) -> None:
        for t in self._tiles:
            t.setChecked(t.key == key)
        self._win.set_look(theme=key, accent="")
        self._fill_accents()

    @staticmethod
    def _empty(lay) -> None:
        while lay.count():
            it = lay.takeAt(0)
            if it.widget():
                it.widget().hide(); it.widget().deleteLater()

    def _fill_accents(self) -> None:
        self._empty(self._al)
        own, cur = T.THEMES[T.look["theme"]][-1], T.look["accent"]
        shown = [own] + [a for a in T.ACCENTS if a != own]
        if cur and cur not in shown:
            shown.append(cur)
        for a in shown:
            d = Dot(a, "The theme's own accent" if a == own else a); d.setChecked((cur or own) == a)
            d.clicked.connect(lambda _c=False, a=a: self._accent("" if a == own else a))
            self._al.addWidget(d)
        plus = Dot("", "Any other colour", plus=True); plus.clicked.connect(self._custom)
        self._al.addWidget(plus)

    def _accent(self, hexc: str) -> None:
        self._win.set_look(accent=hexc)
        self._fill_accents()

    def _custom(self) -> None:
        c = QColorDialog.getColor(QColor(T.C.PRI), self, "Accent colour")
        if c.isValid():
            self._accent(c.name().lower())

    WINDINGS = (("copper", "Copper"), ("titanium", "Blued titanium"))

    def _fill_parts(self) -> None:
        from memory.config_manager import REACTOR_PARTS, get_reactor_colors
        self._empty(self._pl); self._empty(self._wl)
        cur = get_reactor_colors()
        g = Segments(self.WINDINGS, cur["winding"]); g.picked.connect(lambda v: self._set_parts({**get_reactor_colors(), "winding": v}, False))
        self._wl.addWidget(g)
        for part in REACTOR_PARTS:
            d = Dot(cur[part], part.title()); d.setCheckable(False)
            d.clicked.connect(lambda _c=False, k=part: self._pick_part(k))
            self._pl.addWidget(d)

    def _pick_part(self, part: str) -> None:
        from memory.config_manager import get_reactor_colors
        cur = get_reactor_colors()
        c = QColorDialog.getColor(QColor(cur[part]), self, f"{part.title()} colour")
        if c.isValid():
            self._set_parts({**cur, part: c.name().lower()})

    def _set_parts(self, parts: dict, again: bool = True) -> None:
        import overlay
        from memory.config_manager import save_reactor_colors
        save_reactor_colors(parts)
        overlay.set_reactor_colors_live(parts)            # the orb and the hub pick it up
        if again:                                         # not from the windings' own buttons: that would delete the one being pressed
            self._fill_parts()


# ── assistant and voice ─────────────────────────────────────────────────────
class AssistantPage(Page):
    _STYLE = (
        ("speed", "Speed", 75, 140, lambda v: f"{v / 100:.2f}×"),
        ("passion", "Warmth", 0, 100, lambda v: "Deadpan" if v <= 15 else "Calm" if v <= 40 else "Warm" if v <= 70 else "Passionate"),
        ("robotic", "Character", 0, 100, lambda v: "Human" if v <= 1 else f"Robotic {v}%"),
        ("accent", "British accent", 0, 100, lambda v: "Neutral" if v <= 10 else "Light" if v <= 40 else "RP" if v <= 80 else "Strong"),
    )

    def __init__(self, win, cfg: dict, parent=None):
        super().__init__("Assistant", "", width=700, parent=parent)
        from core import voice_style as vs
        from memory.config_manager import JARVIS_VOICES, OTHER_VOICES, get_voice
        self._win, self._style0 = win, vs.get()
        self.section("Names")
        self._name = line_edit("JARVIS"); self._name.setText(cfg.get("assistant_name") or "JARVIS"); self._name.setFixedWidth(240)
        self._user = line_edit("Leave empty for “sir”"); self._user.setText(cfg.get("user_name") or ""); self._user.setFixedWidth(240)
        for e in (self._name, self._user):
            e.editingFinished.connect(lambda: win.set_identity(self._name.text(), self._user.text()))
        self.add(row("The assistant's name", "", self._name))
        self.add(row("What it calls you", "", self._user))
        self.section("Voice", "Changing the voice reconnects JARVIS for a moment. The conversation is kept.")
        self._voices = []
        for names, what in ((JARVIS_VOICES, "Calm, British delivery"), (OTHER_VOICES, "General")):
            self.col.addWidget(label(what, 8, "TEXT_DIM"))
            box = QWidget(); box.setStyleSheet("background: transparent;"); fl = FlowLayout(box, 8)
            for v in names:
                b = button(v); b.setCheckable(True); b.setChecked(v == get_voice())
                b.clicked.connect(lambda _c=False, v=v: self._voice(v)); fl.addWidget(b); self._voices.append(b)
            self.add(box)
        self.section("Delivery")
        self._sliders = {}
        for key, name, lo, hi, words in self._STYLE:
            box = QWidget(); box.setStyleSheet("background: transparent;"); h = QHBoxLayout(box); h.setContentsMargins(0, 0, 0, 0); h.setSpacing(12)
            val = label(words(int(round(self._style0[key] * (100 if key == "speed" else 1)))), 8.5, "TEXT_MED"); val.setFixedWidth(82)
            val.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            s = slider(lo, hi, int(round(self._style0[key] * (100 if key == "speed" else 1))))
            s.valueChanged.connect(lambda v, k=key, w=words, lab=val: (lab.setText(w(v)), self._moved(k, v)))
            h.addWidget(val); h.addWidget(s)
            self.add(row(name, "", box)); self._sliders[key] = s
        acts = QHBoxLayout(); acts.setSpacing(8)
        self._use = button("Use this delivery", "solid"); self._use.setEnabled(False); self._use.clicked.connect(self._save)
        hear = button("Hear it", icon="play"); hear.clicked.connect(self._test)
        back = button("Defaults", "quiet"); back.clicked.connect(self._defaults)
        for b in (self._use, hear, back):
            acts.addWidget(b)
        acts.addStretch(); self.col.addLayout(acts)
        self.finish()

    def _voice(self, name: str) -> None:
        for b in self._voices:
            b.setChecked(b.text().strip() == name)
        self._win.set_voice(name)

    def _values(self) -> dict:
        return {k: (s.value() / 100 if k == "speed" else s.value()) for k, s in self._sliders.items()}

    def _moved(self, key: str, v: int) -> None:
        if key in ("speed", "robotic"):                    # done to the sound itself, so it is live at once
            from core import voice_style as vs
            vs.set_live(**{key: v / 100 if key == "speed" else v})
        self._use.setEnabled(any(abs(a - self._style0[k]) > (.004 if k == "speed" else .5) for k, a in self._values().items()))

    def _defaults(self) -> None:
        from core import voice_style as vs
        for k, s in self._sliders.items():
            s.setValue(int(round(vs.DEFAULTS[k] * (100 if k == "speed" else 1))))

    def _test(self) -> None:
        self._win._tell("Say exactly this one sentence and nothing else: 'Good evening, sir. All systems are online, and I must say, "
                        "it is a pleasure to be of service.'")

    def _save(self) -> None:
        from core import voice_style as vs
        new = vs.save(self._values())
        told = any(abs(new[k] - self._style0[k]) > .5 for k in ("passion", "accent"))
        self._style0 = dict(new); self._use.setEnabled(False)
        if told:                                            # the model has to hear about these: rebuild the session
            self._win.rebuild_voice("Voice style changed")

    def unload(self) -> None:
        if hasattr(self, "_sliders"):
            from core import voice_style as vs
            vs.set_live(**self._style0)                     # leaving without "use": undo what was only being tried


class PanelsPage(Page):
    def __init__(self, win, cfg: dict, parent=None):
        super().__init__("Panels", "A panel uses memory and the graphics chip only while it is open.", width=700, parent=parent)
        self.section("Saving memory")
        g = Segments([(60, "1 min"), (300, "5 min"), (900, "15 min"), (0, "Never")], int(cfg.get("ui_panel_sleep", 300)))
        g.picked.connect(win.set_panel_sleep)
        self.add(row("Put background panels to sleep after", "The tab stays. Its page is thrown away and opens fresh.", g))
        self.section("Opening")
        g = Segments([("tab", "As a tab"), ("window", "In its own window")], cfg.get("ui_open_in", "tab"))
        g.picked.connect(lambda v: win._save_key("ui_open_in", v))
        self.add(row("Open panels", "Drag a tab down, or right-click it, to move one either way.", g))
        s = Switch(bool(cfg.get("ui_restore_tabs", False)), "Reopen tabs")
        s.toggled.connect(lambda v: win._save_key("ui_restore_tabs", bool(v)))
        self.add(row("Reopen last time's tabs", "Off starts with the overview alone, which is quicker.", s))
        self.finish()


class SettingsPage(QWidget):
    """A list on the left, one page of it on the right. Pages are made as they are opened."""
    PAGES = (("appearance", "Appearance"), ("assistant", "Assistant"), ("controls", "Hotkeys and switches"), ("panels", "Panels"))

    def __init__(self, win, first: str = "appearance", parent=None):
        super().__init__(parent)
        self._win = win
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True); self.setObjectName("Settings")
        T.css(self, lambda: f"QWidget#Settings {{ background: {T.C.BG}; }}")
        h = QHBoxLayout(self); h.setContentsMargins(0, 0, 0, 0); h.setSpacing(0)
        self._list = QListWidget(); self._list.setFixedWidth(208); fit(self._list, 9)
        T.css(self._list, lambda: f"QListWidget {{ background: {T.C.BG}; border: none; border-right: 1px solid {T.C.BORDER}; padding: 22px 12px; outline: 0; }}"
                                  f"QListWidget::item {{ color: {T.C.TEXT_MED}; padding: 8px 10px; margin: 1px 0; border-radius: {T.radius('s')}px; }}"
                                  f"QListWidget::item:hover {{ background: {T.C.PANEL}; }}"
                                  f"QListWidget::item:selected {{ background: {T.C.PANEL2}; color: {T.C.TEXT}; }}")
        for _k, name in self.PAGES:
            self._list.addItem(name)
        self._stack = QStackedWidget()
        h.addWidget(self._list); h.addWidget(self._stack, 1)
        self._made: dict[int, QWidget] = {}
        self._list.currentRowChanged.connect(self._show)
        self._list.setCurrentRow([k for k, _n in self.PAGES].index(first))

    def _show(self, i: int) -> None:
        if i not in self._made:
            key, cfg = self.PAGES[i][0], T.read_config()
            if key == "appearance":
                w = AppearancePage(self._win)
            elif key == "assistant":
                w = AssistantPage(self._win, cfg)
            elif key == "panels":
                w = PanelsPage(self._win, cfg)
            else:
                from hub_controls import ControlsPage
                w = ControlsPage(cfg, on_change=self._win._apply_control, on_record=self._win._recording_hotkey)
            self._made[i] = w; self._stack.addWidget(w)
        self._stack.setCurrentWidget(self._made[i])

    def unload(self) -> None:
        for w in self._made.values():
            if hasattr(w, "unload"):
                w.unload()


# ── memory ──────────────────────────────────────────────────────────────────
class MemoryPage(Page):
    """Everything JARVIS has stored about you, when it learned it, and a way to make it forget."""

    def __init__(self, parent=None):
        super().__init__("Memory", "", parent=parent)
        self._mode = "facts"
        seg = Segments([("facts", "Facts"), ("journal", "Journal")], "facts"); seg.picked.connect(self._pick)
        self.head.addWidget(seg, 0, Qt.AlignmentFlag.AlignTop)
        self._find = line_edit("Search"); self._find.textChanged.connect(lambda _t: self._fill())
        self.add(self._find)
        self._box = QVBoxLayout(); self._box.setSpacing(0); self.col.addLayout(self._box)
        self.finish()
        self._fill()

    def _pick(self, mode: str) -> None:
        self._mode = mode; self._fill()

    def _fill(self) -> None:
        AppearancePage._empty(self._box)
        want = self._find.text().strip().lower()
        (self._facts if self._mode == "facts" else self._journal)(want)

    def _facts(self, want: str) -> None:
        from memory.memory_manager import all_entries_for_ui
        rows = all_entries_for_ui()
        self.detail.setText(f"{len(rows)} facts, newest first. They stay on this Mac, in memory/long_term.json."); self.detail.show()
        hits = [r for r in rows if want in f"{r['key']} {r['value']} {r['category']}".lower()]
        for r in hits[:200]:
            rm = icon_button("trash-2", "Forget this", 28, "TEXT_DIM")
            rm.clicked.connect(lambda _c=False, c=r["category"], k=r["key"]: self._forget(c, k))
            detail = " · ".join(x for x in (r["category"].title(), r["updated"]) if x)
            self._box.addWidget(row(f"{r['key'].replace('_', ' ').capitalize()}: {r['value']}", detail, rm)); self._box.addWidget(rule())
        if not hits:
            self._box.addWidget(label("Nothing stored yet." if not rows else "Nothing matches.", 9, "TEXT_DIM"))

    def _journal(self, want: str) -> None:
        import html
        from datetime import datetime
        from memory import journal
        days = journal.days_for_ui(60)
        self.detail.setText(f"{len(days)} days. A short summary of each, written in the background. JARVIS reads it only when you ask about the past.")
        n = 0
        for iso, day in days:
            blob = f"{iso} {day.get('summary', '')} {' '.join(day.get('topics', []))}".lower()
            if want not in blob:
                continue
            try:
                when = datetime.strptime(iso, "%Y-%m-%d").strftime("%A %-d %B %Y")
            except ValueError:
                when = iso
            w = QWidget(); w.setStyleSheet("background: transparent;"); v = QVBoxLayout(w); v.setContentsMargins(0, 12, 0, 12); v.setSpacing(5)
            v.addWidget(label(when, 9.5, weight=500))
            if day.get("topics"):
                v.addWidget(label(" · ".join(day["topics"][:5]), 8, "TEXT_DIM", wrap=True))
            v.addWidget(label(html.unescape(day.get("summary", "")), 9, "TEXT_MED", wrap=True))
            for e in day.get("episodes", [])[-6:]:
                v.addWidget(label(f"{e.get('time', '')}  {e.get('summary', '')}", 8.5, "TEXT_DIM", wrap=True))
            self._box.addWidget(w); self._box.addWidget(rule()); n += 1
        if not n:
            self._box.addWidget(label("Nothing filed yet. The first entry appears a few minutes after a conversation." if not days else "Nothing matches.", 9, "TEXT_DIM", wrap=True))

    def _forget(self, category: str, key: str) -> None:
        from memory.memory_manager import forget
        forget(key, category)
        # On the next turn of the event loop: filling again deletes the very button that was clicked.
        QTimer.singleShot(0, self._fill)


# ── plugins ─────────────────────────────────────────────────────────────────
class PluginsPage(Page):
    def __init__(self, plugins: list[dict], parent=None):
        bad = sum(not p["valid"] for p in plugins)
        super().__init__("Plugins", f"{len(plugins)} found in the plugins folder" + (f", {bad} not working." if bad else "."), parent=parent)
        self._rows = []
        find = line_edit("Search"); find.textChanged.connect(self._filter); self.add(find)
        for p in sorted(plugins, key=lambda p: (p["valid"], p["name"])):
            if p["valid"]:
                s = Switch(bool(p["enabled"]), p["name"]); s.toggled.connect(lambda v, n=p["name"]: self._set(n, v))
                text = " ".join(str(p.get("description") or "").split())
                text = text if len(text) < 170 else text[:168].rsplit(" ", 1)[0] + "…"
            else:
                s, text = label("Not working", 8.5, "RED"), str(p.get("error") or "")[:200]
            w = row(p["name"].replace("_", " ").capitalize(), text, s)
            self.add(w); self._rows.append((f"{p['name']} {text}".lower(), w))
        if not plugins:
            self.add(label("Still loading. Open this tab again in a moment.", 9, "TEXT_DIM"))
        self.finish()

    def _filter(self, t: str) -> None:
        for blob, w in self._rows:
            w.setVisible(t.strip().lower() in blob)

    @staticmethod
    def _set(name: str, on: bool) -> None:
        from core import plugin_host
        from memory.config_manager import save_plugin_enabled
        save_plugin_enabled(name, on)
        if plugin_host.HOST is not None:                    # pages, displays and services follow at once
            plugin_host.HOST.set_enabled(name, on)


# ── audio ───────────────────────────────────────────────────────────────────
class AudioPage(Page):
    """Which microphone JARVIS hears with and which speakers it uses. "Can't hear me" is usually "listening to the webcam"."""
    picked = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__("Audio", "What JARVIS hears you with, and what it talks through.", width=700, parent=parent)
        from core.audio_devices import DEFAULT_LABEL, list_devices
        from memory.config_manager import get_input_device, get_output_device
        self._default, self._list = DEFAULT_LABEL, list_devices
        self._in = self._box("input", get_input_device()); self._out = self._box("output", get_output_device())
        self.add(row("Microphone", "", self._in)); self.add(row("Speakers", "", self._out))
        self._use = button("Use these", "solid"); self._use.clicked.connect(self._apply); self._use.setEnabled(False)
        self.add(row("", "This reconnects the voice for a moment. The conversation is kept.", self._use))
        for b in (self._in, self._out):
            b.currentIndexChanged.connect(lambda _i: self._use.setEnabled(self._changed()))
        self.finish()

    def _box(self, kind: str, current: str) -> QComboBox:
        b = QComboBox(); b.setFixedSize(290, 34); fit(b, 9)
        T.css(b, lambda: f"QComboBox {{ background: {T.C.PANEL}; color: {T.C.TEXT}; border: 1px solid {T.C.BORDER_B}; border-radius: {T.radius('s')}px; padding: 0 11px; }}"
                         f"QComboBox:hover {{ background: {T.C.PANEL2}; }} QComboBox::drop-down {{ border: none; width: 26px; }}"
                         f"QComboBox QAbstractItemView {{ background: {T.C.PANEL2}; color: {T.C.TEXT}; selection-background-color: {T.C.BORDER_B};"
                         f" border: 1px solid {T.C.BORDER_B}; padding: 4px; outline: 0; }}")
        b.addItem(self._default, "")
        for name in self._list(kind):
            b.addItem(name, name)
        i = b.findData(current) if current else 0
        if current and i < 0:                                # unplugged right now: show it, never quietly drop the choice
            b.addItem(f"{current} (not connected)", current); i = b.count() - 1
        b.setCurrentIndex(max(0, i))
        return b

    def _changed(self) -> bool:
        from memory.config_manager import get_input_device, get_output_device
        return (self._in.currentData() or "") != get_input_device() or (self._out.currentData() or "") != get_output_device()

    def _apply(self) -> None:
        from memory.config_manager import save_input_device, save_output_device
        if self._changed():
            save_input_device(self._in.currentData() or ""); save_output_device(self._out.currentData() or "")
            self._use.setEnabled(False)
            self.picked.emit()


# ── phone ───────────────────────────────────────────────────────────────────
class PhonePage(Page):
    """Pair a phone: scan, approve on this Mac, done."""
    LIFE_S = 600

    def __init__(self, new_key, parent=None):
        super().__init__("Phone", "Scan with the phone's camera, then approve it here with Touch ID.", width=560, parent=parent)
        self._new_key, self._until = new_key, 0.0
        self._qr = QLabel(); self._qr.setFixedSize(212, 212); self._qr.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._qr.setStyleSheet("background: #ffffff; color: #333333; border-radius: 10px; padding: 8px;")
        self.add(self._qr)
        self._left = self.add(label("", 8.5, "TEXT_DIM"))
        self.section("Without the camera", "Open the address on the phone and type the key.")
        self._url = label("", 9.5); self._url.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self._key = label("", 19, weight=600); self._key.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.add(self._url); self.add(self._key)
        b = button("New key", icon="refresh-cw"); b.clicked.connect(self.refresh)
        h = QHBoxLayout(); h.addWidget(b); h.addStretch(); self.col.addLayout(h)
        self.section("Orders from anywhere", "Text or talk to JARVIS from your phone while the Mac works at home.")
        from hub_remote import RemoteOrders
        self.add(RemoteOrders())
        self.finish()
        self._tmr = QTimer(self); self._tmr.timeout.connect(self._tick)
        self.refresh()

    def refresh(self) -> None:
        r = self._new_key() if self._new_key else None
        if not r:
            self._qr.setText("Not available"); self._left.setText("The phone server is not running yet. Try again in a moment.")
            return
        url, key = r[0], r[1]
        auto, manual = (r[2] if len(r) > 2 else ""), (r[3] if len(r) > 3 else url)
        self._url.setText(manual or url); self._key.setText(key)
        self._draw(auto or url)
        self._until = time.time() + self.LIFE_S
        self._tmr.start(1000); self._tick()

    def _draw(self, url: str) -> None:
        try:
            from io import BytesIO
            import qrcode
            qr = qrcode.QRCode(box_size=6, border=1, error_correction=qrcode.constants.ERROR_CORRECT_M)
            qr.add_data(url); qr.make(fit=True)
            buf = BytesIO(); qr.make_image(fill_color="black", back_color="white").save(buf, format="PNG")
            px = QPixmap(); px.loadFromData(buf.getvalue())
            self._qr.setPixmap(px.scaled(196, 196, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
        except Exception:
            self._qr.setText("No QR code.\nUse the address below.")

    def _tick(self) -> None:
        left = int(self._until - time.time())
        if left <= 0:
            self._tmr.stop(); self._qr.clear(); self._key.setText("Expired"); self._left.setText("The key ran out. Make a new one.")
        else:
            self._left.setText(f"Works for another {left // 60}:{left % 60:02d}")

    def mark_connected(self) -> None:
        self._tmr.stop()
        self._left.setText("Phone connected."); self._key.setText("Connected")


# ── sheets ──────────────────────────────────────────────────────────────────
class Sheet(QWidget):
    """Something that has to be answered: the hub dims behind it. A child of the hub's central widget."""

    def __init__(self, width: int, parent=None):
        super().__init__(parent)
        self._w = width
        self.card = QWidget(self); self.card.setObjectName("SheetCard"); self.card.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        T.css(self.card, lambda: f"QWidget#SheetCard {{ background: {T.C.PANEL}; border: 1px solid {T.C.BORDER_B}; border-radius: {T.radius('l')}px; }}")
        self.v = QVBoxLayout(self.card); self.v.setContentsMargins(26, 22, 26, 22); self.v.setSpacing(10)

    def place(self) -> None:
        if self.parentWidget() is not None:
            self.setGeometry(self.parentWidget().rect())
        self.card.setFixedWidth(min(self._w, max(240, self.width() - 40))); self.card.adjustSize()
        self.card.move((self.width() - self.card.width()) // 2, max(20, (self.height() - self.card.height()) // 2))

    def showEvent(self, e):
        super().showEvent(e); self.place(); QTimer.singleShot(0, self.place)      # wrapped text has its height only now

    def paintEvent(self, _):
        p = QPainter(self); p.fillRect(self.rect(), T.q(T.C.SHADOW, 165)); p.end()


class ConfirmSheet(Sheet):
    """The gate in front of an action that cannot be taken back.

    The answer travels from a human finger to core/confirm.py without the model
    in the loop. Nothing blocks while it is up: the assistant keeps talking.
    Return answers "Cancel", so nothing happens to somebody who was typing."""
    answered = pyqtSignal(bool)

    def __init__(self, title: str, detail: str, parent=None):
        super().__init__(440, parent)
        self.v.addWidget(label(title, 11.5, weight=600, wrap=True))
        if detail:
            self.v.addWidget(label(detail, 9, "TEXT_MED", wrap=True))
        h = QHBoxLayout(); h.setSpacing(8); h.addStretch()
        no = button("Cancel"); no.clicked.connect(lambda: self.answered.emit(False))
        yes = button("Confirm", "solid"); yes.clicked.connect(lambda: self.answered.emit(True))
        h.addWidget(no); h.addWidget(yes)
        self.v.addSpacing(6); self.v.addLayout(h)
        no.setDefault(True); no.setFocus()


class SetupSheet(Sheet):
    """First run: JARVIS needs a Gemini key before it can speak."""
    done = pyqtSignal(str, str)

    def __init__(self, system: str, parent=None):
        super().__init__(460, parent)
        self._os = system
        self.v.addWidget(label("Set up JARVIS", 13, weight=600))
        self.v.addWidget(label("It needs a Gemini API key to hear and speak. Google gives one out free at aistudio.google.com/apikey. "
                               "The key is saved on this Mac only.", 9, "TEXT_MED", wrap=True))
        self._key = line_edit("Paste the key here"); self._key.setEchoMode(QLineEdit.EchoMode.Password); self._key.returnPressed.connect(self._submit)
        self.v.addSpacing(4); self.v.addWidget(self._key)
        self._msg = label("", 8.5, "RED"); self.v.addWidget(self._msg)
        seg = Segments([("mac", "macOS"), ("windows", "Windows"), ("linux", "Linux")], system); seg.picked.connect(lambda v: setattr(self, "_os", v))
        self.v.addWidget(row("This computer", "", seg))
        b = button("Start", "solid", h=36); b.clicked.connect(self._submit); self.v.addWidget(b)

    def _submit(self) -> None:
        k = self._key.text().strip()
        if not k:
            self._msg.setText("Paste a key first.")
            return
        self.done.emit(k, self._os)
