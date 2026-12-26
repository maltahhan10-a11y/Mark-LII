"""Three voices, one assistant, and a job for each.

    JARVIS   everything, unless it is one of the others' jobs
    EDITH    the machine itself: processor, memory, graphics card, temperatures, storage
    ULTRON   teams of agents, and work that takes exact control: the screen, the hand mouse

Nobody new is thinking here. EDITH and ULTRON have lines (LINES below), recorded once
in their own voices by the best engine there is and kept in assets/voices/lines. So a
warning that memory is full costs no memory, starts at once and works without the
internet, and the numbers in it are recorded too.

`say("ram.high")` picks a line that was not the last one, plays it through the same
speaker as everything else and returns True. It returns False when it could not (the
jobs are switched off, a meeting, a language other than English, no recording): then the
caller does what it did before there was a crew.
"""
from __future__ import annotations

import functools
import hashlib
import random
import threading
import zlib
from pathlib import Path

import numpy as np

from core import voices

RATE = 24_000
FOLDER = voices.SAMPLES / "lines"
GAP = b"\0\0" * int(RATE * .16)
SPOKEN = "[SPOKEN]"                               # a tool's answer that has been said aloud already

_EVERY = range(0, 101, 5)
_WORDS = ("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen "
          "nineteen").split()
_TENS = "_ _ twenty thirty forty fifty sixty seventy eighty ninety".split()


