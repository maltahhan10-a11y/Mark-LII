"""Settings → CONTROLS: global hotkeys and the on/off switches.

Every change applies the moment it is made and is saved straight away --
there is nothing to "apply". The page only edits config; the window owns the
behaviour and is told through `on_change(key, value)`.

Recording a hotkey: click its key cap, press the combo. Esc cancels,
Backspace/Delete clears it (disabled). While recording, the global hotkeys
are suspended through `on_record(bool)` so the combo reaches this page
instead of firing its old action.
"""
from __future__ import annotations

import sys
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (QFrame, QGridLayout, QHBoxLayout, QLabel, QPushButton, QScrollArea,
                             QVBoxLayout, QWidget)

from core import shortcuts as sc
from core.hotkey import KEYCODES
from hub_fonts import F

_BY_CODE = {}
for _name, _code in KEYCODES.items():
    _BY_CODE.setdefault(_code, _name)              # first spelling is the canonical one


_QT_KEYS = {Qt.Key.Key_Space.value: "space", Qt.Key.Key_Period.value: ".", Qt.Key.Key_Comma.value: ",",
            Qt.Key.Key_Slash.value: "/", Qt.Key.Key_Minus.value: "minus", Qt.Key.Key_Equal.value: "equal",
            Qt.Key.Key_Return.value: "return", Qt.Key.Key_Tab.value: "tab",
            Qt.Key.Key_Left.value: "left", Qt.Key.Key_Right.value: "right",
            Qt.Key.Key_Up.value: "up", Qt.Key.Key_Down.value: "down"}


# The same punctuation by Windows virtual key.
_BY_VK = {0xBA: ";", 0xBB: "equal", 0xBC: ",", 0xBD: "minus", 0xBE: ".", 0xBF: "/", 0xC0: "`",
          0xDB: "[", 0xDC: "\\", 0xDD: "]", 0xDE: "'"}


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
        table = _BY_VK if sc.WINDOWS else _BY_CODE
        key = table.get(int(e.nativeVirtualKey()))    # punctuation Qt names oddly under ⌥
    if key is None:
        return None
    m = e.modifiers()
    if sc.WINDOWS:
        order = ((Qt.KeyboardModifier.ControlModifier, "ctrl"), (Qt.KeyboardModifier.AltModifier, "alt"),
                 (Qt.KeyboardModifier.ShiftModifier, "shift"), (Qt.KeyboardModifier.MetaModifier, "cmd"))
        return "+".join([name for flag, name in order if m & flag] + [key])
    mods = [name for flag, name in ((Qt.KeyboardModifier.MetaModifier, "ctrl"), (Qt.KeyboardModifier.AltModifier, "alt"),
                                     (Qt.KeyboardModifier.ShiftModifier, "shift"), (Qt.KeyboardModifier.ControlModifier, "cmd"))
            if m & flag]
    return "+".join(mods + [key])


def _C():
    from ui import C
    return C


