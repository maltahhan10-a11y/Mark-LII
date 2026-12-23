"""Face ID: the owner's face opens Jarvis and unlocks it.

Two ways, chosen by `face_unlock` in the config:

    hello    Windows Hello. With an infrared camera this is the same check as
             the Windows sign-in: it reads depth, so a photo does not pass.
             Its dialog also takes the PIN; Windows does not let that be
             turned off.
    camera   Any ordinary webcam, matched against the face saved with "learn
             my face". It is convenience, not a bank vault: a flat camera
             cannot measure depth, so before it unlocks anything it asks for
             a head turn in a direction picked at random, which a photo
             cannot do. A video made for the purpose could still pass.
    auto     hello when a face is enrolled there, otherwise the camera.
    off      no face check.

Irreversible actions (core/confirm.py) only ever use Windows Hello: noticing a
face in the room is not consent to delete something.
"""
from __future__ import annotations

import random
import threading
import time
from collections import deque
from dataclasses import dataclass
from typing import Callable

import numpy as np

UNLOCK_THRESHOLD = 0.42      # stricter than the 0.363 used to greet people by name
AGREEING_FRAMES = 3          # looks in a row that must match
TURN = 0.17                  # change in nose position, in eye distances, that counts as a turn
TURN_TIMEOUT = 7.0


@dataclass
class Result:
    ok: bool
    method: str = ""         # hello | camera
    detail: str = ""

    def __bool__(self) -> bool:
        return self.ok


def _cfg() -> dict:
    from core import models
    return models.config()


def mode() -> str:
    m = str(_cfg().get("face_unlock") or "auto").strip().lower()
    return m if m in ("auto", "hello", "camera", "off") else "auto"


def _hello_face() -> bool:
    from core.win import hello
    return hello.face_ready()


def _hello_any() -> bool:
    from core.win import hello
    return hello.available()


def owner_enrolled() -> bool:
    return owner_views() is not None


def method() -> str:
    """How the owner would be checked right now: 'hello', 'camera' or ''."""
    m = mode()
    if m == "off":
        return ""
    if m in ("auto", "hello") and _hello_face():
        return "hello"
    if m in ("auto", "camera") and owner_enrolled():
        return "camera"
    # No face anywhere yet. Hello with a fingerprint or PIN still beats nothing.
    return "hello" if m != "camera" and _hello_any() else ""


def describe() -> str:
    how = method()
    if how == "hello":
        return ("Face ID: Windows Hello." if _hello_face() else
                "Face ID: Windows Hello, with a fingerprint or PIN until a face is enrolled.")
    if how == "camera":
        return "Face ID: webcam, matched on this PC."
    if mode() == "off":
        return "Face ID: off."
    return "Face ID: not set up. Say 'learn my face', or enrol a face in Windows Hello."


# ── matching ────────────────────────────────────────────────────────────────

_views: tuple[object, np.ndarray | None] = (None, None)


def owner_views() -> np.ndarray | None:
    """The owner's stored faces as unit rows, re-read only when they change."""
    global _views
    from actions import face_id as fid
    from core import guardian
    names = tuple(guardian.owner_faces())
    try:
        st = fid.FACES_PATH.stat()
        stamp = (st.st_mtime_ns, st.st_size, names)
    except OSError:
        return None
    if _views[0] == stamp:
        return _views[1]
    people = fid._load_faces()
    rows = [np.asarray(s, dtype=np.float32).ravel() for n in names for s in people.get(n, [])]
    rows = [r / (np.linalg.norm(r) or 1.0) for r in rows if r.size]
    table = np.stack(rows) if rows else None
    _views = (stamp, table)
    return table


def score(embedding, views: np.ndarray) -> float:
    e = np.asarray(embedding, dtype=np.float32).ravel()
    return float((views @ (e / (np.linalg.norm(e) or 1.0))).max())


def yaw(face) -> float:
    """How far the head is turned, from YuNet's landmarks: the nose's distance
    from the midpoint of the eyes, in eye distances. Positive means the nose
    points towards the right of the picture, which is the person's own left."""
    rx, _ry, lx, _ly, nx = (float(v) for v in face[4:9])
    return (nx - (rx + lx) / 2) / (abs(lx - rx) or 1.0)


def _same_place(a, b) -> bool:
    ax, ay = a[0] + a[2] / 2, a[1] + a[3] / 2
    bx, by = b[0] + b[2] / 2, b[1] + b[3] / 2
    reach = 0.5 * max(float(a[2]), float(b[2]))
    return abs(ax - bx) < reach and abs(ay - by) < reach