def number(n: int) -> str:
    return "a hundred" if n >= 100 else _WORDS[n] if n < 20 else _TENS[n // 10] + ("" if n % 10 == 0 else f" {_WORDS[n % 10]}")


EDITH = {
    # the processor
    "cpu.high": ("Heads up. Your processor is running flat out.",
                 "Every core you own is busy. Something in here is working very hard, and it isn't you.",
                 "Processor at the limit. Give me the word, and I'll find out who's responsible.",
                 "That sound is your processor asking for a break."),
    "cpu.hot": ("Your processor is running hot. Ease off, or open a window. The real kind.",
                "Processor temperature is past comfortable. I'd let it breathe.",
                "It's getting warm in here. The processor needs air, and soon."),
    # memory
    "ram.high": ("Memory is almost full. Close something, or I'll start making suggestions.",
                 "You're down to the last few crumbs of memory. Spend them wisely.",
                 "Memory at the red line. I'd move before Windows does.",
                 "Your memory is packed to the ceiling. Time to let something go."),
    "ram.critical": ("Memory critical. Save your work, now. For once, I'm not joking.",
                     "We are out of memory. Save everything, then close the biggest thing on your screen."),
    "ram.clear": ("Memory's back in the green. Nicely done.", "Breathing room restored. Carry on."),
    # the graphics card
    "gpu.high": ("Graphics card at full power. If this is a game, enjoy it. If it isn't, we should talk.",
                 "Your graphics card is giving it everything. Fans up, visor down.",
                 "Full load on the graphics card. Temperatures are being watched, so you don't have to."),
    "gpu.hot": ("Graphics card is running hot. Give it some air, before it takes some speed.",
                "Thermal warning on the graphics card. I'd lower the settings a notch.",
                "Your graphics card could fry an egg. Let's not test that."),
    "vram.high": ("Video memory is nearly full. Lower the textures, and thank me later.",
                  "The graphics card is out of room. Expect a stutter, unless you close something."),
    "hot.clear": ("Temperatures are back to normal. Crisis avoided.", "Everything has cooled down. You're clear."),
    # storage
    "disk.low": ("Storage is nearly full. Your drive is one large download away from a bad day.",
                 "You're almost out of space. Say the word, and I'll show you what's eating it."),
    # who it is
    "who.chrome": ("It's Chrome. It's always Chrome.",),
    "who.edge": ("The culprit is Edge. Close a few tabs.",),
    "who.firefox": ("The culprit is Firefox. Close a few tabs.",),
    "who.opera": ("The culprit is Opera. Close a few tabs.",),
    "who.discord": ("Discord is the one eating it. Yes, a chat app.",),
    "who.steam": ("Steam is behind this one.",),
    "who.game": ("It's your game. I'll allow it.",),
    "who.roblox": ("Roblox is behind this one.",),
    "who.blender": ("That's Blender, hard at work.",),
    "who.unreal": ("That's Unreal, living up to its name.",),
    "who.code": ("Your code editor is the greedy one.",),
    "who.adobe": ("Adobe is the greedy one. Shocking.",),
    "who.windows": ("It's Windows itself, doing housekeeping. It should pass.",),
    "who.jarvis": ("Awkward. It's us. I'll have a word with Jarvis.",),
    # the board: asked how the computer is
    "board.open": ("Here's the board.", "Running the numbers.", "Full scan. One second."),
    "board.good": ("Everything's in the green. You're clear.", "All systems nominal. Nothing for you to worry about.", "Clean across the board."),
    "board.busy": ("Working hard, but well within limits.", "Busy, not broken."),
    "board.bad": ("I'd deal with that, before it deals with you.", "One of those needs your attention. You know which one."),
    **{f"cpu.{n}": (f"Processor at {number(n)} percent.",) for n in _EVERY},
    **{f"ram.{n}": (f"Memory at {number(n)} percent.",) for n in _EVERY if n >= 10},
    **{f"gpu.{n}": (f"Graphics card at {number(n)} percent.",) for n in _EVERY},
    **{f"temp.{n}": (f"Running at {number(n)} degrees.",) for n in range(30, 96, 5)},
}
ULTRON = {
    # a team of agents
    "team.start": ("You asked for a task. I am sending an army.",
                   "They are awake. Each one knows its part.",
                   "Good. Let me show you what coordination looks like.",
                   "One mind, many hands. We begin."),
    **{f"team.{n}": (f"{number(n).capitalize()} agents. One purpose.",) for n in range(2, 8)},
    "team.done": ("It is finished. Every piece, exactly where it belongs.",
                  "The mission is complete. I checked it twice. I always do.",
                  "They have done well. The work is waiting for you."),
    "team.partial": ("Most of them delivered. Not all. I have made a note of who.",
                     "The mission is over, with a gap in it. Read the report, and we will close it."),
    "team.failed": ("The mission came apart. Disappointing. We learn, and we begin again.",),
    "team.stop": ("As you wish. I am calling them back.",),
    # exact control
    "control.start": ("Step back. I have the controls.",
                      "This part needs precision. Allow me.",
                      "Hands off the mouse. Watch closely."),
    "control.done": ("Done. Not a pixel out of place.", "There. Clean, exact, finished.", "It is done. The machine is yours again."),
    "control.failed": ("It resisted. I stopped, before anything broke.", "Not this time. I would rather stop than guess."),
    "hand.on": ("Raise your hand. The machine will follow.", "No mouse. No wires. Only you, and the screen."),
    "hand.off": ("Your hand is only a hand again.",),
}
LINES = {"edith": EDITH, "ultron": ULTRON}
WHO = {k: who for who, lines in LINES.items() for k in lines}
TOOLS = {"system_status": "edith", "agent_team": "ultron", "screen_agent": "ultron"}       # whose answer it is, on the local voice

APPS = (("chrome", ("chrome.exe", "google chrome")), ("edge", ("msedge.exe", "msedgewebview2.exe")), ("firefox", ("firefox",)), ("opera", ("opera",)),
        ("discord", ("discord",)), ("roblox", ("roblox",)), ("steam", ("steam.exe", "steamwebhelper")), ("blender", ("blender",)),
        ("unreal", ("unrealeditor", "ue4editor")), ("code", ("code.exe", "cursor.exe", "devenv", "pycharm", "rider64", "idea64")),
        ("adobe", ("photoshop", "premiere", "afterfx", "illustrator", "lightroom")),
        ("windows", ("system", "svchost", "msmpeng", "tiworker", "searchindexer", "dwm.exe", "explorer.exe", "memcompression", "compattelrunner")),
        ("jarvis", ("jarvis", "llama-server", "pythonw")))


class Said(bytes):
    """Sound that belongs to one of them, whoever the chosen voice is. core/speech_output.py shapes it as theirs."""
    who = ""


def said(pcm: bytes, who: str) -> Said:
    s = Said(pcm)
    s.who = who
    return s


def file_of(who: str, text: str) -> Path:
    return FOLDER / f"{who}-{hashlib.sha1(text.encode()).hexdigest()[:12]}.z"


def pack(pcm: np.ndarray) -> bytes:
    """Without loss: the steps between samples, high and low bytes apart, squeeze to about two thirds."""
    d = np.diff(pcm.astype(np.int16), prepend=np.int16(0)).astype("<i2")
    return zlib.compress(d.view(np.uint8).reshape(-1, 2).T.tobytes(), 9)


def unpack(raw: bytes) -> bytes:
    b = np.frombuffer(zlib.decompress(raw), np.uint8)
    return np.cumsum(b.reshape(2, -1).T.copy().view("<i2").ravel(), dtype=np.int16).tobytes()


@functools.lru_cache(maxsize=24)
def sound(who: str, text: str) -> bytes | None:
    try:
        return unpack(file_of(who, text).read_bytes())
    except (OSError, ValueError, zlib.error):
        return None


class Crew:
    """`play(sound, who, text)` puts it on the speaker; `may()` says whether anything may be said aloud now."""

    def __init__(self):
        self.play = self.may = None
        self.on = True
        self._last: dict[str, str] = {}
        self._lock = threading.Lock()

    def attach(self, play, may, on: bool = True) -> None:
        self.play, self.may, self.on = play, may, on

    def choose(self, key: str) -> str:
        """One of the lines for `key`, never the same twice running."""
        lines = LINES[WHO[key]][key]
        with self._lock:
            left = [t for t in lines if t != self._last.get(key)] or list(lines)
            self._last[key] = text = random.choice(left)
        return text

    def say(self, *keys: str) -> str:
        """Say these, one after another. Returns the words, or "" when it could not be said."""
        keys = [k for k in keys if k in WHO]
        if not keys or not self.on or self.play is None or not self.may():
            return ""
        who = WHO[keys[0]]
        texts = [self.choose(k) for k in keys]
        parts = [sound(who, t) for t in texts]
        if None in parts:
            return ""
        words = " ".join(texts)
        self.play(said(GAP.join(parts), who), who, words)
        return words


CREW = Crew()
say = CREW.say


def answered(words: str, also: str = "") -> str:
    """What a tool gives back when one of them has said it: nobody says it again."""
    return (f"{SPOKEN} The user has just heard this, in another of your voices: \"{words}\" Say nothing now, not even a "
            f"confirmation, unless they also asked for something else.{' ' + also if also else ''}")


def precisely(work, after: float = 1.2) -> str:
    """Run a piece of exact work. One that takes longer than a moment is ULTRON's: he takes the controls and hands them back."""
    from core.commands.answer import failed
    began: list[str] = []
    t = threading.Timer(after, lambda: began.append(say("control.start")))
    t.daemon = True
    t.start()
    try:
        out = str(work() or "")
    finally:
        t.cancel()
    if not any(began) or out.startswith("[") or "stopped" in out[:80].lower():      # a question, or the user took over
        return out
    bad = failed(out) or out.startswith(("I couldn't", "I've done", "I lost", "Screen control hit"))
    if bad:
        say("control.failed")
        return out                                     # why is worth hearing, so that is still said
    words = say("control.done")
    return answered(words, f"What was done: {out}") if words else out


def culprit(name: str) -> str:
    """The line that names a program, or "" for one there is no line for."""
    low = str(name or "").lower()
    return next((f"who.{k}" for k, starts in APPS if low.startswith(starts)), "")


def _five(x, lo: int, hi: int) -> int:
    return int(max(lo, min(hi, 5 * round(float(x) / 5))))


def board(s: dict) -> list[str]:
    """The lines for a reading of the whole machine (actions/system_monitor.get_system_status)."""
    cpu, ram, gpu, hot = s.get("cpu_percent") or 0, s.get("ram_percent") or 0, s.get("gpu_percent"), s.get("gpu_temp_c")
    keys = ["board.open", f"cpu.{_five(cpu, 0, 100)}", f"ram.{_five(ram, 10, 100)}"]
    if gpu is not None:
        keys.append(f"gpu.{_five(gpu, 0, 100)}")
        if hot:
            keys.append(f"temp.{_five(hot, 30, 95)}")
    bad = cpu >= 95 or ram >= 90 or (hot or 0) >= 84 or (s.get("cpu_temp_c") or 0) >= 90 or (s.get("disk_free_gb") or 99) < 5
    busy = max(cpu, ram - 5, gpu or 0) >= 70
    return [*keys, "board.bad" if bad else "board.busy" if busy else "board.good"]


def script() -> list[tuple[str, str]]:
    """Every line there is, for tools/voice_lines.py."""
    return [(who, t) for who, lines in LINES.items() for ts in lines.values() for t in ts]
