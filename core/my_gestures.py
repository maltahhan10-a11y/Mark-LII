"""The user's own gestures: which hand shape or movement, and the command it runs.

The gestures Jarvis is born with stay in core/gestures.py and always go first: a
hand that is pinching, holding a fist or turning a dial is never read here. What
is left is read for its shape (core/hand_shapes.py) and its movement
(core/hand_moves.py), and looked up in the user's list. A match hands over a
command in plain words, which then goes the same way as if it had been typed, so
anything that asks first still asks first.

Everything a Reading says is measured from the picture it belongs to.
"""
from __future__ import annotations

import json
import os
import threading
import time
import uuid
from collections import Counter, deque
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from core import hand_moves as moves
from core import hand_shapes as shapes

FILE = Path(__file__).resolve().parent.parent / "config" / "gestures" / "mine.json"

# (what it is called, how to do it, what it does): all of these are read by core/gestures.py.
BUILT_IN = (
    ("Clap", "Bring two open hands together", "Wakes Jarvis, or opens the window"),
    ("Push", "Push an open palm at the camera", "Stops what he is saying or doing"),
    ("Swipe", "Sweep an open palm left or right", "Opens or folds the side panels"),
    ("Pinch", "Touch thumb and finger, then let go", "Wakes Jarvis"),
    ("Pinch and drag", "Hold a pinch and move", "Moves the orb"),
    ("Fist", "Hold a closed fist", "Mutes the microphone while held"),
    ("Volume", "Two fingers and thumb out, turned like a knob", "Changes the volume"),
    ("Brightness", "Two fingers up, thumb in, slide up or down", "Changes the brightness"),
    ("Two pinches", "Pinch with both hands and pull or turn", "Resizes or turns the orb"),
)
# Shapes those use. They are read and named, but cannot be given a second job.
TAKEN = {"fist": "Fist", "palm": "Swipe and Push", "two": "Brightness", "gun": "Volume", "ok": "Pinch"}
FREE = {**{k: v for k, v in shapes.NAMES.items() if k not in TAKEN}, **moves.NAMES}

HOLD_MS = 500               # a shape is held this long before it counts
AGAIN_MS = 1200             # and the same gesture not again until this long after
BETWEEN_MS = 400
REPEAT_MS = 420             # a sign that repeats, while it is held
GONE = 4                    # pictures a held sign may be unreadable for, before what it holds is let go
STILL = 1.3                 # hand sizes a second: slower than this is holding still
GO, STOP, STOP_MS = 2.4, 1.1, 230
SETTLE_MS = 260             # a hand coming into view is not a gesture
SMALL = 0.045               # of the picture's width: too far away to read


@dataclass
class Gesture:
    name: str
    command: str
    known: str = ""                                  # one of FREE, or "" for a recorded one
    kind: str = "shape"                              # "shape" or "move"
    takes: list = field(default_factory=list)        # recorded outlines or paths
    drawing: bool = False                            # a recorded movement made with one finger out
    hold_ms: int = HOLD_MS
    slack: float = 1.0                               # 0.7 strict .. 1.4 forgiving
    on: bool = True
    action: str = ""                                 # a key of core/gesture_actions.py, or "" for a command in words
    value: str = ""                                  # what goes with it: an app, a site, keys, the steps
    where: str = ""                                  # only while this program is in front; "" is everywhere
    repeat: bool = False                             # again and again while the sign is held
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:8])

    def __post_init__(self):
        if self.known:
            self.kind = "move" if self.known in moves.NAMES else "shape"

    @property
    def live(self) -> bool:
        """Does it go on while the sign is held, following the hand?"""
        from core import gesture_actions
        return self.kind == "shape" and gesture_actions.is_live(self.action)

    def reader(self):
        if self.known or not self.takes:
            return None
        return (shapes.Mine if self.kind == "shape" else moves.Mine)(self.takes, self.slack)

    def as_json(self) -> dict:
        return {**self.__dict__, "takes": [np.asarray(t).round(4).tolist() for t in self.takes]}