class Check:
    """The decision itself, fed one frame's face at a time.

    Kept apart from the camera so it can be tested with made-up frames:
    `see(face, score)` returns "yes" once satisfied, else what is still needed.
    """

    def __init__(self, turn: bool, rng: random.Random | None = None):
        self.want_turn = turn
        self.direction = (rng or random.SystemRandom()).choice(("left", "right")) if turn else ""
        self.stage = "match"                       # match -> turn -> return -> yes
        self._run = 0
        self._last = None
        self._straight: deque[float] = deque(maxlen=5)
        self._turn_from = 0.0

    def _restart(self) -> str:
        self.stage, self._run, self._last = "match", 0, None
        self._straight.clear()
        return self.stage

    def see(self, face, match: float | None) -> str:
        if self.stage == "yes":
            return "yes"
        if face is None:
            return self._restart()
        # The face that turns has to be the face that matched. If it jumps
        # across the picture, somebody else (or a photo) has taken its place.
        if self._last is not None and not _same_place(self._last, face):
            return self._restart()
        self._last = face
        angle = yaw(face)
        good = match is not None and match >= UNLOCK_THRESHOLD
        if self.stage == "match":
            if not good:
                self._run = 0
                return self.stage
            self._run += 1
            self._straight.append(angle)
            if self._run >= AGREEING_FRAMES:
                if not self.want_turn:
                    self.stage = "yes"
                else:
                    self._turn_from = float(np.median(self._straight))
                    self.stage = "turn"
        elif self.stage == "turn":
            moved = angle - self._turn_from
            wanted = 1 if self.direction == "left" else -1
            if moved * wanted >= TURN:
                self.stage, self._run = "return", 0
            elif moved * wanted <= -TURN:
                return self._restart()             # turned the wrong way
        elif self.stage == "return":
            # Facing the camera again, and still the owner.
            if abs(angle - self._turn_from) < TURN * 0.7:
                self._run = self._run + 1 if good else 0
                if self._run >= 2:
                    self.stage = "yes"
        return self.stage


# ── the camera ──────────────────────────────────────────────────────────────

def frames(deadline: float, cancel: threading.Event | None = None):
    """Camera frames until `deadline`: from the gesture engine when it is
    already running, otherwise from a camera opened (and kept open) here."""
    import contextlib

    from actions import face_id as fid
    from core.camera import open_camera

    def done() -> bool:
        return time.monotonic() > deadline or (cancel is not None and cancel.is_set())

    while not done():
        got = False
        while not done():
            some = fid._borrow_frames(1, 0.0)
            if not some:
                break
            got = True
            yield some[0]
        if got or done():
            continue
        try:
            from core.gestures import camera_lease
        except Exception:
            camera_lease = contextlib.nullcontext
        with camera_lease():
            cap = open_camera(int(_cfg().get("camera_index", 0) or 0), size=(640, 480), fps=30)
            if cap is None:
                time.sleep(0.4)                    # the gesture engine may be opening it right now
                continue
            try:
                misses = 0
                while not done() and misses < 15:
                    ok, frame = cap.read()
                    if ok and frame is not None:
                        misses = 0
                        yield frame
                    else:
                        misses += 1
                        time.sleep(0.03)
            finally:
                cap.release()


def check_camera(timeout: float, turn: bool, say: Callable[[str], None] | None = None,
                 cancel: threading.Event | None = None) -> Result:
    from actions import face_id as fid
    views = owner_views()
    if views is None:
        return Result(False, "camera", "no owner face is saved")
    engine, err = fid._load()
    if err:
        return Result(False, "camera", err)
    check, told, seen_frame, best = Check(turn), "", False, 0.0
    turn_until = 0.0
    for frame in frames(time.monotonic() + timeout, cancel):
        seen_frame = True
        faces = fid._detect(engine, frame)
        face = faces[0] if faces else None
        match = None
        # Embedding is the slow step, so it is skipped while the head turns.
        if face is not None and check.stage != "turn":
            match = score(fid._embed(engine, frame, face), views)
            best = max(best, match)
        stage = check.see(face, match)
        if stage == "yes":
            return Result(True, "camera", f"matched at {best:.2f}")
        if stage == "turn" and not turn_until:
            turn_until = time.monotonic() + TURN_TIMEOUT
        if turn_until and stage == "turn" and time.monotonic() > turn_until:
            check, turn_until = Check(turn), 0.0
        elif stage == "match":
            turn_until = 0.0
        if stage != told and say is not None:
            told = stage
            text = {"turn": f"Turn your head slowly to your {check.direction}.",
                    "return": "Now look at the camera."}.get(stage)
            if text:
                say(text)
    if not seen_frame:
        return Result(False, "camera", "camera unavailable")
    return Result(False, "camera", f"no match (best {best:.2f}, needs {UNLOCK_THRESHOLD:.2f})")


# ── the front door ──────────────────────────────────────────────────────────

def authenticate(reason: str, timeout: float = 30.0, unlocking: bool = True,
                 say: Callable[[str], None] | None = None,
                 cancel: threading.Event | None = None) -> Result:
    """Check that the owner is here. Blocks for up to `timeout` seconds.

    `unlocking` is False for the ordinary start-up look, where nothing is
    locked yet. The head turn is asked for when it is True, or always or never
    according to `face_unlock_liveness`.
    """
    how = method()
    if not how:
        return Result(False, "", "Face ID is not set up")
    if how == "hello":
        from core.win import hello
        ok = hello.verify(reason, timeout=timeout, cancel=cancel)
        return Result(ok, "hello", "" if ok else "not confirmed")
    when = str(_cfg().get("face_unlock_liveness") or "unlock").lower()
    turn = when == "always" or (when != "never" and unlocking)
    return check_camera(timeout, turn, say=say, cancel=cancel)


def may_enrol() -> str:
    """Before the owner's face is replaced: '' if that is allowed, else why
    not. Otherwise anybody at an open PC could teach it their own face."""
    if _hello_any():
        from core.win import hello
        return "" if hello.verify("Save a new face for Face ID", timeout=45) else "Not confirmed, so I kept the face I have."
    if not owner_enrolled():
        return ""
    if check_camera(12.0, turn=False).ok:
        return ""
    return ("I only learn a new face from the face I already know, and this isn't it. Set up a Windows Hello PIN "
            "to confirm it that way, or delete config/faces.json to start over.")
