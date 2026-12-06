"""Learn the user's gestures the way the voice lock learns their voice.

"Learn my voice" is a beep, fifteen seconds of talking, a beep. This is the
same thing for hands: the session walks down the command list and, for each
one, asks for about fifteen seconds of the gesture -- talking you through the
angles and distances as it records -- and then, straight after, fifteen
seconds of each of the ordinary movements that most resemble *that* gesture:
a hand on the chin after the pinch, a loosely curled hand at rest after the
fist, talking with your hands after the open palm. Those distractors are
bound to the command they were recorded against (`core.gesture_poses`
`DISTRACTORS`), so what the model learns is not "hands on chins do nothing"
but "a hand on a chin is not a pinch" -- which is both truer and what stops
the assistant waking when you sit and think.

Frames come from wherever the camera already is. Inside a session the
`GestureEngine` owns it, so the enroller taps the engine's worker
(`EngineSource`) and detection is suspended while it records -- recording a
pinch must not also perform one. From the terminal there is no engine, so
`CameraSource` opens the camera itself.

Nothing here needs a keyboard. Instructions are spoken (macOS `say`, or
printed where that is unavailable), a high beep starts each clip and a low
one ends it, and when the list is done the model is trained and, in a
session, hot-swapped into the running engine.
"""
from __future__ import annotations

import math
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from core.gesture_model import (
    BASE_DIR, MODEL_FILE, PoseClassifier, Sample, counts, evaluate,
    load_dataset, replace_samples, train,
)
from core.gesture_poses import (
    BY_LABEL, COMMAND_LABELS, Pose, distractors_for,
)

CLIP_SECONDS = 15.0        # per pose, as asked for
MIN_CLIP_FRAMES = 40       # fewer than this and the clip is redone once
MIN_TRAIN_FRAMES = 40      # a class thinner than this is left out of the fit
SETTLE_SECONDS = 1.2       # between "go" and the first kept frame


# ── speaking and beeping ────────────────────────────────────────────────────

def say(text: str, log: Callable[[str], None] | None = None) -> None:
    """Read `text` out loud, blocking until it has been said.

    macOS `say` is used because it needs no model, no network and no audio
    plumbing of our own, and its latency is nil. Everywhere else the text is
    printed, which is what the CLI wants anyway.
    """
    if log is not None:
        log(text)
    if sys.platform == "darwin":
        try:
            subprocess.run(["say", "-r", "185", text], check=False,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           timeout=30)
            return
        except Exception:
            pass
    if log is None:
        print(text)


def beep(freq: float, seconds: float) -> None:
    """The voice lock's tone, so a clip starts and ends the way enrolment does."""
    try:
        from core.voice_gate import _beep
        _beep(freq, seconds)
    except Exception:
        pass


# ── frame sources ───────────────────────────────────────────────────────────

Sink = Callable[[list, list[str], float], None]


class EngineSource:
    """Frames from the running `GestureEngine`; detection paused meanwhile."""

    def __init__(self, engine):
        self.engine = engine

    @property
    def ready(self) -> bool:
        return bool(getattr(self.engine, "running", False)) and not self.engine.paused

    def arm(self, sink: Sink) -> None:
        self.engine.arm_capture(sink)

    def disarm(self) -> None:
        self.engine.disarm_capture()

    def reload(self) -> bool:
        return bool(self.engine.reload_model())

    def close(self) -> None:
        self.engine.disarm_capture()