class Store:
    """The list, on disk. Read by the camera's thread, changed by the window's."""

    def __init__(self, path: Path | None = None):
        self.path = path or FILE
        self._lock = threading.Lock()
        self.items: list[Gesture] = []
        self.version = 0
        self.load()

    def load(self) -> None:
        try:
            rows = json.loads(self.path.read_text(encoding="utf-8"))["gestures"]
        except (OSError, ValueError, KeyError, TypeError):
            rows = []
        good = []
        for r in rows:
            try:
                g = Gesture(**{k: v for k, v in r.items() if k in Gesture.__dataclass_fields__})
                if g.known in FREE or (not g.known and g.takes and (g.reader() or True)):
                    good.append(g)
            except Exception as exc:                 # one bad row must not lose the rest
                print(f"[Gestures] skipped a saved gesture: {exc}")
        with self._lock:
            self.items, self.version = good, self.version + 1

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"gestures": [g.as_json() for g in self.items]}), encoding="utf-8")
        os.replace(tmp, self.path)

    def put(self, g: Gesture) -> Gesture:
        """Add it, or replace the one with the same id. A built-in shape has one job in each program: a new one replaces the old."""
        with self._lock:
            at = next((i for i, x in enumerate(self.items) if x.id == g.id or (g.known and x.known == g.known and x.where.lower() == g.where.lower())), None)
            if at is None:
                self.items = [*self.items, g]
            else:
                self.items = [g if i == at else x for i, x in enumerate(self.items) if i == at or x.id != g.id]
            self.version += 1
            self._save()
        return g

    def remove(self, gid: str) -> bool:
        with self._lock:
            kept = [g for g in self.items if g.id != gid]
            gone = len(kept) != len(self.items)
            self.items, self.version = kept, self.version + 1
            if gone:
                self._save()
        return gone

    def find(self, name: str) -> Gesture | None:
        """By its own name or the name of the sign, however it was said."""
        def plain(s):
            return " ".join("".join(c if c.isalnum() else " " for c in str(s).lower()).replace("gesture", " ").replace("sign", " ").split())
        want = plain(name)
        return next((g for g in self.items if want and want in (plain(g.name), plain(FREE.get(g.known, "")))), None)


_store: Store | None = None


def store() -> Store:
    global _store
    if _store is None:
        _store = Store()
    return _store


def known_as(words: str) -> str:
    """"rock sign" -> "rock". The key of a sign Jarvis already knows, or ""."""
    w = " ".join(str(words).lower().replace("_", " ").replace("-", " ").split())
    alias = {"like": "thumbs_up", "thumb up": "thumbs_up", "dislike": "thumbs_down", "thumb down": "thumbs_down", "shaka": "call",
             "phone": "call", "horns": "rock", "rock and roll": "rock", "metal": "rock", "tick": "check", "check mark": "check",
             "checkmark": "check", "z": "zed", "letter z": "zed", "circle": "circle_right", "clockwise circle": "circle_right",
             "anticlockwise circle": "circle_left", "counterclockwise circle": "circle_left", "pointing": "point", "one finger": "point",
             "3 fingers": "three", "4 fingers": "four"}
    for cut in ("draw ", "a ", "an ", "the ", "my "):
        w = w.removeprefix(cut)
    w = w.removesuffix(" gesture").removesuffix(" sign").removesuffix(" with my finger").strip()
    if w in alias:
        return alias[w]
    return next((k for k, v in FREE.items() if w and w in (k.replace("_", " "), v.lower(), v.lower().removeprefix("draw a "))), "")


@dataclass
class Reading:
    """What the camera makes of the hands, this picture."""
    hands: int = 0
    key: str = ""                # "fist", "rock", "mine:ab12", "pinch", ... or ""
    label: str = ""              # what to call it
    sure: float = 0.0            # 0..1
    held: float = 0.0            # how much of the hold is done, 0..1; 0 when it does nothing
    command: str = ""            # what it will run, if anything
    fingers: tuple = ()          # how straight each finger is, thumb first
    speed: float = 0.0           # hand sizes a second
    size: float = 0.0            # of the picture's width
    side: str = ""               # "Left" or "Right"
    moving: bool = False
    path: tuple = ()             # where the pointing finger or palm has just been, 0..1 of the picture


@dataclass
class _Track:
    born: float
    trail: deque = field(default_factory=lambda: deque(maxlen=150))    # (t, tip, palm, one finger out)
    votes: deque = field(default_factory=lambda: deque(maxlen=5))
    sure: float = 0.0
    key: str = ""
    since: float = 0.0
    spent: bool = False          # this hold has had its effect
    start: float | None = None   # when the movement under way began
    slow: float | None = None
    quiet_until: float = 0.0
    live: Gesture | None = None  # what this hand is holding on to
    gone: int = 0                # pictures its sign has not been seen for


def one_finger(fingers) -> bool:
    return fingers[1] > .72 and max(fingers[2:]) < .55


