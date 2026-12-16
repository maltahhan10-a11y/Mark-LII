"""Settings, "Hotkeys and switches": the global hotkeys and what is on or off.

Every change applies the moment it is made and is saved straight away --
there is nothing to "apply". The page only edits config; the window owns the
behaviour and is told through `on_change(key, value)`.

Recording a hotkey: click its key cap, press the combo. Esc cancels,
Backspace/Delete clears it (disabled). While recording, the global hotkeys
are suspended through `on_record(bool)` so the combo reaches this page
instead of firing its old action.
"""
from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QHBoxLayout, QPushButton, QWidget

import hub_theme as T
from core import shortcuts as sc
from core.hotkey import KEYCODES
from hub_cards import Page, Segments, Switch, button, icon_button, label, row
from hub_fonts import fit

_BY_CODE = {}
for _name, _code in KEYCODES.items():
    _BY_CODE.setdefault(_code, _name)              # first spelling is the canonical one


_QT_KEYS = {Qt.Key.Key_Space.value: "space", Qt.Key.Key_Period.value: ".", Qt.Key.Key_Comma.value: ",",
            Qt.Key.Key_Slash.value: "/", Qt.Key.Key_Minus.value: "minus", Qt.Key.Key_Equal.value: "equal",
            Qt.Key.Key_Return.value: "return", Qt.Key.Key_Tab.value: "tab",
            Qt.Key.Key_Left.value: "left", Qt.Key.Key_Right.value: "right",
            Qt.Key.Key_Up.value: "up", Qt.Key.Key_Down.value: "down"}


def combo_from_event(e) -> str | None:
    """A Qt key event -> 'ctrl+alt+o'. None for a bare modifier press.

    macOS Qt maps Cmd to ControlModifier and Control to MetaModifier. The Qt
    key is read first; the native virtual key (the code the event tap sees)
    covers the rest -- not first, because a synthetic event reports 0, which
    is also the real code for A.
    """
    k = e.key()
    if Qt.Key.Key_A.value <= k <= Qt.Key.Key_Z.value:
        key = chr(k).lower()
    elif Qt.Key.Key_0.value <= k <= Qt.Key.Key_9.value:
        key = chr(k)
    elif Qt.Key.Key_F1.value <= k <= Qt.Key.Key_F12.value:
        key = f"f{k - Qt.Key.Key_F1.value + 1}"
    else:
        key = _QT_KEYS.get(k)
    if key is None and hasattr(e, "nativeVirtualKey") and e.nativeVirtualKey():
        key = _BY_CODE.get(int(e.nativeVirtualKey()))    # punctuation Qt names oddly under ⌥
    if key is None:
        return None
    m = e.modifiers()
    mods = [name for flag, name in ((Qt.KeyboardModifier.MetaModifier, "ctrl"), (Qt.KeyboardModifier.AltModifier, "alt"),
                                     (Qt.KeyboardModifier.ShiftModifier, "shift"), (Qt.KeyboardModifier.ControlModifier, "cmd"))
            if m & flag]
    return "+".join(mods + [key])