class CameraSource:
    """Own camera and landmarker, for the terminal tool.

    Runs the capture loop on its own thread from `open()` so the enroller's
    timing code is the same whichever source it is given.
    """

    def __init__(self, camera_index: int = 0, fps: int = 20):
        self.camera_index = camera_index
        self.fps = fps
        self._sink: Sink | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.error: str | None = None
        self.frames = 0
        self.hands_seen = 0

    @property
    def ready(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def open(self) -> bool:
        import cv2

        from core.gestures import ensure_model  # noqa: F401  (downloads it)

        try:
            backend = cv2.CAP_AVFOUNDATION if sys.platform == "darwin" else cv2.CAP_ANY
        except AttributeError:
            backend = 0
        cap = cv2.VideoCapture(self.camera_index, backend)
        if not cap.isOpened():
            cap = cv2.VideoCapture(self.camera_index)
        if not cap.isOpened():
            self.error = f"camera {self.camera_index} would not open"
            return False
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, 1280)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 720)
        self._cap = cap
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="gesture-enroll-cam",
                                        daemon=True)
        self._thread.start()
        return True

    def _run(self) -> None:
        import cv2
        import mediapipe as mp
        from mediapipe.tasks import python as mp_python
        from mediapipe.tasks.python import vision

        from core.gestures import ensure_model

        options = vision.HandLandmarkerOptions(
            base_options=mp_python.BaseOptions(
                model_asset_path=str(ensure_model()),
                delegate=mp_python.BaseOptions.Delegate.CPU,
            ),
            running_mode=vision.RunningMode.VIDEO,
            num_hands=2,
            min_hand_detection_confidence=0.5,
            min_tracking_confidence=0.5,
        )
        budget = 1.0 / max(self.fps, 1)
        try:
            with vision.HandLandmarker.create_from_options(options) as lm:
                while not self._stop.is_set():
                    started = time.monotonic()
                    ok, frame = self._cap.read()
                    if not ok:
                        time.sleep(0.05)
                        continue
                    frame = cv2.flip(frame, 1)      # mirrored, as the engine does
                    h, w = frame.shape[:2]
                    rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
                    image = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb)
                    try:
                        result = lm.detect_for_video(image, int(started * 1000))
                    except Exception:
                        continue
                    hands = list(getattr(result, "hand_landmarks", None) or [])
                    names = []
                    for group in getattr(result, "handedness", None) or []:
                        try:
                            names.append(group[0].category_name)
                        except Exception:
                            names.append("Right")
                    self.frames += 1
                    self.hands_seen = len(hands)
                    sink = self._sink
                    if sink is not None:
                        sink(hands, names, h / w if w else 1.0)
                    left = budget - (time.monotonic() - started)
                    if left > 0:
                        time.sleep(left)
        except Exception as exc:
            self.error = str(exc)
        finally:
            try:
                self._cap.release()
            except Exception:
                pass

    def arm(self, sink: Sink) -> None:
        self._sink = sink

    def disarm(self) -> None:
        self._sink = None

    def reload(self) -> bool:
        return True

    def close(self) -> None:
        self._sink = None
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=3)
            self._thread = None


# ── the plan ────────────────────────────────────────────────────────────────

@dataclass
class Step:
    pose: Pose
    seconds: float
    kind: str                       # "command" | "distractor"
    cues: list[tuple[float, str]] = field(default_factory=list)

    @property
    def label(self) -> str:
        return self.pose.label


# What is said while a command is being held. Spread across the clip so the
# reference set gets the angles and distances that actually stop misreads,
# without anyone having to remember to move.
_COMMAND_CUES = (
    "Square to the camera.",
    "Now turn your wrist slowly, left and right.",
    "Bring it closer, then push it back.",
    "Move it around the frame.",
    "Now the other hand.",
)


def _spread(texts, seconds: float) -> list[tuple[float, str]]:
    texts = [t for t in texts if t]
    if not texts:
        return []
    gap = seconds / len(texts)
    return [(i * gap, t) for i, t in enumerate(texts)]


def plan(commands=None, seconds: float = CLIP_SECONDS,
         distractors: bool = True) -> list[Step]:
    """The steps, in order: each command, then its own distractors."""
    wanted = list(commands) if commands else list(COMMAND_LABELS)
    steps: list[Step] = []
    for name in wanted:
        pose = BY_LABEL[name]
        steps.append(Step(pose, seconds, "command", _spread(_COMMAND_CUES, seconds)))
        if not distractors:
            continue
        for d in distractors_for(name):
            cues = _spread([v.capitalize().rstrip(".") + "." for v in d.variations],
                           seconds)
            steps.append(Step(d, seconds, "distractor", cues))
    return steps


# ── the session ─────────────────────────────────────────────────────────────

@dataclass
class ClipResult:
    label: str
    frames: int
    seconds: float
    retried: bool = False