class Watcher:
    """Fed every picture. Returns a Reading, and calls `run(gesture)` when one of the user's is made."""

    def __init__(self, run=None, things: Store | None = None, follow=None, front=None):
        self.run, self.store, self.follow = run, things or store(), follow
        self.front = front or (lambda: "")   # the name of the program in front, asked only when a gesture depends on it
        self.practice = False                # read everything, run nothing
        self.last_move = ("", 0.0, 0.0)      # (name, sure, when): what the panel shows after a movement
        self._tracks: dict[int, _Track] = {}
        self._readers: list = []
        self._version = -1
        self._fired: dict[str, float] = {}
        self._last = -1e9

    def _refresh(self) -> None:
        if self._version != self.store.version:
            self._version = self.store.version
            self._readers = [(g, g.reader()) for g in self.store.items if g.on]

    def _shape(self, p) -> tuple[str, float]:
        o = shapes.outline(p)
        mine = [(r.fit(o), g) for g, r in self._readers if g.kind == "shape" and r is not None]
        if mine:
            fit, g = max(mine, key=lambda m: m[0])
            if fit >= .5:
                return f"mine:{g.id}", fit
        return shapes.read(p)

    def _of(self, key: str) -> Gesture | None:
        if key.startswith("mine:"):
            return next((g for g, _r in self._readers if g.id == key[5:]), None)
        mine = [g for g, _r in self._readers if g.known == key]
        if any(g.where for g in mine):               # the program in front has the first say
            here = self.front().lower()
            mine.sort(key=lambda g: 0 if g.where and g.where.lower() in here else 1 if not g.where else 2)
            if mine[0].where and mine[0].where.lower() not in here:
                return None
        return mine[0] if mine else None

    def holding(self, i: int) -> bool:
        """Is this hand in the middle of something that follows it?"""
        t = self._tracks.get(i)
        return t is not None and t.live is not None

    def let_go(self) -> None:
        """The camera has gone, or is needed elsewhere: end whatever follows a hand."""
        for t in self._tracks.values():
            self._end(t, None)
        self._tracks.clear()

    def _end(self, t: _Track, at) -> None:
        g, t.live = t.live, None
        if g is not None and self.follow is not None:
            self.follow(g, "end", at)

    def _go(self, g: Gesture, now: float) -> bool:
        if self.practice or now - self._last < BETWEEN_MS or now - self._fired.get(g.id, -1e9) < AGAIN_MS:
            return False
        self._last = self._fired[g.id] = now
        if self.run is not None:
            self.run(g)
        return True

    def update(self, now: float, hands: list[dict]) -> Reading:
        """`now` in ms. Each hand: points (square), side, busy (the name of a built-in gesture it is making, or ""),
        ignore (it is at rest)."""
        self._refresh()
        for i in [i for i in self._tracks if i >= len(hands)]:
            t = self._tracks[i]
            t.gone += 1
            if t.live is None or t.gone > GONE:  # what it holds survives a lost picture or two
                self._end(t, None)
                del self._tracks[i]              # a hand that left mid-movement was leaving, not signing
        best = Reading(hands=len(hands))
        for i, h in enumerate(hands):
            r = self._hand(now, i, h)
            r.hands = len(hands)
            if (bool(r.command), bool(r.key), r.size) > (bool(best.command), bool(best.key), best.size):
                best = r
        return best

    def _hand(self, now: float, i: int, h: dict) -> Reading:
        p = h["points"]
        t = self._tracks.get(i)
        if t is None or (t.trail and np.linalg.norm(t.trail[-1][2] - p[[0, 5, 17]].mean(0)) > 4 * shapes.size(p)):
            if t is not None:
                self._end(t, None)
            t = self._tracks[i] = _Track(now)            # new, or the tracker swapped the two hands round
        size, fingers = shapes.size(p), shapes.openness(p)
        tip, palm = p[8].copy(), p[[0, 5, 17]].mean(0)
        t.trail.append((now, tip, palm, one_finger(fingers)))
        speed = self._speed(t, now) / size
        r = Reading(fingers=tuple(fingers), speed=speed, size=size, side=h.get("side", ""), moving=t.start is not None)
        at = h.get("at") or (float(palm[0]), float(palm[1]))
        if t.live is not None and self._still(t, p, h, size):
            g = t.live
            if not t.gone:                           # opening fingers drag the hand along: not part of the movement
                self.follow(g, "move", at)
            r.key, r.sure, r.held, r.command = g.known or f"mine:{g.id}", 1.0, 1.0, g.command
            r.label = g.name if not g.known else shapes.NAMES.get(g.known, g.name)
            return r
        if t.live is not None:
            self._end(t, at)
            t.quiet_until = now + 600
        if h.get("busy") or h.get("ignore") or size < SMALL:
            t.key, t.since, t.start, t.slow = "", now, None, None
            t.votes.clear()
            r.label = r.key = h.get("busy") or ""
            r.sure = 1.0 if r.key else 0.0
            return r

        # the shape: named once three of the last five pictures agree
        key, sure = self._shape(p)
        t.votes.append(key)
        top, n = Counter(t.votes).most_common(1)[0]
        t.sure += (sure - t.sure) * .35
        settled = top if n >= 3 else t.key
        if settled != t.key:
            t.key, t.since, t.spent, t.sure = settled, now, False, sure
        g = self._of(t.key) if t.key else None
        if h.get("steering"):                            # this hand is the mouse: it points and travels all the time
            t.start = None
            if t.key == "point" or (g is not None and g.kind == "move"):
                g = None
        if t.key:
            r.key, r.sure = t.key, t.sure
            r.label = g.name if g is not None and not g.known else shapes.NAMES.get(t.key, "")
        if not h.get("steering"):
            self._move(t, now, speed, size)
        r.moving = t.start is not None
        if r.moving:
            r.path = tuple(map(tuple, [x[1] if x[3] else x[2] for x in t.trail if x[0] >= t.start]))
        if g is not None:
            r.command = g.command
            if speed > STILL or r.moving or now < t.quiet_until:
                if not t.spent:
                    t.since = now
            elif not t.spent:
                r.held = min(1.0, (now - t.since) / max(1, g.hold_ms))
                if r.held >= 1:
                    t.spent = True
                    if g.live and self.follow is not None:
                        if not self.practice:
                            t.live, t.gone = g, 0
                            self.follow(g, "start", at)
                    else:
                        self._go(g, now)
            else:
                r.held = 1.0
                if g.repeat and not g.live and not self.practice and now - self._fired.get(g.id, now) >= REPEAT_MS:
                    self._last = self._fired[g.id] = now
                    if self.run is not None:
                        self.run(g)
        return r

    def _still(self, t: _Track, p, h: dict, size: float) -> bool:
        """Is the hand still making the sign it holds on with? It may blur for a few pictures while it moves fast."""
        g = t.live
        if self.practice or not g.on or h.get("busy") or size < SMALL:
            return False
        key, sure = self._shape(p)
        ok = key == (g.known or f"mine:{g.id}")
        t.gone = 0 if ok else t.gone + (2 if key and sure > .8 else 1)       # plainly another shape: let go sooner
        return t.gone <= GONE

    @staticmethod
    def _speed(t: _Track, now: float) -> float:
        """Over the last tenth of a second or so, of whichever moves more: the fingertip or the palm."""
        old = next((x for x in t.trail if now - x[0] <= 130), None)
        if old is None or now - old[0] < 1:
            return 0.0
        new = t.trail[-1]
        return max(float(np.linalg.norm(new[k] - old[k])) for k in (1, 2)) / (now - old[0]) * 1000

    def _move(self, t: _Track, now: float, speed: float, size: float) -> None:
        """Cut the trail into movements: from when the hand sets off to when it stops."""
        if t.start is None:
            if speed > GO and now - t.born > SETTLE_MS:
                t.start, t.slow = now - 130, None
            return
        under = [x for x in t.trail if x[0] >= t.start]
        if not any(x[3] for x in under[-6:]) and moves.waving([x[2] for x in under], size):
            self._made("wave", 1.0, now, t)
            return
        if speed < STOP:
            t.slow = t.slow or now
            if now - t.slow < STOP_MS:
                return
            under = [x for x in under if x[0] <= t.slow]
        else:
            t.slow = None
            if now - t.start < 4000:
                return
        began, t.start, t.slow = t.start, None, None
        if len(under) < 5:
            return
        drawing = sum(x[3] for x in under) * 2 > len(under)
        path = [x[1] if drawing else x[2] for x in under]
        if moves.span(path) < moves.LEAST * size:
            return
        mine = [(r.fit(path), g) for g, r in self._readers if g.kind == "move" and r is not None and g.drawing == drawing]
        if mine:
            fit, g = max(mine, key=lambda m: m[0])
            if fit >= .5:
                self._made(f"mine:{g.id}", fit, now, t)
                return
        name, sure = moves.read(path, (now - began) / 1000, size, drawing)
        if name:
            self._made(name, sure, now, t)

    def _made(self, key: str, sure: float, now: float, t: _Track) -> None:
        t.start = t.slow = None
        t.trail.clear()
        t.quiet_until, t.since = now + 900, now          # the shape it was drawn with is not a second gesture
        g = self._of(key)
        self.last_move = (g.name if g is not None and not g.known else moves.NAMES[key], sure, now)
        if g is not None:
            self._go(g, now)