class ControlsPage(QWidget):
    def __init__(self, cfg: dict, on_change, on_record=None, parent=None):
        super().__init__(parent)
        self.cfg = dict(cfg)
        self.on_change, self.on_record = on_change, on_record
        self.binds = sc.bindings(self.cfg)
        self._recording: str | None = None
        self._caps: dict[str, QPushButton] = {}
        self._switches: dict[str, QPushButton] = {}
        self._segs: dict[str, dict[str, QPushButton]] = {}
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        C = _C()

        outer = QVBoxLayout(self); outer.setContentsMargins(0, 0, 0, 0); outer.setSpacing(6)
        self._msg = QLabel("Changes apply instantly.")
        self._msg.setFont(F(7.5)); self._msg.setWordWrap(True)
        self._msg.setStyleSheet(f"color: {C.TEXT_DIM}; background: transparent;")
        outer.addWidget(self._msg)

        scroll = QScrollArea(); scroll.setWidgetResizable(True); scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setStyleSheet(
            "QScrollArea { background: transparent; } QScrollArea > QWidget > QWidget { background: transparent; }"
            f"QScrollBar:vertical {{ background: transparent; width: 5px; margin: 0; }}"
            f"QScrollBar::handle:vertical {{ background: {C.BORDER_B}; border-radius: 2px; min-height: 30px; }}"
            "QScrollBar::add-line, QScrollBar::sub-line { height: 0; } QScrollBar::add-page, QScrollBar::sub-page { background: none; }")
        body = QWidget(); lay = QVBoxLayout(body); lay.setContentsMargins(0, 0, 6, 0); lay.setSpacing(6)
        scroll.setWidget(body); outer.addWidget(scroll, 1)

        # ── switches ──────────────────────────────────────────────────────
        lay.addWidget(self._head("ON SCREEN"))
        self._switch(lay, "orb_enabled", "Floating orb", "The reactor on your desktop")
        self._switch(lay, "glow_enabled", "Border glow", "The aurora around the screen edge while JARVIS is engaged")
        self._switch(lay, "welcome_back", "Welcome-back card", "A greeting and what's coming up when you unlock after a break")
        self._switch(lay, "clipboard_panel", "Ask panel when you copy", "Copying text offers Explain · Answer · Write · Grade from the orb")
        self._seg(lay, "graphics_mode", "Graphics", (("auto", "Auto"), ("eco", "Eco"), ("full", "Full")),
                  self.cfg.get("graphics_mode") or "auto")
        lay.addWidget(self._head("MICROPHONE & CAMERA"))
        self._seg(lay, "mute_mode", "Mute key", tuple((k, l) for k, l, _d in sc.MUTE_MODES), sc.mute_mode(self.cfg))
        self._mute_hint = self._hint(lay, "")
        if sys.platform == "win32":
            self._switch(lay, "prefer_builtin_mic", "PC mic with Bluetooth headphones",
                         "Hear you on the PC's own mic instead of the headphones' call-quality mic")
        else:
            self._switch(lay, "prefer_builtin_mic", "Mac mic with AirPods",
                         "Hear you on the MacBook's mic array instead of the AirPods' call-quality mic")
        self._switch(lay, "mic_autogain", "Boost a quiet voice", "Gentle auto-gain so soft speech is caught first time")
        self._seg(lay, "barge_in", "Talk over JARVIS to interrupt",
                  (("auto", "With headphones"), ("on", "Always"), ("off", "Never")),
                  str(self.cfg.get("barge_in") or "auto"))
        self._switch(lay, "start_muted", "Start muted", "Launch with the microphone off")
        self._switch(lay, "gestures_enabled", "Camera + hand gestures", "Off releases the camera entirely")

        # ── hotkeys ───────────────────────────────────────────────────────
        hk = QHBoxLayout()
        hk.addWidget(self._head("GLOBAL HOTKEYS"), 1)
        reset = self._small("RESET ALL")
        reset.clicked.connect(self._reset_all)
        hk.addWidget(reset)
        lay.addLayout(hk)
        self._switch(lay, "hotkeys_enabled", "Hotkeys work everywhere", "Off disables every key below at once")
        self._hint(lay, "Click a key to record a new one · ⌫ clears it · ↺ restores the default.")
        group = None
        grid = None
        for aid, label, _default, grp in sc.ACTIONS:
            if grp != group:
                group = grp
                g = QLabel(grp.upper()); g.setFont(F(7, mono=True))
                g.setStyleSheet(f"color: {C.TEXT_DIM}; background: transparent; padding-top: 4px;")
                lay.addWidget(g)
                grid = QGridLayout(); grid.setHorizontalSpacing(6); grid.setVerticalSpacing(4)
                grid.setColumnStretch(0, 1)
                lay.addLayout(grid)
            r = grid.rowCount()
            name = QLabel(label); name.setFont(F(8.5)); name.setWordWrap(True); name.setStyleSheet(f"color: {C.TEXT}; background: transparent;")
            cap = QPushButton(); cap.setFixedSize(92, 24); cap.setFont(F(9, mono=True))
            cap.setCursor(Qt.CursorShape.PointingHandCursor)
            cap.clicked.connect(lambda _=False, a=aid: self._start_record(a))
            clr = self._small("⌫"); clr.setFixedWidth(26); clr.setToolTip("Disable this hotkey")
            clr.clicked.connect(lambda _=False, a=aid: self._set(a, ""))
            dft = self._small("↺"); dft.setFixedWidth(26); dft.setToolTip(f"Default: {sc.pretty(sc.DEFAULTS[aid]) or 'none'}")
            dft.clicked.connect(lambda _=False, a=aid: self._set(a, sc.DEFAULTS[a]))
            grid.addWidget(name, r, 0); grid.addWidget(cap, r, 1); grid.addWidget(clr, r, 2); grid.addWidget(dft, r, 3)
            self._caps[aid] = cap
        lay.addStretch()
        self._paint()

    # ── building blocks ───────────────────────────────────────────────────
    def _head(self, text: str) -> QLabel:
        C = _C()
        w = QLabel(text); w.setFont(F(8, display=True))
        w.setStyleSheet(f"color: {C.PRI}; background: transparent; padding-top: 6px; letter-spacing: 1px;")
        return w

    def _hint(self, lay, text: str) -> QLabel:
        C = _C()
        w = QLabel(text); w.setFont(F(7.5)); w.setWordWrap(True)
        w.setStyleSheet(f"color: {C.TEXT_DIM}; background: transparent;")
        lay.addWidget(w)
        return w

    def _small(self, text: str) -> QPushButton:
        C = _C()
        b = QPushButton(text); b.setFixedHeight(24); b.setFont(F(7.5))
        b.setCursor(Qt.CursorShape.PointingHandCursor)
        b.setStyleSheet(f"QPushButton {{ background: transparent; color: {C.TEXT_DIM}; border: 1px solid {C.BORDER};"
                        f" border-radius: 3px; padding: 0 6px; }} QPushButton:hover {{ color: {C.PRI}; border-color: {C.PRI_DIM}; }}")
        return b

    def _switch(self, lay, key: str, label: str, hint: str) -> None:
        C = _C()
        row = QHBoxLayout(); row.setSpacing(8)
        txt = QLabel(f"{label}<br><span style='color:{C.TEXT_DIM}; font-size:8pt'>{hint}</span>")
        txt.setFont(F(9)); txt.setWordWrap(True); txt.setStyleSheet(f"color: {C.TEXT}; background: transparent;")
        b = QPushButton(); b.setCheckable(True); b.setFixedSize(52, 22); b.setFont(F(7.5, mono=True))
        b.setCursor(Qt.CursorShape.PointingHandCursor)
        b.setChecked(sc.switch(self.cfg, key))
        b.toggled.connect(lambda on, k=key: self._flip(k, on))
        row.addWidget(txt, 1); row.addWidget(b)
        lay.addLayout(row)
        self._switches[key] = b

    def _seg(self, lay, key: str, label: str, options, current: str) -> None:
        C = _C()
        t = QLabel(label); t.setFont(F(9)); t.setStyleSheet(f"color: {C.TEXT}; background: transparent;")
        lay.addWidget(t)
        row = QHBoxLayout(); row.setSpacing(0)                # its own line: the full width, nothing clipped
        self._segs[key] = {}
        for val, text in options:
            b = QPushButton(text); b.setFixedHeight(24); b.setFont(F(7.5))
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(lambda _=False, k=key, v=val: self._pick(k, v))
            row.addWidget(b, 1); self._segs[key][val] = b
        self.cfg[key] = current
        lay.addLayout(row)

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
        C = _C()
        self._msg.setText(text)
        self._msg.setStyleSheet(f"color: {'#ff6b5a' if bad else C.TEXT_MED}; background: transparent;")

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
        C = _C()
        live = sc.switch(self.cfg, "hotkeys_enabled")
        for aid, cap in self._caps.items():
            if aid == self._recording:
                cap.setText("press keys…")
                style = f"color: {C.WHITE}; background: {C.PRI_GHO}; border: 1px solid {C.PRI};"
            else:
                cap.setText(sc.pretty(self.binds.get(aid, "")) or "—")
                on = bool(self.binds.get(aid)) and live
                style = (f"color: {C.PRI if on else C.TEXT_DIM}; background: rgba(255,255,255,{0.05 if on else 0.02});"
                         f" border: 1px solid {C.BORDER_B if on else C.BORDER};")
            cap.setStyleSheet(f"QPushButton {{ {style} border-radius: 5px; }} QPushButton:hover {{ border-color: {C.PRI}; }}")
        for key, b in self._switches.items():
            on = b.isChecked()
            b.setText("ON" if on else "OFF")
            b.setStyleSheet(f"QPushButton {{ color: {C.WHITE if on else C.TEXT_DIM}; background: {C.PRI_GHO if on else 'transparent'};"
                            f" border: 1px solid {C.PRI if on else C.BORDER}; border-radius: 11px; }}")
        for key, btns in self._segs.items():
            cur = self.cfg.get(key)
            keys = list(btns)
            for i, (val, b) in enumerate(btns.items()):
                on = val == cur
                rad = ("border-top-left-radius: 4px; border-bottom-left-radius: 4px;" if i == 0 else "") + \
                      ("border-top-right-radius: 4px; border-bottom-right-radius: 4px;" if i == len(keys) - 1 else "")
                b.setStyleSheet(f"QPushButton {{ color: {C.WHITE if on else C.TEXT_MED}; background: {C.PRI_GHO if on else 'transparent'};"
                                f" border: 1px solid {C.PRI if on else C.BORDER}; {rad} padding: 0 8px; }}")
        mode = sc.mute_mode(self.cfg)
        self._mute_hint.setText(next(d for k, _l, d in sc.MUTE_MODES if k == mode) +
                                f"  ·  key: {sc.pretty(self.binds.get('mute', '')) or 'none set'}")