class GestureEnroller:
    """Runs a plan against a frame source, then trains.

    `say` is called with every instruction; `log` with progress lines that
    should not be spoken. Both default to sensible things. `cancel()` from
    another thread stops the session at the next opportunity.
    """

    def __init__(self, source, say_fn: Callable[[str], None] | None = None,
                 log: Callable[[str], None] | None = None, beeps: bool = True,
                 replace: bool = False):
        self.source = source
        self._say = say_fn or (lambda t: say(t, log))
        self._log = log or (lambda m: print(f"  {m}"))
        self.beeps = beeps
        self.replace = replace
        self._cancel = threading.Event()
        self.clips: list[ClipResult] = []
        self.samples: list[Sample] = []

    def cancel(self) -> None:
        self._cancel.set()

    @property
    def cancelled(self) -> bool:
        return self._cancel.is_set()

    # -- one clip

    def record(self, step: Step) -> tuple[ClipResult, list[Sample]]:
        """Speak the instruction, beep, record for `step.seconds`, beep."""
        pose = step.pose
        kept: list[Sample] = []
        lock = threading.Lock()
        started = [0.0]
        warned_two = [False]

        def sink(hands, names, aspect):
            t = time.monotonic()
            if t - started[0] < SETTLE_SECONDS or not hands:
                return
            if len(hands) > 1 and not pose.two_hands:
                # The other hand wandered in; it is almost certainly not
                # making this pose and would poison the class.
                warned_two[0] = True
                return
            rows = []
            for i, lms in enumerate(hands):
                rows.append(Sample(
                    label=pose.label,
                    hand=names[i] if i < len(names) else "Right",
                    aspect=aspect,
                    lms=[[lm.x, lm.y, getattr(lm, "z", 0.0) or 0.0] for lm in lms],
                    source="enroll",
                ))
            with lock:
                kept.extend(rows)

        if step.kind == "command":
            self._say(f"{pose.title}. {pose.prompt}")
        else:
            self._say(f"Now something that is not a {BY_LABEL[pose.guards].title.lower()}. "
                      f"{pose.title}. {pose.prompt}")
        if self._cancel.is_set():
            return ClipResult(pose.label, 0, 0.0), []

        self._say("Go.")
        started[0] = time.monotonic()
        self.source.arm(sink)
        if self.beeps:
            beep(880, 0.15)
        try:
            t0 = time.monotonic()
            cues = list(step.cues)
            while True:
                elapsed = time.monotonic() - t0
                if elapsed >= step.seconds or self._cancel.is_set():
                    break
                if cues and elapsed >= cues[0][0]:
                    _, text = cues.pop(0)
                    self._say(text)          # blocking; capture carries on
                    continue
                time.sleep(0.05)
        finally:
            self.source.disarm()
        if self.beeps:
            beep(660, 0.12)

        with lock:
            rows = list(kept)
        if warned_two[0]:
            self._log(f"{pose.label}: frames with two hands in shot were skipped")
        return ClipResult(pose.label, len(rows), step.seconds), rows

    # -- the whole list

    def run(self, commands=None, seconds: float = CLIP_SECONDS,
            distractors: bool = True, train_after: bool = True,
            on_step: Callable[[int, int, Step], None] | None = None) -> dict:
        steps = plan(commands, seconds, distractors)
        if not steps:
            return {"ok": False, "error": "nothing to record"}
        if not getattr(self.source, "ready", True):
            return {"ok": False, "error": "no camera frames available"}

        n_cmd = sum(1 for s in steps if s.kind == "command")
        mins = math.ceil(sum(s.seconds + 6 for s in steps) / 60)
        self._say(f"Learning {n_cmd} gesture{'s' if n_cmd != 1 else ''}. "
                  f"About {mins} minutes. Keep one hand in view, and after "
                  "each gesture I'll ask for the everyday movements that look "
                  "like it, so I know not to react to those.")

        recorded: dict[str, list[Sample]] = {}
        for i, step in enumerate(steps, 1):
            if self._cancel.is_set():
                break
            if on_step is not None:
                on_step(i, len(steps), step)
            self._log(f"[{i}/{len(steps)}] {step.kind}: {step.label}")
            clip, rows = self.record(step)
            if clip.frames < MIN_CLIP_FRAMES and not self._cancel.is_set():
                self._say("I barely saw your hand. Let's do that one again.")
                clip, rows = self.record(step)
                clip.retried = True
            self.clips.append(clip)
            recorded.setdefault(step.label, []).extend(rows)
            self._log(f"{step.label}: {clip.frames} frames")

        self.samples = [s for rows in recorded.values() for s in rows]
        if self._cancel.is_set() and not self.samples:
            return {"ok": False, "error": "cancelled", "clips": self.clips}

        # Persist. Learning a pose again ADDS to what is already known: a
        # second take at a different hour, in different light, with the
        # laptop at a different angle, is exactly the variety the classifier
        # is short of. The archive therefore only ever grows; `train` decides
        # how much of it to load (see gesture_model.budget). `replace=True`
        # is the escape hatch for a take that was genuinely bad.
        labels = list(recorded)
        if self.replace:
            dropped, written = replace_samples(labels, self.samples)
        else:
            from core.gesture_model import append_samples
            dropped, written = 0, append_samples(self.samples)
        have = counts(load_dataset())
        totals = ", ".join(f"{l} now {have.get(l, 0)}" for l in labels)
        self._log(f"added {written} frames"
                  + (f" ({dropped} older frames replaced)" if dropped else "")
                  + f" — {totals}")

        out = {
            "ok": True, "cancelled": self._cancel.is_set(),
            "labels": labels, "frames": written, "replaced": dropped,
            "clips": self.clips, "thin": [c.label for c in self.clips
                                          if c.frames < MIN_TRAIN_FRAMES],
        }
        if train_after:
            out.update(self.fit())
        return out

    # -- training

    def fit(self) -> dict:
        """Train on everything recorded so far, save, and reload the engine."""
        samples = load_dataset()
        have = counts(samples)
        usable = [s for s in samples if have[s.label] >= MIN_TRAIN_FRAMES]
        left_out = sorted(k for k, v in have.items() if v < MIN_TRAIN_FRAMES)
        if not usable or len({s.label for s in usable}) < 2:
            return {"trained": False,
                    "error": "not enough recorded poses to train on"}

        self._say("Got it. Give me a moment to learn those.")
        t0 = time.time()
        # What the budget actually did, so the report can say it rather than
        # leaving the user to wonder why 9,000 frames became 45,000 vectors.
        from core.gesture_model import budget
        trimmed, factor = budget(usable, 6)
        model = train(usable)
        model.save(MODEL_FILE)
        report = evaluate(usable, model)
        reloaded = bool(self.source.reload())

        weak = []
        for label, (hit, total) in report["per_class"].items():
            if total and hit / total < 0.85:
                row = report["confusion"][label]
                worst = max(((n, k) for k, n in row.items() if k != label),
                            default=(0, ""))
                weak.append((label, worst[1]))
        return {
            "trained": True, "seconds": round(time.time() - t0, 1),
            "vectors": int(model.X.shape[0]), "classes": len(model.labels),
            "archived": len(samples), "used": len(trimmed), "augment": factor,
            "accuracy": round(report["accuracy"], 3), "weak": weak,
            "left_out": left_out, "reloaded": reloaded,
            "path": (str(MODEL_FILE.relative_to(BASE_DIR))
                     if MODEL_FILE.is_relative_to(BASE_DIR) else str(MODEL_FILE)),
        }