class ControlsPage(Page):
    def __init__(self, cfg: dict, on_change, on_record=None, parent=None):
        super().__init__("Hotkeys and switches", "", width=700, parent=parent)
        self.cfg = dict(cfg)
        self.on_change, self.on_record = on_change, on_record
        self.binds = sc.bindings(self.cfg)
        self._recording: str | None = None
        self._caps: dict[str, QPushButton] = {}
        self._switches: dict[str, Switch] = {}
        self._segs: dict[str, Segments] = {}
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

        self.section("On screen")
        self._switch("orb_enabled", "Floating orb", "The reactor on your desktop.")
        self._switch("glow_enabled", "Border glow", "Light round the screen edge while JARVIS is engaged.")
        self._switch("welcome_back", "Welcome-back card", "What is coming up, when you unlock after a break.")
        self._switch("clipboard_panel", "Ask panel when you copy", "Copying text offers to explain, answer, write or grade it.")

        self.section("Voice")
        self._seg("voice_engine", "Where JARVIS listens and thinks", (("auto", "On this Mac"), ("live", "Gemini Live")),
                  "live" if self.cfg.get("voice_engine") == "live" else "auto", "On this Mac is faster and private. Gemini Live speaks more languages.")
        self._switch("command_only", "Only act on commands meant for him", "Say Jarvis anywhere in the sentence. Follow-ups within eight seconds don't need it.")
        self._switch("reply_sounds", "A sound instead of “done”", "Off: actions finish silently.")

        self.section("Microphone and camera")
        self._seg("mute_mode", "Mute key", tuple((k, l) for k, l, _d in sc.MUTE_MODES), sc.mute_mode(self.cfg))
        self._mute_hint = label("", 8, "TEXT_DIM", wrap=True); self.add(self._mute_hint)
        self._switch("prefer_builtin_mic", "Use the Mac's microphone with AirPods", "It hears you better than the AirPods' call-quality one.")
        self._switch("mic_autogain", "Boost a quiet voice", "Soft speech is caught the first time.")
        self._seg("barge_in", "Talk over JARVIS to interrupt", (("auto", "Auto"), ("on", "Always"), ("off", "Never")),
                  str(self.cfg.get("barge_in") or "auto"), "Always works through speakers too: its own voice is cancelled out.")
        self._switch("wake_word", "“Hey Jarvis” wakes him from sleep", "Heard on this Mac only, and only while asleep. A microphone you muted stays muted.")
        self._switch("start_muted", "Start muted", "")
        self._switch("gestures_enabled", "Camera and hand gestures", "Off lets go of the camera entirely.")

        self.section("Hotkeys")
        self._switch("hotkeys_enabled", "Hotkeys work in every app", "Off disables every key below at once.")
        self._msg = label("Click a key to record a new one. Delete clears it.", 8.5, "TEXT_DIM", wrap=True)
        self.add(self._msg)
        group = None
        for aid, name, default, grp in sc.ACTIONS:
            if grp != group:
                group = grp
                self.col.addSpacing(T.pad(6)); self.add(label(grp, 8.5, "TEXT_MED", weight=500))
            box = QWidget(); box.setStyleSheet("background: transparent;")
            h = QHBoxLayout(box); h.setContentsMargins(0, 0, 0, 0); h.setSpacing(4)
            cap = QPushButton(); cap.setFixedSize(108, 28); fit(cap, 8.5, 500)
            cap.setCursor(Qt.CursorShape.PointingHandCursor); cap.setAccessibleName(f"Hotkey for {name}")
            cap.clicked.connect(lambda _=False, a=aid: self._start_record(a))
            clr = icon_button("x", "Turn this hotkey off", 28, "TEXT_DIM"); clr.clicked.connect(lambda _=False, a=aid: self._set(a, ""))
            dft = icon_button("rotate-ccw", f"Back to {sc.pretty(default) or 'none'}", 28, "TEXT_DIM")
            dft.clicked.connect(lambda _=False, a=aid: self._set(a, sc.DEFAULTS[a]))
            for w in (cap, clr, dft):
                h.addWidget(w)
            self.add(row(name, "", box))
            self._caps[aid] = cap
        reset = button("Reset every hotkey"); reset.clicked.connect(self._reset_all)
        self.add(row("", "", reset))
        self.finish()
        self._paint()

    # ── building blocks ───────────────────────────────────────────────────
    def _switch(self, key: str, name: str, hint: str) -> None:
        b = Switch(sc.switch(self.cfg, key), name)
        b.toggled.connect(lambda on, k=key: self._flip(k, on))
        self.add(row(name, hint, b))
        self._switches[key] = b

    def _seg(self, key: str, name: str, options, current: str, hint: str = "") -> None:
        g = Segments(options, current); g.picked.connect(lambda v, k=key: self._pick(k, v))
        self.cfg[key] = current
        self.add(row(name, hint, g))
        self._segs[key] = g

    # ── state changes ─────────────────────────────────────────────────────
    def _flip(self, key: str, on: bool) -> None:
        self.cfg[key] = bool(on)
        self.on_change(key, bool(on))
        self._paint()

    def _pick(self, key: str, val: str) -> None:
        self.cfg[key] = val
        self.on_change(key, val)
        self._paint()

    def _set(self, aid: str, combo: str) -> None:
        self._stop_record()
        why = sc.validate(combo)
        if why:
            self._say(why, bad=True)
            return
        combo = sc.normalise(combo) if combo else ""
        clash = [a for a, c in self.binds.items() if c and c == combo and a != aid]
        for other in clash:                                   # the newest binding wins; say so
            self.binds[other] = ""
        self.binds[aid] = combo
        self.on_change("hotkeys", dict(self.binds))
        if clash:
            self._say(f"{sc.pretty(combo)} moved from “{sc.LABELS[clash[0]]}” (now off).")
        elif combo:
            self._say(f"{sc.LABELS[aid]}: {sc.pretty(combo)}")
        else:
            self._say(f"{sc.LABELS[aid]}: off")
        self._paint()

    def _reset_all(self) -> None:
        self._stop_record()
        self.binds = dict(sc.DEFAULTS)
        self.on_change("hotkeys", dict(self.binds))
        self._say("Hotkeys reset to defaults.")
        self._paint()

    def _say(self, text: str, bad: bool = False) -> None:
        self._msg.setText(text)
        T.css(self._msg, lambda: f"color: {T.C.RED if bad else T.C.TEXT_MED}; background: transparent;")

    # ── recording ─────────────────────────────────────────────────────────
    def _start_record(self, aid: str) -> None:
        self._stop_record()
        self._recording = aid
        if self.on_record:
            self.on_record(True)
        self._say(f"Press the new keys for “{sc.LABELS[aid]}” · Esc cancels")
        self.setFocus()
        self.grabKeyboard()
        self._paint()

    def _stop_record(self) -> None:
        if self._recording is None:
            return
        self._recording = None
        self.releaseKeyboard()
        if self.on_record:
            self.on_record(False)
        self._paint()

    def keyPressEvent(self, e):
        aid = self._recording
        if aid is None:
            return super().keyPressEvent(e)
        if e.key() == Qt.Key.Key_Escape and not e.modifiers() & ~Qt.KeyboardModifier.KeypadModifier:
            self._stop_record(); self._say("Cancelled.")
            return
        if e.key() in (Qt.Key.Key_Backspace, Qt.Key.Key_Delete) and not e.modifiers():
            self._set(aid, "")
            return
        combo = combo_from_event(e)
        if combo:
            self._set(aid, combo)

    def hideEvent(self, e):
        self._stop_record()
        super().hideEvent(e)

    # ── look ──────────────────────────────────────────────────────────────
    def _paint(self) -> None:
        live = sc.switch(self.cfg, "hotkeys_enabled")
        for aid, cap in self._caps.items():
            rec, on = aid == self._recording, bool(self.binds.get(aid)) and live
            cap.setText("press keys…" if rec else sc.pretty(self.binds.get(aid, "")) or "—")
            T.css(cap, lambda rec=rec, on=on: (
                f"QPushButton {{ color: {T.C.PRI if rec else T.C.TEXT if on else T.C.TEXT_DIM}; background: {T.C.PRI_GHO if rec else T.C.PANEL};"
                f" border: 1px solid {T.C.PRI if rec else T.C.BORDER_B if on else T.C.BORDER}; border-radius: {T.radius('s')}px; padding: 0; }}"
                f"QPushButton:hover {{ border-color: {T.C.TEXT_DIM}; }}"))
        mode = sc.mute_mode(self.cfg)
        self._segs["mute_mode"].set_value(mode)
        self._mute_hint.setText(next(d for k, _l, d in sc.MUTE_MODES if k == mode) +
                                f". The key is {sc.pretty(self.binds.get('mute', '')) or 'not set'}.")
