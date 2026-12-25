"""SKILLS: everything JARVIS can do, findable, with phrases to try.

Fifty tools are invisible from a voice prompt. This page lists them as cards
by category, searchable, each with a couple of real example phrases. Click a
phrase to drop it in the command bar (edit, then Enter); double-click to run
it straight away. Installed plugins appear as their own cards.

CATALOGUE is curated -- tool descriptions are written for the model, not for
people. tests/test_skills.py keeps it honest: every entry names a real tool,
and every real tool is either listed or deliberately hidden.
"""
from __future__ import annotations

import sys

from PyQt6.QtCore import Qt, QTimer, pyqtSignal
from PyQt6.QtWidgets import QGridLayout, QHBoxLayout, QLabel, QScrollArea, QVBoxLayout, QWidget

from core.shortcuts import DEFAULTS, pretty
import theme
from hub_cards import FlowLayout, GlassCard, button, label, line_edit, scroll_qss
from hub_fonts import F

# (tool, name, icon, category, what it does, example phrases)
CATALOGUE: tuple[tuple[str, str, str, str, str, tuple[str, ...]], ...] = (
    ("timer", "Timers & alarms", "timer", "Everyday", "Countdowns, alarms, a stopwatch and focus sessions.",
     ("Set a pasta timer for 8 minutes", "Wake me at 7 on weekdays", "Focus mode for an hour")),
    ("routine", "Routines", "repeat", "Everyday", "Name a list of steps, run it with one phrase or on a schedule.",
     ("Make a routine called study mode: open Notes; volume 20; focus mode", "What routines do I have?")),
    ("weather_report", "Weather", "cloud-sun", "Everyday", "Forecast for where you are, or anywhere.",
     ("What's the weather today?", "Will it rain tomorrow in London?")),
    ("apple_reminders", "Reminders", "square-check", "Everyday", "Your Reminders list, synced to your iPhone.",
     ("Remind me to submit the essay tomorrow at 5pm", "What's on my to-do list?")),
    ("apple_native", "Calendar & Mail", "calendar", "Everyday", "Read your calendar, draft mail (never sends on its own).",
     ("What's on my calendar today?", "Draft an email to my teacher asking for an extension")),
    ("apple_notes", "Notes", "sticky-note", "Everyday", "Search, read and create Apple Notes.",
     ("Make a note: chemistry test on Friday", "Find my note about the trip")),
    ("todoist_control", "Todoist", "list-checks", "Everyday", "Tasks with due dates and priorities in Todoist.",
     ("Add 'buy milk' to Todoist for tonight",)),
    ("highlight", "Ask about a selection", "text-select", "Everyday", "Highlight text anywhere, then ask. Or press " + pretty(DEFAULTS["ask"]) + ".",
     ("Explain what I highlighted", "Summarise the selected text")),

    ("open_app", "Open apps", "app-window", "Computer", "Launch any app by name.", ("Open Spotify", "Open Visual Studio Code")),
    ("computer_settings", "Volume, brightness, windows", "volume-2", "Computer", "System controls and window management.",
     ("Set volume to 30", "Turn brightness down", "Put this window on the left half")),
    ("file_controller", "Files & folders", "folder", "Computer", "Find, open, move, rename and tidy files.",
     ("Find my physics worksheet", "Open my Downloads folder")),
    ("desktop_control", "Desktop", "monitor", "Computer", "Wallpaper, clean-up and stats for the desktop.",
     ("Clean up my desktop", "Change my wallpaper")),
    ("browser_control", "Browser", "globe", "Computer", "Open sites and drive the browser.",
     ("Open YouTube", "Go to my school portal")),
    ("screen_agent", "Do it on screen", "mouse-pointer-click", "Computer", "Understands what's on screen and clicks, types and scrolls.",
     ("Click the submit button", "Fill this form with my details")),
    ("screen_share", "Watch my screen", "eye", "Computer", "Keeps seeing your screen while you work, until you say stop.",
     ("Watch my screen while I do this", "Stop watching my screen")),
    ("computer_control", "Keyboard & mouse", "keyboard", "Computer", "Typing, hotkeys, scrolling and clicks.",
     ("Type 'see you at 6'", "Press command shift 4")),
    ("undo", "Undo", "undo-2", "Computer", "Reverse the last change JARVIS made.", ("Undo that",)),
    ("game_updater", "Steam & Epic", "gamepad-2", "Computer", "Install, update and launch games.",
     ("Update my Steam games",)),
    ("home_assistant", "Smart home", "lightbulb", "Computer", "Lights and devices through Home Assistant.",
     ("Turn off the bedroom lights",)),

    ("phone", "On your iPhone", "smartphone", "Messages", "Directions in Apple Maps, calls, texts and Shortcuts — one tap in the JARVIS phone app.",
     ("Directions to the mall", "Call Mom from my phone", "Run my Good Morning shortcut")),
    ("imessage", "iMessage", "message-circle", "Messages", "Read and send iMessages.",
     ("Read my last messages", "Text Mom I'm on my way")),
    ("send_message", "WhatsApp & others", "mail", "Messages", "Message people on WhatsApp, Telegram and more.",
     ("Send a WhatsApp to Ali: running late",)),
    ("improvise", "Write it for me", "pen-line", "Messages", "Drafts a message or email from a rough idea; reads it back first.",
     ("Write my teacher a polite email saying I was sick",)),

    ("create_document", "Documents & images", "file-text", "Create", "Real documents, slides and images, saved where you can find them.",
     ("Make a one-page study sheet on photosynthesis", "Make a poster for the science fair")),
    ("code_helper", "Write code", "code", "Create", "Programs and scripts, built and tested.",
     ("Code me a calculator in Python",)),
    ("dev_agent", "Build a project", "layers", "Create", "Whole multi-file projects: plans, writes, runs and fixes.",
     ("Build me a to-do web app",)),
    ("sketchlab", "Sketchlab", "pen-tool", "Create", "A shared whiteboard: solves, graphs and draws with you.",
     ("Explain this problem on Sketchlab", "Graph y = x squared")),

    ("web_search", "Search the web", "search", "Knowledge", "Current facts, news, prices and answers.",
     ("Who won the game last night?", "What's the price of an iPhone 17?")),
    ("youtube_video", "YouTube", "play", "Knowledge", "Play, find and summarise videos.",
     ("Summarise this YouTube video", "Play lofi beats")),
    ("public_data", "Public data", "chart-column", "Knowledge", "Facts from free public sources: countries, words, numbers.",
     ("What's the population of Japan?",)),
    ("maps", "Maps & directions", "map", "Everyday", "Routes with travel time by car, bike, foot or plane, places near you, saved destinations, and Ask JARVIS picks — on JARVIS's own map.",
     ("How long to school by bike?", "Somewhere for dinner with the family", "Save 1 Main Street as work")),
    ("world", "Globe & flights", "globe", "Knowledge", "Planes overhead, flight tracking, earthquakes, the ISS.",
     ("What planes are above me?", "Where's the ISS?", "Show me the flight radar")),
    ("watch", "Watch a video with me", "clapperboard", "Knowledge", "Reads the video on your screen — transcript, where you are, the frames — and explains it or gives the steps.",
     ("What's this video about?", "How do I set this up?", "What did he just say?")),
    ("screen_process", "Look at my screen", "monitor", "Knowledge", "Sees your screen or camera and answers about it.",
     ("What's on my screen?", "Read this error for me")),
    ("file_processor", "Read a file", "file-up", "Knowledge", "Summarises or answers questions about a dropped file.",
     ("Summarise the file I dropped",)),
    ("manage_monitor", "Watch a topic", "radio", "Knowledge", "Keeps an eye on news about something for you.",
     ("Monitor news about SpaceX",)),

    ("save_memory", "Memory", "brain", "Personal", "Remembers things about you and recalls them later.",
     ("Remember that my locker code is 1234", "What do you know about me?")),
    ("journal", "Journal", "book-open", "Personal", "Remembers what you did each day; recalls it only when you ask.",
     ("What did we do yesterday?", "What did we work on on October 5th?", "When did we work on the essay?")),
    ("face_id", "Face ID", "scan-face", "Personal", "Recognises you (and people you enrol) at the camera.",
     ("Who am I?", "Scan nearby faces")),
    ("guardian", "Guardian", "shield", "Personal", "Locks the computer when someone else sits down.",
     ("Lock my Mac", "Who's at my computer?")),
    ("voice_lock", "Voice lock", "audio-lines", "Personal", "Only your voice gets through to JARVIS.",
     ("Learn my voice", "Turn off voice lock")),
    ("my_gestures", "Your own gestures", "hand", "Personal", "A hand sign that does what you tell it to.",
     ("When I give a thumbs up, play my music", "What gestures do I have?")),
    ("change_voice", "Voices", "audio-lines", "Personal", "J.A.R.V.I.S., E.D.I.T.H. or Ultron.",
     ("Use the Ultron voice", "Switch to E.D.I.T.H.")),
    ("gesture_learn", "Teach gestures", "hand", "Personal", "Learns your hand gestures on the camera.",
     ("Learn my gestures", "Learn my pinch again")),

    ("hub_control", "Hub", "layout-dashboard", "Jarvis", "Open the hub on any tab.", ("Open the planner", "Show me the globe")),
    ("orb_control", "Orb", "focus", "Jarvis", "Show, hide, expand the floating orb.", ("Hide the orb", "Expand the orb")),
    ("system_status", "System status", "activity", "Jarvis", "CPU, memory, temperature, battery.",
     ("How's my computer doing?",)),
    ("self_dev", "Self-improvement", "settings", "Jarvis", "Checks its own systems; proposes fixes you confirm.",
     ("Check your systems", "Improve how you handle timers")),
)
if sys.platform == "win32":
    # The same tools, as they are on a PC: (name, what it does, example phrases or None to keep them).
    _HERE = {
        "apple_reminders": ("Reminders", "Your to-do list. Dated ones pop up on time.", None),
        "apple_native": ("Calendar & Mail", "Read your calendar, draft mail (never sends on its own).", None),
        "apple_notes": ("Notes", "Search, read and create notes in Documents.", None),
        "imessage": ("Texts", "Puts a text on your phone, ready for you to send.", ("Text Mom I'm on my way",)),
        "guardian": ("Guardian", "Face ID opens JARVIS. Anyone else finds the PC locked.",
                     ("Lock my PC", "Who's at my computer?", "Set up Face ID")),
        "computer_control": ("Keyboard & mouse", "Typing, hotkeys, scrolling and clicks.",
                             ("Type 'see you at 6'", "Press Windows shift S")),
    }
    CATALOGUE = tuple((t, *(_HERE[t][:1]), g, c, _HERE[t][1], _HERE[t][2] or ex) if t in _HERE else (t, n, g, c, d, ex)
                      for t, n, g, c, d, ex in CATALOGUE)