# ── status / forget ─────────────────────────────────────────────────────────

def status() -> dict:
    have = counts(load_dataset())
    model = PoseClassifier.load()
    learned = [c for c in COMMAND_LABELS if have.get(c, 0) >= MIN_TRAIN_FRAMES]
    guarded = {
        c: [d.label for d in distractors_for(c) if have.get(d.label, 0) >= MIN_TRAIN_FRAMES]
        for c in COMMAND_LABELS
    }
    return {
        "frames": sum(have.values()),
        "learned": learned,
        "missing": [c for c in COMMAND_LABELS if c not in learned],
        "guarded": guarded,
        "model": None if model is None else {
            "classes": len(model.labels), "vectors": int(model.X.shape[0]),
        },
    }


def describe_status() -> str:
    s = status()
    if not s["frames"]:
        return ("I haven't learned your gestures yet. Say 'learn my gestures' "
                "and I'll walk you through them.")
    names = ", ".join(BY_LABEL[c].title.lower() for c in s["learned"]) or "none"
    parts = [f"I've learned {len(s['learned'])} of {len(COMMAND_LABELS)} gestures: {names}."]
    if s["missing"]:
        parts.append("Still to learn: "
                     + ", ".join(BY_LABEL[c].title.lower() for c in s["missing"]) + ".")
    thin = [c for c in s["learned"] if not s["guarded"][c]]
    if thin:
        parts.append("No don't-fire examples yet for "
                     + ", ".join(BY_LABEL[c].title.lower() for c in thin) + ".")
    if s["model"] is None:
        parts.append("The model hasn't been trained yet.")
    else:
        parts.append(f"The model is live with {s['model']['classes']} poses.")
    return " ".join(parts)


def forget(labels=None) -> dict:
    """Drop recorded frames (all, or for the given commands and their
    distractors) and the model built from them."""
    from core.gesture_model import DATASET_FILE
    if labels:
        drop = []
        for c in labels:
            drop.append(c)
            drop += [d.label for d in distractors_for(c)]
        dropped, _ = replace_samples(drop, [])
    else:
        dropped = len(load_dataset())
        DATASET_FILE.unlink(missing_ok=True)
    MODEL_FILE.unlink(missing_ok=True)
    return {"dropped": dropped, "model_removed": True}