# ── recording ────────────────────────────────────────────────────────────────

SHAPE_MS, STEADY_MS, TAKES = 2200, 450, 3


class Recorder:
    """Records a shape (hold it) or a movement (do it three times). Fed by the engine in place of the detectors."""

    def __init__(self, kind: str):
        self.kind, self.frames, self.takes = kind, [], []
        self.drawing: bool | None = None
        self.progress, self.note, self.done = 0.0, "Show your hand to the camera", False
        self._t: _Track | None = None
        self._steady = None
        self._w = Watcher(things=_Empty())

    def feed(self, landmarks, handed, aspect: float, now: float | None = None) -> None:
        if self.done:
            return
        now = time.monotonic() * 1000 if now is None else now
        if not landmarks:
            self._t = self._steady = None
            if not self.takes and not self.frames:
                self.note = "Show your hand to the camera"
            return
        p = shapes.points(landmarks[0], aspect)
        size = shapes.size(p)
        if size < SMALL:
            self.note = "Come a little closer"
            return
        if self._t is None:
            self._t = _Track(now)
        t = self._t
        t.trail.append((now, p[8].copy(), p[[0, 5, 17]].mean(0), one_finger(shapes.openness(p))))
        speed = Watcher._speed(t, now) / size
        (self._shape if self.kind == "shape" else self._move)(now, p, size, speed, t)

    def _shape(self, now, p, size, speed, t) -> None:
        if speed > STILL or now - t.born < SETTLE_MS:
            self._steady = None
            self.note = "Hold the shape still"
            return
        self._steady = self._steady or [now, now]
        if now - self._steady[0] < STEADY_MS:
            return
        self.frames.append((now - self._steady[1], shapes.outline(p)))
        self._steady[1] = now
        self.progress = min(1.0, sum(min(d, 100) for d, _o in self.frames) / SHAPE_MS)
        self.note = "Keep holding, and tilt it a little"
        if self.progress >= 1 and len(self.frames) >= 12:
            self.takes, self.done, self.note = shapes.Mine.pick([o for _d, o in self.frames]), True, "Recorded"

    def _move(self, now, p, size, speed, t) -> None:
        if t.start is None:
            self.note = f"Make the movement, then stop. {len(self.takes)} of {TAKES} done"
            if speed > GO and now - t.born > SETTLE_MS:
                t.start, t.slow = now - 130, None
            return
        self.note = "Recording"
        if speed >= STOP and now - t.start < 4500:
            t.slow = None
            return
        t.slow = t.slow or now
        if now - t.slow < STOP_MS:
            return
        under = [x for x in t.trail if t.start <= x[0] <= t.slow]
        t.start = t.slow = None
        drawing = sum(x[3] for x in under) * 2 > len(under)
        path = np.array([x[1] if drawing else x[2] for x in under])
        t.trail.clear()
        if len(path) < 5 or moves.span(path) < moves.LEAST * size:
            self.note = "That was very small. Make it bigger"
            return
        if self.drawing not in (None, drawing):
            self.note = "Keep the same hand shape each time"
            return
        path = moves.even(path)
        if self.takes and moves.Mine([*self.takes, path]).agree < .74:
            self.note = "That one was different. Do it the same way as the first"
            return
        self.drawing = drawing
        self.takes.append(path)
        self.progress = len(self.takes) / TAKES
        if len(self.takes) >= TAKES:
            self.done, self.note = True, "Recorded"

    def gesture(self, name: str, command: str) -> Gesture:
        return Gesture(name, command, kind=self.kind, takes=[np.asarray(t).tolist() for t in self.takes], drawing=bool(self.drawing))

    def looks_like(self, things: Store | None = None) -> str:
        """A warning when it would be mixed up with something else, or ""."""
        if self.kind == "shape":
            named = Counter(shapes.read(np.asarray(f, np.float32))[0] for f in self.takes).most_common(1)[0]
            key = named[0] if named[1] * 2 > len(self.takes) else ""
            if key in TAKEN:
                return f"This looks like {shapes.NAMES[key].lower()}, which already works {TAKEN[key]}. Try another shape."
        else:
            key = Counter(moves.read(t, .6, moves.span(t) / 3, bool(self.drawing))[0] for t in self.takes).most_common(1)[0][0]
        for g in (things or store()).items:
            r = g.reader()
            same = g.known == key if g.known else (g.kind == self.kind and g.drawing == bool(self.drawing) and any(
                r.fit(np.asarray(t, np.float32)) >= .5 for t in self.takes))
            if same and (key or not g.known):
                return f"This is very close to your gesture {g.name}. They may get mixed up."
        return ""


class _Empty:
    items: list = []
    version = 0