# Real tools deliberately not shown as cards (internal, or covered by another card).
HIDDEN = {"recall_memory", "close_camera", "reminder", "shutdown_jarvis"}
CATEGORIES = ("All", "Everyday", "Computer", "Messages", "Create", "Knowledge", "Personal", "Jarvis", "Plugins")


def matches(entry, query: str, cat: str) -> bool:
    tool, name, _g, ecat, blurb, examples = entry
    if cat not in ("All", ecat):
        return False
    hay = " ".join((tool.replace("_", " "), name, ecat, blurb, *examples)).lower()
    return all(t in hay for t in query.lower().split())


class _Phrase(QLabel):
    """An example phrase: click to type it, double-click to run it."""
    put = pyqtSignal(str)
    run = pyqtSignal(str)

    def __init__(self, text: str):
        super().__init__(f"“{text}”")
        self.text_ = text
        self.setFont(F(8.5))
        self.setWordWrap(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("Click to put it in the message box. Double-click to run it.")
        from hub_cards import C
        c = C()
        self.setStyleSheet(f"QLabel {{ color: {c.TEXT_DIM}; background: transparent; border-radius: 2px; padding: 3px 8px; }}"
                           f" QLabel:hover {{ color: {c.WHITE}; background: {c.HOVER}; }}")
        self._click = QTimer(self, singleShot=True, interval=220, timeout=lambda: self.put.emit(self.text_))

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            self._click.start()                       # wait: it may become a double-click

    def mouseDoubleClickEvent(self, e):
        self._click.stop()
        self.run.emit(self.text_)


class SkillCard(GlassCard):
    def __init__(self, entry, on_put, on_run, parent=None):
        from hub_cards import C
        tool, name, glyph, cat, blurb, examples = entry
        super().__init__(parent)
        self.entry = entry
        lay = QVBoxLayout(self); lay.setContentsMargins(16, 14, 12, 12); lay.setSpacing(5)
        head = QHBoxLayout(); head.setSpacing(10)
        g = label(""); g.setFixedWidth(18); theme.set_icon(g, glyph, "PRI", 17)
        head.addWidget(g)
        head.addWidget(label(name, 10, display=True, color=C().WHITE), 1)
        lay.addLayout(head)
        lay.addWidget(label(blurb, 9, color=C().TEXT_MED, wrap=True))
        self._more: list[_Phrase] = []
        for n, ex in enumerate(examples):
            ph = _Phrase(ex)
            ph.put.connect(on_put); ph.run.connect(on_run)
            lay.addWidget(ph)
            if n:                                            # one to see at a glance, the rest when the card is clicked
                ph.hide()
                self._more.append(ph)
        lay.addStretch()
        if self._more:
            self.setCursor(Qt.CursorShape.PointingHandCursor)
            self.setToolTip("Click for more ways to say it")

    def mouseReleaseEvent(self, e):
        for ph in self._more:
            ph.setVisible(ph.isHidden())
        super().mouseReleaseEvent(e)


class SkillsView(QWidget):
    """The SKILLS tab. `on_put(text)` fills the command bar, `on_run(text)` sends it."""

    def __init__(self, on_put, on_run, plugins=None, parent=None):
        super().__init__(parent)
        self.on_put, self.on_run, self.plugins = on_put, on_run, plugins or (lambda: [])
        self.cat = "All"
        self._built = False
        from hub_cards import C
        c = C()
        self.setStyleSheet(f"background: {c.BG};")
        root = QVBoxLayout(self); root.setContentsMargins(22, 14, 18, 10); root.setSpacing(10)
        top = QHBoxLayout(); top.setSpacing(12)
        top.addWidget(label("Skills", 14, display=True, color=c.WHITE))
        self._count = label("", 8.5, color=c.TEXT_DIM)
        top.addWidget(self._count)
        self._search = line_edit("Search skills")
        self._search.setMinimumWidth(120); self._search.setMaximumWidth(300)
        self._search.textChanged.connect(lambda _t: self._debounce.start())
        top.addWidget(self._search, 1)
        root.addLayout(top)
        self._debounce = QTimer(self, singleShot=True, interval=120, timeout=self._fill)

        chip_box = QWidget()
        chips = FlowLayout(chip_box, spacing=6)          # wraps rather than clipping a label
        self._chips = {}
        for cat in CATEGORIES:
            b = button(cat, h=30)
            b.setFixedWidth(b.fontMetrics().horizontalAdvance(cat) + 32)
            b.setCheckable(True)
            b.clicked.connect(lambda _=False, k=cat: self._pick(k))
            chips.addWidget(b); self._chips[cat] = b
        root.addWidget(chip_box)
        root.addWidget(label("Click a card for more ways to say it. Click a phrase to put it in the message box, double-click to run it.", 8.5,
                             color=c.TEXT_DIM, wrap=True))

        self._scroll = QScrollArea(); self._scroll.setWidgetResizable(True)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._scroll.setStyleSheet(scroll_qss())
        self._body = QWidget(); self._grid = QGridLayout(self._body)
        self._grid.setContentsMargins(0, 0, 4, 0); self._grid.setSpacing(10)
        self._scroll.setWidget(self._body)
        root.addWidget(self._scroll, 1)
        self._cards: list[SkillCard] = []
        self._cols = 0
        self._paint_chips()

    # Built on first show: fifty cards nobody has asked for yet cost nothing.
    def showEvent(self, e):
        super().showEvent(e)
        if not self._built:
            self._built = True
            self._build()
            self._fill()
        self._search.setFocus()

    def _entries(self):
        out = list(CATALOGUE)
        try:
            for pl in self.plugins() or []:
                name = str(pl.get("name") or pl.get("id") or "plugin")
                out.append((name, name.replace("_", " ").title(), "puzzle", "Plugins",
                            str(pl.get("description") or "An installed plugin.")[:120], ()))
        except Exception:
            pass
        return out

    def _build(self) -> None:
        self._cards = [SkillCard(e, self.on_put, self.on_run) for e in self._entries()]

    def _pick(self, cat: str) -> None:
        self.cat = cat
        self._paint_chips()
        self._fill()

    def _paint_chips(self) -> None:
        for k, b in self._chips.items():
            b.setChecked(k == self.cat)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        cols = max(1, min(3, (self.width() - 40) // 290))
        if cols != self._cols and self._built:
            self._fill()

    def _fill(self) -> None:
        if not self._built:
            return
        q = self._search.text().strip()
        shown = [card for card in self._cards if matches(card.entry, q, self.cat)]
        self._cols = cols = max(1, min(3, (self.width() - 40) // 290))
        while self._grid.count():
            it = self._grid.takeAt(0)
            if it.widget():
                it.widget().hide()
        for i, card in enumerate(shown):
            self._grid.addWidget(card, i // cols, i % cols)
            card.show()
        for col in range(3):
            self._grid.setColumnStretch(col, 1 if col < cols else 0)
        self._grid.setRowStretch(self._grid.rowCount(), 1)
        self._count.setText(f"{len(shown)} of {len(self._cards)}")
