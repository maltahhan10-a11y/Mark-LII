"""Bare-hand gesture control for MARK LII.

A Python port of the hand-tracking engine from Jared Rhodes' `barehands`
(https://github.com/jaredrhod/barehands, stage.html). The pinch signature, the
clap gate and the release hysteresis below are transcribed from that project's
fitted thresholds -- the comments name the barehands revision each rule came
from so they stay traceable.

Barehands runs MediaPipe in the browser and drives glass cards. MARK LII runs
it headless on a worker thread and drives the assistant itself:

    CLAP        two open palms, fingers up, brought together  -> wake if asleep,
                                                                 else open the hub
    SWIPE       open palm thrown sideways across the frame    -> hide the hub
    TAP         a quick pinch on a hand that stays still      -> wake / enable
    THRUST      open palm pushed at the camera                -> halt / mute
    PINCH-DRAG  pinch and move                                -> drag the orb; let go
                                                                 moving to throw it
    KNOB        index + middle out, THUMB OUT, hand rotated   -> volume
    SLIDER      index + middle out, THUMB TUCKED, up or down   -> brightness
    FIST        a closed fist, held                           -> mute the mic
    TWO-PINCH   pinch with both hands, move apart/together    -> resize the orb, and pull
                                                                 it open past its largest
                turn the two hands like a wheel               -> turn the reactor
    ANY HAND    held up or moved about                        -> the reactor faces it

The last two are *held* states rather than one-shot events: the mic stays
muted for exactly as long as a fist is visible, and the orb tracks the hands
continuously while both stay pinched. Neither goes through the fire cooldowns,
which exist to stop a single pose being counted twice.

The two dials are continuous rather than one-shot: they arm once the pose has
held for a few frames, then emit one step per unit of travel, so a slow
movement is a fine adjustment and a large one is coarse. They are the only
gestures exempt from the fire cooldowns, which exist to stop a single pose
being counted twice.

The thumb is what separates them, and that is deliberate. Both dials use the
same two fingers, so the hand only has to learn one shape: thumb out and you
are turning a knob, thumb tucked and you are sliding a slider. It also keeps
them clear of the pinch -- both require the thumb to be well away from the
index tip (DIAL_MIN_GAP), which is the one thing a pinch cannot be.

Geometry alone is not enough, and three layers sit on top of it. Each one can
only ever *veto* or *correct* a reading, never invent one, so a machine with
none of them trained still behaves exactly as it did before:

* A canned prior. MediaPipe ships a gesture recogniser trained by Google on a
  very large hand corpus; when it is confident a hand is a closed fist, an
  open palm or a peace sign, that outranks the fitted pinch ceiling. This is
  what stops a fist seen side-on from reading as a pinch, and it needs no
  data from you.
* Your own reference set. `core.gesture_model` matches the landmarks against
  frames you recorded yourself (`tools/gesture_trainer.py`), including the
  idle poses that must never fire anything -- a hand on a chin, a hand on the
  mouse, a hand holding a mug. A hand the model calls idle, or does not
  recognise at all, drives nothing.
* A face zone, OFF by default. It held back any hand sitting inside the
  detected face box, on the grounds that such a hand is usually resting or
  scratching. With a trained pose model that reasoning no longer holds --
  the model already knows a chin-rest from a pinch, and the zone only
  stopped deliberate gestures made in front of the face. Set
  `gesture_face_guard` true in the config to bring it back.

Two coordinate spaces are in play, and mixing them silently breaks the fitted
thresholds:

* Signature space -- span, pinch gap, arch ratios, palm aspect. Barehands
  fitted these against a 1920x1080 capture, where MediaPipe's per-axis
  normalisation stretches y by 16/9 relative to x. Every pose measurement below
  runs on landmarks pre-scaled into that same space, so the numbers transfer
  whatever resolution the camera actually hands us.
* Width units -- cursor position, hand speed, inter-hand distance for the clap.
  These are isotropic (y scaled by frame height/width). Barehands' pixel
  thresholds, tuned on a ~1440px window, are divided by 1440 to land here.
"""
from __future__ import annotations

import contextlib
import json
import math
import sys
import threading
import time
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
CONFIG_DIR = BASE_DIR / "config"
CONFIG_FILE = CONFIG_DIR / "api_keys.json"
MODEL_PATH = CONFIG_DIR / "models" / "hand_landmarker.task"

MODEL_URL = (
    "https://storage.googleapis.com/mediapipe-models/hand_landmarker/"
    "hand_landmarker/float16/1/hand_landmarker.task"
)

# Google's canned recogniser. It returns the same 21 landmarks as the plain
# landmarker plus a label from its own training set, so running it costs one
# small classifier head on top of tracking we were doing anyway.
CANNED_MODEL_PATH = CONFIG_DIR / "models" / "gesture_recognizer.task"
CANNED_MODEL_URL = (
    "https://storage.googleapis.com/mediapipe-models/gesture_recognizer/"
    "gesture_recognizer/float16/1/gesture_recognizer.task"
)

# The learned layers are optional: no numpy, no reference set, no problem --
# the engine falls back to pure geometry, which is what it always was.
try:
    from core import gesture_poses, hand_shapes
    from core.gesture_model import PoseClassifier, PoseVoter
    _POSE_LAYER = True
except Exception:  # numpy missing, or a broken checkout
    gesture_poses = None
    PoseClassifier = None
    PoseVoter = None
    _POSE_LAYER = False

# Barehands was tuned against a ~1440px-wide window; its pixel/second and pixel
# thresholds are converted to width units by this divisor.
_BH_WIDTH = 1440.0

# ...and against a 1920x1080 capture, which is the aspect its pose signatures
# assume. CAPTURE_SIZE asks the camera for the same shape so the correction
# below is usually a no-op.
_BH_FRAME_ASPECT = 9.0 / 16.0
CAPTURE_SIZE = (1280, 720)
# The camera's real ceiling at 720p. Detection costs the same at any input
# size (MediaPipe rescales internally), so the frame rate is where the
# responsiveness lives, not the resolution.
CAPTURE_FPS = 30
_CAMERA_PERIOD = 1.0 / CAPTURE_FPS
# Tracking at 30 fps costs ~80% of a core, and for most of the day the
# camera is looking at an empty chair. So the engine only runs flat out
# while there is a hand to follow: it idles at IDLE_FPS, and the frame a
# hand first appears in pulls it straight back up to full rate. Detection
# still happens every idle frame, so nothing is missed -- it is just
# noticed up to one idle period later, and every frame of the gesture
# itself is then seen at full speed.
IDLE_FPS = 10
HOT_AFTER_S = 2.0        # keep full rate this long after the last hand
REST_FPS = 5              # nobody has raised a hand for REST_AFTER_S: look less often
REST_AFTER_S = 45.0

GHOST_BIRTH_SPEED = 900.0 / _BH_WIDTH   # v19.2 birth-speed gate
FAST_HAND_SPEED = 800.0 / _BH_WIDTH     # v3.9.8 speed-aware release
SELF_HEAL_SPEED = 500.0 / _BH_WIDTH     # v3.9.8 ghost self-heal
PROBATION_SPEED = 600.0 / _BH_WIDTH     # v3.9.15 probation skip-at-speed

# MARK LII gesture tuning (not from barehands -- these map poses to actions).
TAP_MAX_MS = 400.0
TAP_MAX_TRAVEL = 0.10
SWIPE_WINDOW_MS = 600.0
SWIPE_MIN_TRAVEL = 0.45
SWIPE_GAP_MS = 220.0         # a palm lost for this long in mid-sweep is still the same one
THRUST_WINDOW_MS = 450.0
THRUST_GROWTH = 1.55

# A pinch that outlives the tap window and travels becomes a drag.
DRAG_MIN_TRAVEL = 0.035

# The finger dials. A pose must survive DIAL_ARM_FRAMES before it counts, which
# keeps a hand passing through "one finger up" on its way somewhere else from
# grabbing the volume. DIAL_STEP is the travel, in width units, that one step
# costs: at 0.035 a comfortable vertical sweep of the hand is worth about nine
# steps, which is a usable range without being twitchy.
DIAL_ARM_FRAMES = 4
DIAL_STEP = 0.035

# Both dials are held on index + middle; the thumb picks which one.
DIAL_FINGERS = (True, True, False, False)

# The thumb must be at least this far from the index tip, relative to hand
# span, before either dial arms. A pinch lives below 0.38, so nothing that
# qualifies here can also be read as a pinch.
DIAL_MIN_GAP = 0.55

# One volume step per this much rotation. At 22 degrees a quarter turn of the
# wrist is about four steps, which is roughly how far a physical volume knob
# travels for the same change.
DIAL_ANGLE_STEP = math.radians(22.0)

# Below this, the thumb and fingertips are too close together for the angle
# between them to be stable enough to measure.
DIAL_MIN_ARM = 0.35

COOLDOWNS = {"summon": 2.5, "dismiss": 1.2, "wake": 0.8, "halt": 2.0}

# Said once per process, not once per engine.
_WARNED_NO_MODEL = False

# ── the learned layers ----------------------------------------------------
# A pose has to win a majority of a short window before it is believed. One
# frame is never enough: the tracker drops landmarks, and a hand passes
# through half the vocabulary on its way from the desk to the camera.
POSE_WINDOW = 5
POSE_NEED = 3
POSE_MIN_CONF = 0.55

# How sure the canned recogniser has to be before it overrules the fitted
# geometry. High, because it is only ever used to *contradict* a reading the
# thresholds already made.
CANNED_MIN_CONF = 0.70

# Poses the canned model knows that are definitely not a pinch, and -- for
# the first two -- definitely are, or are not, a fist. Everything else it
# reports is left alone.
CANNED_NOT_PINCH = frozenset({
    "Closed_Fist", "Open_Palm", "Victory", "Thumb_Up", "Thumb_Down",
    "Pointing_Up", "ILoveYou",
})
CANNED_FIST = "Closed_Fist"
CANNED_OPEN = "Open_Palm"

# A hand whose palm measures less than this in signature space is far away or
# half out of frame. Both are cases where the landmarks are too coarse for
# the pinch signature to mean anything, and both are where stray fires come
# from. At 0.045 a hand has to be roughly within arm's reach of the camera.
MIN_HAND_SPAN = 0.045

# The face zone, off unless `gesture_face_guard` is set. A hand whose grip
# point lands inside the detected face box, grown by this margin, was taken
# to be resting against a face rather than signalling at a camera -- which
# also refused gestures deliberately made there. The pose model makes that
# call better. Leaving it off also skips the YuNet pass entirely.
FACE_GUARD_MARGIN = 0.10
FACE_CHECK_EVERY = 6
FACE_MODEL = CONFIG_DIR / "models" / "face" / "yunet.onnx"

# ── held mute -------------------------------------------------------------
# A closed fist mutes the microphone for as long as it is held, and opening
# the hand releases it. Unlike every other gesture here this is a *state*, not
# an event, so it does not go through _fire() and has no cooldown.
#
# The two frame counts are deliberately different. Engaging takes a few frames
# so that a hand passing through a fist shape on its way somewhere else -- the
# midpoint of a clap, a hand entering frame -- does not cut the mic. Releasing
# takes longer, because a dropped frame from the tracker reads exactly like an
# opened hand, and a mic that flickers back on mid-sentence is worse than one
# that stays off a beat too long.
FIST_ON_FRAMES = 4
FIST_OFF_FRAMES = 8

# ── two-handed resize ------------------------------------------------------
# THE orb-size gesture: pinch with both hands and move them apart to grow the
# orb, together to shrink it -- only while BOTH hands pinch. The pinch is what
# separates this from the clap (the clap law disqualifies any hand that
# pinched recently), and a hand that is half of a resize is locked out of the
# one-hand pinch gestures (drag, tap) until it lets go.
RESIZE_ARM_FRAMES = 3        # both hands pinched this long before it engages
RESIZE_MIN_SPAN = 0.06       # ignore hands practically on top of each other
RESIZE_DEADZONE = 0.012      # ignore ratio noise smaller than this
RESIZE_DROPOUT_FRAMES = 3    # a pinch lost for this many frames does not end a resize
GLOBAL_LOCKOUT = 0.4
TWIST_DEADZONE = 0.012       # radians: a smaller turn between frames is noise
TWIST_GLITCH = 0.60          # and a larger one is the tracker, not two wrists
GRIP_OFF_FRAMES = 2          # a grip lost for this many frames has been let go
HAND_STEP = 0.012            # how far a hand moves before it is reported again


def _cfg() -> dict:
    try:
        return json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


@dataclass
class _Hand:
    """Per-hand tracking state. Mirrors a barehands `cursor`."""

    x: float = 0.0
    y: float = 0.0
    seeded: bool = False
    history: list[tuple[float, float, float]] = field(default_factory=list)

    pinched: bool = False
    pinch_t: float = 0.0
    pinch_origin: tuple[float, float] = (0.0, 0.0)
    # "never pinched", as a time far enough in the past that every recency
    # window fails closed. Zero would only work by accident: it reads as
    # "pinched at t=0", which is harmless against a monotonic clock in the
    # billions but wrong against any timeline that starts near zero.
    last_pinch_t: float = -1e9
    ok_ema: float = 0.0
    ok_prev: bool = False
    open_prev: bool = False
    bad_run: int = 0
    prob_kill: bool = False
    ghost: bool = False

    dragging: bool = False
    drag_last: tuple[float, float] = (0.0, 0.0)

    # One-Euro filtered pointer and knob angle, for the continuous controls
    # (drag, dials). Detection keeps the raw/EMA values: smoothing a swipe
    # would slow it down, but smoothing a dial is what stops it creeping.
    fx: object = None
    fy: object = None
    fknob: object = None
    sx: float = 0.0
    sy: float = 0.0
    sknob: float = 0.0

    ext: tuple[bool, ...] = (False, False, False, False)
    thumb_out: bool = False         # abducted, not folded across the palm
    pinch_ratio: float = 1.0        # thumb-to-index gap over hand span
    knob_angle: float = 0.0         # thumb -> fingertip angle, radians
    knob_arm: float = 0.0           # length of that vector, in span units
    dial_pose: str | None = None    # the pose currently being held
    dial_frames: int = 0            # how long it has been held
    dial_armed: str | None = None   # the dial actually driving something
    dial_anchor: float = 0.0        # y the next brightness step is measured from
    knob_prev: float = 0.0          # last angle seen, for unwrapping
    knob_accum: float = 0.0         # rotation banked but not yet a step

    fist: bool = False              # every finger folded, thumb not abducted
    span: float = 0.0               # palm length in width units (distance proxy)

    # What the learned layers made of this hand, this frame.
    pose_label: str | None = None   # the voted label, once it has settled
    pose_conf: float = 0.0
    pose_dist: float = 0.0          # distance to the nearest reference frame
    pose_raw: str = ""              # the frame's own read, before voting
    canned: str = ""                # Google's recogniser label
    canned_conf: float = 0.0
    suppressed: bool = False        # this hand drives nothing this frame
    reason: str = ""                # ...and why, for the log
    voter: object = None            # PoseVoter, created on first use

    # For the hand mouse (core/hand_mouse.py): thumb to each fingertip over the
    # hand's size, how far out each finger is, and the knuckles, which hardly
    # move when the fingers pinch.
    near: tuple[float, ...] = (1.0, 1.0, 1.0, 1.0)
    arch: tuple[float, ...] = (1.0, 1.0, 1.0, 1.0)
    knuckles: tuple[float, float] = (0.0, 0.0)

    palm_open: bool = False
    soft_open: bool = False
    last_soft_t: float = 0.0
    hand_up: float = 0.0
    wrist: tuple[float, float] = (0.0, 0.0)
    mcp: tuple[float, float] = (0.0, 0.0)

    span_hist: list[tuple[float, float]] = field(default_factory=list)
    open_hist: list[tuple[float, float, bool]] = field(default_factory=list)
    resized: bool = False           # this pinch is half of a two-hand resize


class _P:
    """A landmark rescaled into barehands' 1920x1080 signature space."""

    __slots__ = ("x", "y", "z")

    def __init__(self, lm, y_scale: float):
        self.x = lm.x
        self.y = lm.y * y_scale
        self.z = getattr(lm, "z", 0.0) or 0.0


def _dist(a, b) -> float:
    return math.hypot(a.x - b.x, a.y - b.y)


def _handedness(result) -> list[str]:
    """"Left"/"Right" per detected hand, as MediaPipe called it.

    Only used to mirror a hand into the pose model's canonical space, and the
    trainer sees frames flipped exactly the same way this loop flips them, so
    what matters is that the two agree -- not which one is anatomically right.
    """
    out: list[str] = []
    for group in getattr(result, "handedness", None) or []:
        try:
            out.append(group[0].category_name)
        except Exception:
            out.append("Right")
    return out


def _canned(result) -> list[tuple[str, float]]:
    """Google's recogniser verdict per hand, ("", 0.0) when it has none."""
    out: list[tuple[str, float]] = []
    for group in getattr(result, "gestures", None) or []:
        try:
            top = group[0]
            out.append((top.category_name, float(top.score)))
        except Exception:
            out.append(("", 0.0))
    return out


def for_tracker(frame):
    """The picture the hand tracker is given: half size, calmed and lit up.

    In a dim room it is the grain that hides a hand, not the darkness. On
    photographs of hands darkened to 30% with a webcam's noise, the tracker
    found none of 15 in the full picture and 12 in this one, with no hands
    seen where there were none; and it takes less time.
    """
    import cv2
    h, w = frame.shape[:2]
    if w > 640:
        frame = cv2.resize(frame, (640, round(640 * h / w)), interpolation=cv2.INTER_AREA)
    light = float(frame[::8, ::8].mean())
    if light >= 80:
        return cv2.blur(frame, (3, 3))
    return cv2.convertScaleAbs(cv2.GaussianBlur(frame, (0, 0), 1.2), alpha=min(4.0, 105 / max(light, 1.0)))


def ensure_model(path: Path | None = None) -> Path:
    """Return the hand_landmarker model path, downloading it once if needed."""
    path = path or MODEL_PATH
    if path.exists() and path.stat().st_size > 0:
        return path
    path.parent.mkdir(parents=True, exist_ok=True)
    print(f"[Gestures] Downloading hand landmark model (~7MB) to {path} ...")
    tmp = path.with_suffix(".partial")
    urllib.request.urlretrieve(MODEL_URL, tmp)  # noqa: S310 - fixed https URL
    tmp.replace(path)
    print("[Gestures] Hand landmark model ready.")
    return path


def ensure_canned_model(path: Path | None = None) -> Path | None:
    """Fetch Google's gesture recogniser, or return None if it cannot be had.

    Optional by design: it is a prior, not a dependency. A machine that cannot
    reach the CDN falls back to the plain landmarker and the geometry, which
    is what the engine ran on before this model existed.
    """
    path = path or CANNED_MODEL_PATH
    if path.exists() and path.stat().st_size > 0:
        return path
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        print(f"[Gestures] Downloading gesture recogniser (~8MB) to {path} ...")
        tmp = path.with_suffix(".partial")
        urllib.request.urlretrieve(CANNED_MODEL_URL, tmp)  # noqa: S310
        tmp.replace(path)
        print("[Gestures] Gesture recogniser ready.")
        return path
    except Exception as exc:
        print(f"[Gestures] Canned prior unavailable ({exc}); using geometry only.")
        return None


class GestureEngine:
    """Watches the webcam on a worker thread and emits named gestures.

    `on_gesture(name, meta)` and `on_drag(dx, dy)` are called from the worker
    thread; Qt callers must hop them onto the GUI thread with a signal.
    """

    def __init__(
        self,
        on_gesture: Callable[[str, dict], None],
        on_drag: Callable[[float, float], None] | None = None,
        on_dial: Callable[[str, int], None] | None = None,
        on_presence: Callable[[int, str], None] | None = None,
        on_hold: Callable[[str, bool], None] | None = None,
        on_resize: Callable[[float], None] | None = None,
        on_grip: Callable[[str, bool], None] | None = None,
        on_twist: Callable[[float], None] | None = None,
        on_hand: Callable[[tuple[float, float, float] | None], None] | None = None,
        on_reading: Callable[[object], None] | None = None,
        on_mine: Callable[[object], None] | None = None,
        on_follow: Callable[[object, str, tuple | None], None] | None = None,
        front: Callable[[], str] | None = None,
        camera_index: int | None = None,
        target_fps: int | None = None,
    ):
        cfg = _cfg()
        self._on_gesture = on_gesture
        self._on_drag = on_drag
        self._on_dial = on_dial
        self._on_presence = on_presence
        # Held states (currently just the fist-mute): (name, active). Called
        # only on a change, so a fist held for a minute costs two calls.
        self._on_hold = on_hold
        # Two-handed resize: the multiplicative change since the last call.
        # Incremental rather than absolute so the engine never has to know
        # what size the thing being resized currently is.
        self._on_resize = on_resize
        # Taking hold and letting go: ("one", ...) for a pinch-drag, ("two", ...)
        # for both hands. The release is what turns a drag into a throw.
        self._on_grip = on_grip
        self._grips = {"one": False, "two": False}
        self._grip_miss = {"one": 0, "two": 0}
        # Two pinched hands turned like a wheel: radians since the last call,
        # clockwise positive.
        self._on_twist = on_twist
        self._twist_angle: float | None = None
        # Where the working hand is in the camera's view, (x, y) from -1 to 1,
        # and how far it leans in radians; None once it has gone. Good for a
        # direction to face, and nothing finer: see _emit_presence.
        self._on_hand = on_hand
        self._hand_at: tuple[float, float, float] | None = None
        # The user's own gestures (core/my_gestures.py): `on_mine(gesture)` when
        # one is made, `on_reading(reading)` when what is being read changes.
        self._on_reading = on_reading
        self._on_mine = on_mine
        # ...and for one that follows the hand while it is held:
        # `on_follow(gesture, "start" | "move" | "end", (x, y) or None)`.
        self._on_follow = on_follow
        self.mouse = None                   # core.hand_mouse.HandMouse, given by the app
        self.steering: int | None = None    # the hand that is the mouse, this picture
        self.mine = None
        self._read_key: tuple = ()
        self._stage_sink: Callable | None = None
        self._stage_picture = False
        self._took: list[float] = []        # recent frame times, for the panel's numbers
        self.stats = {"fps": 0.0, "ms": 0.0}
        self._presence = (0, "")   # last (hand count, pose) actually reported

        self._lost_sweep: tuple[float, list] = (-1e9, [])      # when the last hand went, and its path

        self._fist_on = 0          # consecutive frames with a fist visible
        self._fist_off = 0         # consecutive frames without one
        self._fist_held = False    # what we last told the caller

        self._resize_frames = 0    # frames both hands have been pinched
        self._resize_span = 0.0    # last inter-hand distance emitted from
        self._resize_miss = 0      # frames since both hands were last pinched
        self._camera_index = (
            camera_index
            if camera_index is not None
            else int(cfg.get("camera_index", 0))
        )
        self._target_fps = target_fps or int(cfg.get("gesture_fps", CAPTURE_FPS))
        self._thread: threading.Thread | None = None
        # Capture thread state (see _start_grabber).
        self._grab_thread: threading.Thread | None = None
        self._grab_stop = threading.Event()
        self._grab_new = threading.Condition()
        self._grab_frame = None
        self._grab_seq = 0
        self._grab_all = True               # copy every picture out, or only those asked for
        self._grab_want = threading.Event()
        self._last_hand_at = 0.0
        self._stop = threading.Event()
        self._paused = threading.Event()
        self._released = threading.Event()   # set while the camera is handed over
        # An enrolment tap. While set, every frame's raw landmarks go here
        # instead of into the detectors, so recording a pinch does not also
        # perform one.
        self._capture_sink: Callable[[list, list[str], float], None] | None = None
        # A viewer that wants the picture itself (the hub's CAMERA view),
        # fed at most `frame_fps` times a second. Landmarks are drawn on it
        # so what the viewer sees is what the engine sees.
        self._frame_sink: Callable[[object, list], None] | None = None
        self._frame_fps = 8.0
        self._frame_last = 0.0
        self._hands: dict[int, _Hand] = {}
        self._clap_hist: list[tuple[float, float, bool]] = []
        self._last_fire: dict[str, float] = {}
        self._last_any_fire = 0.0
        self.running = False
        self.enabled = bool(cfg.get("gestures_enabled", True))
        self.last_error: str | None = None
        self.hands_seen = 0          # cosmetic: what the overlay reads out

        # ── the learned layers, each independently switchable ─────────────
        self._use_canned = _POSE_LAYER and bool(cfg.get("gesture_canned_prior", True))
        self._use_face_guard = bool(cfg.get("gesture_face_guard", False))
        self._pose_min_conf = float(cfg.get("gesture_pose_confidence", POSE_MIN_CONF))
        self._pose_model = None
        if _POSE_LAYER and bool(cfg.get("gesture_pose_model", True)):
            self._pose_model = PoseClassifier.load()
            if self._pose_model is not None:
                print(
                    f"[Gestures] Pose model loaded: {len(self._pose_model.labels)} "
                    f"poses, {self._pose_model.X.shape[0]} reference frames."
                )
            else:
                global _WARNED_NO_MODEL
                if not _WARNED_NO_MODEL:
                    _WARNED_NO_MODEL = True
                    print(
                        "[Gestures] No pose reference set yet -- running on "
                        "geometry alone. Record one with: "
                        "python tools/gesture_trainer.py capture"
                    )
        self._face_boxes: list[tuple[float, float, float, float]] = []
        self._face_detector = None
        self._face_tick = 0
        # Diagnostics for the overlay / live tooling: one row per tracked hand.
        self.last_poses: list[tuple[str, float, bool, str]] = []
        self.reading = None
        try:
            from core.my_gestures import Watcher
            self.mine = Watcher(run=lambda g: self._call(self._on_mine, g), front=front,
                                follow=lambda g, what, at: self._call(self._on_follow, g, what, at))
        except Exception as exc:
            print(f"[Gestures] your own gestures are off: {exc}")

    # ------------------------------------------------------------------ API

    def start(self) -> bool:
        """Start the tracking thread. Returns False if unavailable."""
        if not self.enabled:
            print("[Gestures] Disabled (gestures_enabled=false in config).")
            return False
        if self._thread is not None:
            return self.running
        try:
            # Only looked for here: loading them takes about a second, and this
            # is the window's own thread. The worker does it.
            from importlib.util import find_spec
            for name in ("cv2", "mediapipe"):
                if name not in sys.modules and find_spec(name) is None:
                    raise ImportError(f"no module named {name}")
        except ImportError as exc:
            self.last_error = f"missing dependency: {exc}"
            print(
                f"[Gestures] Unavailable ({exc}). "
                "Install with: pip install 'mediapipe<1.0' opencv-python"
            )
            return False

        self._stop.clear()
        self._thread = threading.Thread(
            target=self._run, name="markii-gestures", daemon=True
        )
        self._thread.start()
        return True

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=3)
            self._thread = None
        self.running = False

    def pause(self, timeout: float = 2.0) -> None:
        """Release the camera so another feature can open it.

        Blocks until the worker has actually let go, so the caller does not
        race the capture handle.
        """
        if not self.running:
            return
        self._released.clear()
        self._paused.set()
        self._released.wait(timeout)

    def resume(self) -> None:
        self._paused.clear()

    @property
    def paused(self) -> bool:
        return self._paused.is_set()

    def arm_capture(self, sink: Callable[[list, list[str], float], None]) -> None:
        """Route raw frames to `sink(landmarks, handedness, aspect)`.

        For enrolment: the camera stays with the engine, the worker keeps
        running, and gesture detection is suspended until `disarm_capture`
        so nothing recorded is also acted on. The sink runs on the worker
        thread and must be quick.
        """
        self._capture_sink = sink
        self._hands.clear()

    def disarm_capture(self) -> None:
        self._capture_sink = None

    def set_stage_sink(self, sink: Callable | None, picture: bool = False) -> None:
        """For the Gestures panel: `sink(landmarks, reading, picture or None, stats)` for every
        picture read, off the GUI thread. `reading` is None while something is being recorded."""
        self._stage_picture = picture
        self._stage_sink = sink

    def set_frame_sink(self, sink: Callable[[object, list], None] | None, fps: float = 8.0) -> None:
        """`sink(frame_bgr, landmarks)` off the GUI thread; None stops it."""
        self._frame_fps = max(1.0, float(fps))
        self._frame_sink = sink
        self._hands.clear()

    @property
    def capturing(self) -> bool:
        return self._capture_sink is not None

    def reload_model(self) -> bool:
        """Pick up a freshly trained reference set without a restart."""
        if not _POSE_LAYER:
            return False
        model = PoseClassifier.load()
        self._pose_model = model            # one attribute write; atomic enough
        self._hands.clear()                 # voters were built for the old one
        if model is not None:
            print(f"[Gestures] Pose model reloaded: {len(model.labels)} poses, "
                  f"{model.X.shape[0]} reference frames.")
        return model is not None

    # --------------------------------------------------------------- worker

    def _run(self) -> None:
        try:
            import cv2
            import mediapipe as mp
            from mediapipe.tasks import python as mp_python
            from mediapipe.tasks.python import vision
        except Exception as exc:
            self.last_error = f"hand tracking would not load: {exc}"
            print(f"[Gestures] {self.last_error}")
            return

        try:
            model_path = ensure_model()
        except Exception as exc:
            self.last_error = f"model download failed: {exc}"
            print(f"[Gestures] {self.last_error}")
            return

        # CPU delegate throughout: the Metal path in mediapipe aborts the
        # whole process on macOS ("graph_service.h: Service is unavailable"),
        # and hand tracking at 20fps is cheap enough on CPU.
        common = dict(
            running_mode=vision.RunningMode.VIDEO,
            num_hands=2,
            min_hand_detection_confidence=0.5,
            min_tracking_confidence=0.5,
        )

        options = make = detect = None
        canned_path = ensure_canned_model() if self._use_canned else None
        if canned_path is not None:
            # The recogniser is a superset: same landmarks, plus a label. It
            # builds a slightly heavier graph, so failing to create it falls
            # back to the plain landmarker rather than taking the engine down
            # -- the prior is worth having, not worth losing gestures over.
            try:
                options = vision.GestureRecognizerOptions(
                    base_options=mp_python.BaseOptions(
                        model_asset_path=str(canned_path),
                        delegate=mp_python.BaseOptions.Delegate.CPU,
                    ),
                    **common,
                )
                vision.GestureRecognizer.create_from_options(options).close()
                make = vision.GestureRecognizer.create_from_options
                detect = "recognize_for_video"
            except Exception as exc:
                print(f"[Gestures] Canned prior would not start ({exc}); "
                      "falling back to the plain landmarker.")
                options = make = detect = None

        if make is None:
            self._use_canned = False
            options = vision.HandLandmarkerOptions(
                base_options=mp_python.BaseOptions(
                    model_asset_path=str(model_path),
                    delegate=mp_python.BaseOptions.Delegate.CPU,
                ),
                **common,
            )
            make = vision.HandLandmarker.create_from_options
            detect = "detect_for_video"

        frame_budget = 1.0 / max(self._target_fps, 1)
        last_seq = 0
        cap = None
        opened = time.monotonic()
        if sys.platform == "win32":
            cv2.setNumThreads(2)           # mirroring one picture on 20 cores costs more in waking them than it saves
        print(
            f"[Gestures] Armed (camera {self._camera_index}, {self._target_fps} fps). "
            "Clap = wake/hub, palm swipe right = open panel then agents, "
            "palm swipe left = fold back then hide hub, pinch tap = wake, "
            "palm thrust = halt, pinch-drag = move the orb, "
            "two fingers + thumb out turned like a knob = volume, "
            "two fingers + thumb tucked slid up/down = brightness."
        )
        self.running = True

        graph_fail = 0
        try:
          while not self._stop.is_set():
            # The graph can die under us (MediaPipe's "Packet isn't the sole
            # owner", seen once during gesture enrolment). Rebuilding it is
            # cheap; losing every gesture until the next restart was not.
            if graph_fail:
                print(f"[Gestures] rebuilding the hand tracker (attempt {graph_fail})")
                time.sleep(min(2.0, 0.5 * graph_fail))
                last_seq = 0
            with make(options) as landmarker:
                while not self._stop.is_set():
                    started = time.monotonic()

                    if self._paused.is_set():
                        if cap is not None:
                            self._stop_grabber()
                            cap.release()
                            cap = None
                            last_seq = 0
                            self._hands.clear()
                            self.hands_seen = 0
                            self._let_go()
                        self._released.set()
                        time.sleep(0.2)
                        continue

                    if cap is None:
                        cap = self._open_camera(cv2)
                        if cap is None:
                            time.sleep(2.0)
                            continue
                        self._start_grabber(cap)
                        last_seq = 0
                        opened = time.monotonic()

                    frame, last_seq = self._next_frame(last_seq)
                    if frame is None:
                        continue

                    frame = cv2.flip(frame, 1)  # mirror: hands move as you see them
                    h, w = frame.shape[:2]
                    aspect = h / w if w else 1.0
                    # Rescale y into barehands' 16:9 signature space. Exactly
                    # 1.0 when the camera honoured CAPTURE_SIZE.
                    y_scale = aspect / _BH_FRAME_ASPECT
                    rgb = cv2.cvtColor(for_tracker(frame), cv2.COLOR_BGR2RGB)
                    image = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb)

                    try:
                        result = getattr(landmarker, detect)(
                            image, int(started * 1000)
                        )
                    except Exception as exc:  # a bad frame must not kill the loop
                        msg = str(exc)
                        if "Graph has errors" in msg or "CalculatorGraph" in msg:
                            graph_fail += 1
                            print(f"[Gestures] hand tracker failed: {msg[:120]}")
                            if graph_fail > 20:
                                raise
                            break                    # rebuild it
                        if "after shutdown" in msg:
                            # The interpreter is exiting under us; stop quietly
                            # instead of logging this every frame until it dies.
                            self._stop.set()
                            break
                        print(f"[Gestures] detect failed: {exc}")
                        result = None
                    else:
                        graph_fail = 0

                    self._refresh_faces(frame)

                    now = time.monotonic() * 1000.0
                    landmarks = list(getattr(result, "hand_landmarks", None) or [])
                    self.hands_seen = len(landmarks)
                    fsink = self._frame_sink
                    if fsink is not None and (time.monotonic() - self._frame_last) >= 1.0 / self._frame_fps:
                        self._frame_last = time.monotonic()
                        try:
                            # Plain floats only: the result's landmark
                            # objects belong to the graph, and a reference
                            # kept on another thread makes the next frame
                            # fail with "Packet isn't the sole owner".
                            plain = [[(lm.x, lm.y, lm.z) for lm in hand] for hand in landmarks]
                            fsink(frame, plain)
                        except Exception as exc:
                            print(f"[Gestures] frame sink failed: {exc}")
                            self._frame_sink = None
                    sink = self._capture_sink
                    reading = None
                    if sink is not None:
                        self._let_go()
                        try:
                            sink(landmarks, _handedness(result), aspect)
                        except Exception as exc:
                            print(f"[Gestures] capture sink failed: {exc}")
                            self._capture_sink = None
                    else:
                        self._process(
                            now, landmarks, aspect, y_scale,
                            handed=_handedness(result), canned=_canned(result),
                        )
                        reading = self.reading
                    self._show_stage(cv2, frame, landmarks, reading, started)

                    # _next_frame() blocks until the camera has something
                    # new, so with a hand in view the camera paces the loop
                    # exactly and no sleep is wanted -- it would re-add the
                    # latency the grabber removes. With no hand in view the
                    # loop idles down instead.
                    if self.hands_seen:
                        self._last_hand_at = time.monotonic()
                    hot = (time.monotonic() - self._last_hand_at) < HOT_AFTER_S
                    self._grab_all = hot
                    rest = (time.monotonic() - max(self._last_hand_at, opened)) > REST_AFTER_S
                    budget = frame_budget if hot else max(frame_budget, 1.0 / (REST_FPS if rest else IDLE_FPS))
                    if budget > _CAMERA_PERIOD:
                        elapsed = time.monotonic() - started
                        if elapsed < budget:
                            time.sleep(budget - elapsed)
        except Exception as exc:
            self.last_error = str(exc)
            print(f"[Gestures] Loop stopped: {exc}")
        finally:
            self._let_go()
            self._stop_grabber()
            if cap is not None:
                cap.release()
            self._released.set()
            self.running = False

    # ------------------------------------------------------------- capture

    def _start_grabber(self, cap) -> None:
        """Read the camera on its own thread, keeping only the newest frame.

        Measured: cap.read() blocks 16-33 ms waiting for the next exposure,
        and detection is 10 ms. Run in sequence that is 43 ms of latency per
        gesture and a 23 fps ceiling; overlapped, the detector picks up a
        frame that is already in hand and the wait costs nothing.
        """
        self._grab_stop = threading.Event()
        self._grab_frame = None
        self._grab_seq = 0
        self._grab_new = threading.Condition()
        self._grab_all = True
        self._grab_want = threading.Event()

        def _run():
            while not self._grab_stop.is_set():
                # Keep the camera's queue empty, but copy a picture out only
                # when it will be looked at: with no hand in view most are not.
                began = time.monotonic()
                if not cap.grab():
                    time.sleep(0.05)
                    continue
                if not self._grab_all and not self._grab_want.is_set():
                    # Some cameras (DirectShow) wait in retrieve(), not here,
                    # and going straight round again would take a whole core.
                    if time.monotonic() - began < _CAMERA_PERIOD / 2:
                        self._grab_want.wait(_CAMERA_PERIOD)
                    continue
                self._grab_want.clear()
                ok, frame = cap.retrieve()
                if not ok:
                    time.sleep(0.05)
                    continue
                with self._grab_new:
                    self._grab_frame = frame
                    self._grab_seq += 1
                    self._grab_new.notify_all()

        self._grab_thread = threading.Thread(target=_run, daemon=True, name="gesture-grab")
        self._grab_thread.start()

    def _stop_grabber(self) -> None:
        ev = getattr(self, "_grab_stop", None)
        if ev is not None:
            ev.set()
        th = getattr(self, "_grab_thread", None)
        if th is not None:
            th.join(timeout=1.0)
        self._grab_thread = None
        self._grab_frame = None

    def _next_frame(self, last_seq: int, timeout: float = 1.0):
        """The newest frame, waiting only if it is one we have already seen."""
        with self._grab_new:
            if not self._grab_all:
                last_seq = self._grab_seq             # the one lying there is old by now: ask for a fresh one
                self._grab_want.set()
            if self._grab_seq == last_seq:
                self._grab_new.wait(timeout)
            return self._grab_frame, self._grab_seq

    def _open_camera(self, cv2):
        from core.camera import open_camera, permission_hint
        # Ask for 30 explicitly. The Mac's camera delivers 30 fps at 720p but
        # reports 15 until asked, and a request for 60 drops it back to 15.
        cap = open_camera(self._camera_index, size=CAPTURE_SIZE, fps=CAPTURE_FPS)
        if cap is None:
            self.last_error = f"camera {self._camera_index} unavailable"
            print(
                f"[Gestures] Camera {self._camera_index} could not be opened. "
                + permission_hint()
            )
            return None
        self.last_error = None
        return cap

    # ------------------------------------------------------------ detection

    def _process(
        self, now: float, landmarks: list, aspect: float, y_scale: float,
        handed: list[str] | None = None,
        canned: list[tuple[str, float]] | None = None,
    ) -> None:
        seen: set[int] = set()
        handed = handed or []
        canned = canned or []
        self.last_poses = []

        for idx, lms in enumerate(landmarks[:2]):
            seen.add(idx)
            if idx not in self._hands:
                self._hands[idx] = _Hand()
                # A fast palm drops out of the tracker for a picture or two.
                # The sweep goes on where it left off, if it is the only hand.
                if len(landmarks) == 1 and now - self._lost_sweep[0] < SWIPE_GAP_MS:
                    self._hands[idx].open_hist = self._lost_sweep[1]
            hand = self._hands[idx]
            self._read_hand(hand, [_P(lm, y_scale) for lm in lms], now, aspect, y_scale)

            # Geometry has had its say; now the learned layers get theirs.
            # Everything between here and the detectors can only *withdraw* a
            # reading, so a machine with nothing trained behaves as before.
            self._classify(
                hand, lms, handed[idx] if idx < len(handed) else "Right",
                canned[idx] if idx < len(canned) else ("", 0.0), aspect,
            )
            self._gate(hand, now, aspect)
            self._track_history(hand, now)

        self.steering = self._steer(now)
        for idx in sorted(seen):
            hand = self._hands[idx]
            if idx == self.steering:
                # This hand is the mouse. It still turns the volume, mutes,
                # claps and stops Jarvis; pinching and sliding are the mouse's.
                self._detect_dial(hand, now, only="" if self.mouse.busy else "volume")
                hand.pinch_t, hand.dragging = 0, False
                hand.resized = hand.pinched and (hand.resized or self._both_pinched())
                self._detect_thrust(hand, now)
                continue
            if self.mine is not None and self.mine.holding(idx):
                continue                         # it is carrying something of the user's own
            if self.steering is not None and self.mouse.busy:
                hand.pinch_t, hand.dragging = 0, False
                continue                         # it is helping the hand that is the mouse
            # The dial runs first: an armed dial suppresses the drag and the
            # tap for that hand, so turning the volume can never also move the
            # orb or wake the assistant.
            self._detect_dial(hand, now)
            self._detect_drag(hand, now)
            self._detect_tap(hand, now)
            self._detect_swipe(hand, now)
            self._detect_thrust(hand, now)

        gone = [self._hands.pop(idx) for idx in list(self._hands) if idx not in seen]
        if gone and not self._hands:             # a fast hand is sometimes seen twice just before: the longer path is it
            path = max((h.open_hist for h in gone), key=len)
            if path:
                self._lost_sweep = (now, path)

        self._detect_clap(now)
        self._detect_resize()
        self._read_mine(now, landmarks, aspect, handed)
        self._detect_fist()
        self._emit_grips()
        self._emit_hand(aspect)
        self._emit_presence()

    def _steer(self, now: float) -> int | None:
        """Let the hand mouse have its hand, when it is on."""
        m = self.mouse
        if m is None or not m.on:
            return None
        from core.hand_mouse import View
        views = {}
        for i, h in self._hands.items():
            two = h.ext == DIAL_FINGERS and not h.pinched and h.pinch_ratio >= DIAL_MIN_GAP
            views[i] = View(h.knuckles[0], h.knuckles[1], h.near, h.arch, pinched=h.pinched and not h.ghost,
                            usable=not h.suppressed, raised=h.hand_up > .35, fist=h.fist,
                            scroll=two and not h.thumb_out and not h.dial_armed, dial=h.dial_armed == "volume",
                            both=self._both_pinched() and m.busy is False)
        try:
            return m.update(now, views)
        except Exception as exc:
            # Windows refused, or a window went away under it: let go, and carry on with the next picture.
            print(f"[Gestures] hand mouse: {type(exc).__name__}: {exc}")
            m.drop()
            return None

    _NOW = {"volume": "Volume", "brightness": "Brightness"}

    def _read_mine(self, now: float, landmarks: list, aspect: float, handed: list[str]) -> None:
        """What is left once the built-in gestures have had their say goes to the user's own."""
        if self.mine is None or any(len(lms) != 21 for lms in landmarks[:2]):
            return
        hands = []
        for i, lms in enumerate(landmarks[:2]):
            h = self._hands[i]
            points = hand_shapes.points(lms, aspect)
            if h.fist and hand_shapes.read(points)[0] in ("thumbs_up", "thumbs_down", "call"):
                h.fist = False               # turned a little, a thumb can look folded in: this hand is not a fist
            two = h.resized and self._resize_frames >= RESIZE_ARM_FRAMES
            steering = i == self.steering
            busy = (self._mouse_word() if steering and self.mouse.busy else "Two pinches" if two else "Pinch and drag" if h.dragging else "Pinch" if h.pinched and not h.ghost
                    else self._NOW.get(h.dial_armed or "", "") or ("Fist" if h.fist else ""))
            hands.append({"points": points, "side": handed[i] if i < len(handed) else "", "busy": busy,
                          "ignore": h.reason.startswith("idle:"), "steering": steering, "at": h.knuckles})
        try:
            r = self.reading = self.mine.update(now, hands)
        except Exception as exc:             # never at the cost of the built-in ones
            print(f"[Gestures] your own gestures stopped: {exc}")
            self.mine = self.reading = None
            return
        # Said again only when there is something new to say: most pictures of a still hand change nothing.
        key = (r.hands, r.label, round(r.sure * 20), round(r.held * 12), r.moving)
        if key != self._read_key:
            self._read_key = key
            self._call(self._on_reading, r)

    def _mouse_word(self) -> str:
        return {"click": "Click", "right": "Right click", "window": "Holding a window", "middle": "Middle click",
                "scroll": "Scrolling"}.get(self.mouse.state.what, "Hand mouse")

    def _show_stage(self, cv2, frame, landmarks, reading, started: float) -> None:
        done = time.monotonic()
        self._took = [t for t in self._took if done - t < 1.0] + [done]
        self.stats = {"fps": float(len(self._took)), "ms": self.stats["ms"] * .9 + (done - started) * 100}
        sink = self._stage_sink
        if sink is None:
            return
        try:
            plain = [[(lm.x, lm.y, lm.z) for lm in hand] for hand in landmarks]        # floats, for the reason above
            picture = cv2.resize(frame, (640, round(640 * frame.shape[0] / frame.shape[1]))) if self._stage_picture else None
            sink(plain, reading, picture, dict(self.stats), frame.shape[0] / frame.shape[1])
        except Exception as exc:
            print(f"[Gestures] the panel's view failed: {exc}")
            self._stage_sink = None

    def _call(self, fn, *args) -> None:
        if fn is None:
            return
        try:
            fn(*args)
        except Exception as exc:
            print(f"[Gestures] handler failed: {exc}")

    def _emit_grips(self) -> None:
        """Say when a hand takes hold of the orb and when it lets go.

        A grip must be gone for GRIP_OFF_FRAMES before it counts as released:
        the tracker loses a pinch for a frame now and then, and mid-drag that
        would throw the orb out of the hand.
        """
        two = self._resize_frames >= RESIZE_ARM_FRAMES
        now = {"one": any(h.dragging for h in self._hands.values()), "two": two}
        for kind, on in now.items():
            if on:
                self._grip_miss[kind] = 0
                if not self._grips[kind]:
                    self._grips[kind] = True
                    self._call(self._on_grip, kind, True)
            elif self._grips[kind]:
                self._grip_miss[kind] += 1
                if self._grip_miss[kind] >= GRIP_OFF_FRAMES:
                    self._grips[kind] = False
                    self._call(self._on_grip, kind, False)

    def _emit_hand(self, aspect: float) -> None:
        """Which way the working hand is, for the reactor to face it."""
        if self._on_hand is None:
            return
        usable = [h for h in self._hands.values() if not h.suppressed]
        hand = next((h for h in usable if h.dragging), usable[0] if usable else None)
        at = None
        if hand is not None:
            (wx, wy), (mx, my) = hand.wrist, hand.mcp
            at = (max(-1.0, min(1.0, mx * 2 - 1)),
                  max(-1.0, min(1.0, my / aspect * 2 - 1 if aspect else 0.0)),
                  math.atan2(mx - wx, wy - my))         # 0 upright, clockwise positive
        was = self._hand_at
        if at is None and was is None:
            return
        if at is not None and was is not None and max(abs(a - b) for a, b in zip(at, was)) < HAND_STEP:
            return
        self._hand_at = at
        self._call(self._on_hand, at)

    def _let_go(self) -> None:
        """The camera has been taken away: nothing may stay held."""
        if self.mouse is not None:
            self.mouse.drop()
        if self.mine is not None:
            self.mine.let_go()
        for kind, on in self._grips.items():
            if on:
                self._grips[kind] = False
                self._call(self._on_grip, kind, False)
        if self._hand_at is not None:
            self._hand_at = None
            self._call(self._on_hand, None)
        self._resize_frames, self._resize_span, self._twist_angle = 0, 0.0, None

    def _emit_presence(self) -> None:
        """Report *whether* a hand is being tracked, and what it is doing.

        Deliberately not *where* on the screen. Nothing tells us where the camera sits
        relative to the screen, how wide its lens is, or how far away the hand
        is, so any frame-to-screen mapping is a guess that will be wrong by
        some centimetres -- and every gesture here is relative anyway, so a
        position would be decoration, not information. What is worth showing
        is that the hand is seen and which pose it is holding.

        Emitted only when the state changes, so a still hand costs nothing.
        """
        if self._on_presence is None:
            return

        pose = ""
        for hand in self._hands.values():
            # Most specific pose wins: a pose that is actively driving
            # something outranks one that is merely recognisable.
            if hand.pinched and not hand.ghost:
                pose = "pinch"
                break
            if hand.fist and not hand.ghost:
                pose = "fist"
            if hand.dial_armed:
                pose = hand.dial_armed
                break
            if hand.palm_open:
                pose = "palm"

        state = (len(self._hands), pose)
        if state == self._presence:
            return
        self._presence = state
        try:
            self._on_presence(state[0], state[1])
        except Exception as exc:
            print(f"[Gestures] presence handler failed: {exc}")

    # ----------------------------------------------------------- the layers

    def _classify(self, cur: _Hand, raw_lms, hand_name: str,
                  canned: tuple[str, float], aspect: float) -> None:
        """Ask the reference set, and the canned prior, what this hand is.

        Records verdicts only. Nothing is acted on here -- `_gate` decides
        what the verdicts are worth, which keeps "what the model saw" and
        "what we did about it" separable when a misfire needs explaining.
        """
        cur.canned, cur.canned_conf = canned

        if self._pose_model is None:
            cur.pose_label, cur.pose_conf, cur.pose_raw = None, 0.0, ""
            return

        if cur.voter is None:
            cur.voter = PoseVoter(
                window=POSE_WINDOW, need=POSE_NEED,
                min_confidence=self._pose_min_conf,
            )
        try:
            read = self._pose_model.classify(raw_lms, hand_name, aspect)
        except Exception as exc:
            print(f"[Gestures] pose model failed: {exc}")
            self._pose_model = None       # one failure is enough; stop asking
            return

        cur.pose_label = cur.voter.push(read)
        cur.pose_conf = read.confidence
        cur.pose_dist = read.distance
        cur.pose_raw = read.raw_label if read.known else "unknown"

    def _gate(self, cur: _Hand, now: float, aspect: float) -> None:
        """Decide whether this hand is allowed to drive anything, and fix up
        the readings it is allowed to keep.

        Order matters. The cheap physical checks come first, then the canned
        prior (which corrects individual readings rather than vetoing the
        hand), then your own reference set (which can veto outright), then the
        face zone, which defers to a confident pose model because a command
        deliberately made in front of your face is still a command.
        """
        cur.suppressed = False
        cur.reason = ""

        # 1. Too small to read. The pinch signature is a ratio between
        #    landmarks a few pixels apart at this size; the noise floor is
        #    larger than the gesture.
        if cur.span < MIN_HAND_SPAN:
            self._silence(cur, "too far")
            self._note(cur)
            return

        # 2. The canned prior. It never silences a hand -- Victory is our own
        #    dial pose, Pointing_Up is a perfectly ordinary thing to do -- it
        #    only overrules readings it directly contradicts. This is the one
        #    that fixes a fist read side-on as a pinch, with no data from you.
        if cur.canned and cur.canned_conf >= CANNED_MIN_CONF:
            if cur.canned in CANNED_NOT_PINCH and cur.pinched:
                self._drop_pinch(cur)
                cur.reason = f"canned:{cur.canned}"
            if cur.canned == CANNED_FIST:
                cur.fist = True
            elif cur.canned in (CANNED_OPEN, "Victory", "Pointing_Up"):
                cur.fist = False

        # 3. Your reference set. An idle pose, or one it has never seen, takes
        #    the hand out of play entirely -- that is the whole point of
        #    having recorded chins, mugs and keyboards.
        if self._pose_model is not None and cur.voter is not None:
            label = cur.pose_label
            if label is None:
                self._silence(cur, f"unrecognised ({cur.pose_raw or 'settling'})")
                self._note(cur)
                return
            blocks = gesture_poses.BLOCKS.get(label)
            if blocks:
                # A distractor recorded against one command. It withdraws
                # that command -- a chin-rest is not a pinch -- and leaves
                # the others to the geometry, which is what "not universal"
                # means: the hand is still in play, just not for that.
                self._silence_gestures(cur, blocks, f"not:{label}")
            elif label in gesture_poses.NEGATIVE_LABELS:
                self._silence(cur, f"idle:{label}")
                self._note(cur)
                return
            else:
                self._apply_pose(cur, label)

        # 4. The face zone, off by default (see the module docstring). The
        #    pose model already tells a chin-rest from a command, and this
        #    refused commands made in front of the face.
        if self._use_face_guard and self._blocked_by_face(cur, aspect):
            confident_command = (
                self._pose_model is not None
                and cur.pose_label is not None
                and cur.pose_conf >= max(self._pose_min_conf, 0.75)
            )
            if not confident_command:
                self._silence(cur, "at face")

        self._note(cur)

    def _note(self, cur: _Hand) -> None:
        self.last_poses.append(
            (cur.pose_label or cur.canned or "", round(cur.pose_conf, 2),
             cur.suppressed, cur.reason)
        )

    @staticmethod
    def _drop_pinch(cur: _Hand) -> None:
        """Withdraw a pinch without letting the withdrawal look like a release.

        `_detect_tap` fires on the frame a pinch ends, so simply clearing the
        flag would turn every correction into a phantom tap. Clearing the
        start time is what marks the pinch as never having counted.
        """
        cur.pinched = False
        cur.dragging = False
        cur.pinch_t = 0.0
        cur.last_pinch_t = -1e9

    @classmethod
    def _silence(cls, cur: _Hand, reason: str) -> None:
        """Take a hand out of play for this frame.

        Implemented by clearing the readings rather than by a flag every
        detector has to remember to check: a hand with no pinch, no fist, no
        extended fingers and no open palm cannot drive anything, and the one
        place that could still leak -- the tap, which fires on release -- is
        closed by `_drop_pinch`.
        """
        cls._drop_pinch(cur)
        cur.fist = False
        cur.palm_open = False
        cur.soft_open = False
        cur.last_soft_t = -1e9
        cur.ext = (False, False, False, False)
        cur.dial_pose = None
        cur.dial_frames = 0
        cur.dial_armed = None
        cur.suppressed = True
        cur.reason = reason

    @classmethod
    def _silence_gestures(cls, cur: _Hand, gestures, reason: str) -> None:
        """Withdraw only the named gestures from this hand for the frame."""
        if gestures & {"pinch", "tap", "drag", "resize"}:
            cls._drop_pinch(cur)
        if "fist" in gestures:
            cur.fist = False
        if gestures & {"palm", "swipe", "thrust", "clap"}:
            cur.palm_open = False
            cur.soft_open = False
            cur.last_soft_t = -1e9
        # The dial detector reads `ext` later in the frame and picks volume
        # or brightness from the thumb, so blocking one dial means clearing
        # the extension reading only when the thumb says it would be that one.
        would_be = "volume" if cur.thumb_out else "brightness"
        if f"dial_{would_be}" in gestures:
            cur.ext = (False, False, False, False)
            cur.dial_pose = None
            cur.dial_frames = 0
            cur.dial_armed = None
        cur.reason = reason

    @staticmethod
    def _apply_pose(cur: _Hand, label: str) -> None:
        """Make the geometric readings agree with the pose the model named.

        The model saw the whole hand; the thresholds saw four ratios. Where
        they disagree about which command this is, the model wins -- but it
        only ever moves the hand between commands it was trained on, never
        invents a reading the geometry did not support.
        """
        if label == "pinch":
            cur.fist = False
        elif label == "fist":
            GestureEngine._drop_pinch(cur)
            cur.fist = True
            cur.palm_open = False
            cur.soft_open = False
        elif label == "open_palm":
            GestureEngine._drop_pinch(cur)
            cur.fist = False
        elif label in ("dial_volume", "dial_brightness"):
            GestureEngine._drop_pinch(cur)
            cur.fist = False
            cur.palm_open = False
            # The dial the model named settles the thumb question the
            # geometry can get wrong at an angle.
            cur.thumb_out = label == "dial_volume"

    # ------------------------------------------------------------ face zone

    def _refresh_faces(self, frame) -> None:
        """Keep a current face box, cheaply.

        YuNet is a few milliseconds on a downscaled frame, but every
        millisecond here is one the tracker does not get, so it runs on one
        frame in FACE_CHECK_EVERY and the box is held between runs. A head
        does not move far in a third of a second.
        """
        if not self._use_face_guard:
            return
        self._face_tick += 1
        if self._face_tick % FACE_CHECK_EVERY:
            return

        try:
            import cv2
        except Exception:
            self._use_face_guard = False
            return

        if self._face_detector is None:
            if not FACE_MODEL.exists():
                # Shipped with the face-recognition feature; if that has never
                # been set up there is no detector to borrow, so drop the
                # guard rather than nagging every frame.
                print(
                    "[Gestures] Face guard off: no yunet.onnx. Run a face scan "
                    "once to fetch it, or set gesture_face_guard=false."
                )
                self._use_face_guard = False
                return
            try:
                self._face_detector = cv2.FaceDetectorYN.create(
                    str(FACE_MODEL), "", (320, 320), 0.8, 0.3, 5000
                )
            except Exception as exc:
                print(f"[Gestures] Face guard unavailable: {exc}")
                self._use_face_guard = False
                return

        try:
            h, w = frame.shape[:2]
            scale = 320.0 / max(w, 1)
            small = cv2.resize(frame, (320, max(int(h * scale), 1)))
            sh, sw = small.shape[:2]
            self._face_detector.setInputSize((sw, sh))
            _count, faces = self._face_detector.detect(small)
            self._face_boxes = [
                (float(f[0]) / sw, float(f[1]) / sh,
                 float(f[2]) / sw, float(f[3]) / sh)
                for f in (faces if faces is not None else [])
            ]
        except Exception as exc:
            print(f"[Gestures] Face detect failed: {exc}")
            self._face_boxes = []

    def _blocked_by_face(self, cur: _Hand, aspect: float) -> bool:
        """Is the hand sitting on a face?

        Both the grip point and the wrist are tested: a hand cupping a chin
        often has its fingers over the jaw while the wrist hangs below, and
        either one inside the box is enough.
        """
        if not self._face_boxes:
            return False
        # Hand coordinates are isotropic width units; face boxes are fractions
        # of the frame. y has to come back out of width units to compare.
        inv = 1.0 / aspect if aspect else 1.0
        points = ((cur.x, cur.y * inv), (cur.wrist[0], cur.wrist[1] * inv))
        for bx, by, bw, bh in self._face_boxes:
            mx, my = bw * FACE_GUARD_MARGIN, bh * FACE_GUARD_MARGIN
            x0, y0 = bx - mx, by - my
            x1, y1 = bx + bw + mx, by + bh + my
            if any(x0 <= px <= x1 and y0 <= py <= y1 for px, py in points):
                return True
        return False

    def _read_hand(
        self, cur: _Hand, lms, now: float, aspect: float, y_scale: float
    ) -> None:
        """Transcription of the barehands per-frame hand read.

        `lms` arrives already in signature space; positions that feed speed
        and clap distances are converted back to isotropic width units.
        """
        # y is currently stretched by y_scale; undo it, then apply the frame
        # aspect to get isotropic width units.
        to_wu = aspect / y_scale if y_scale else aspect
        wrist, mcp = lms[0], lms[9]
        span = _dist(wrist, mcp)
        # The thrust reads growth in this, and the gate reads its absolute
        # size; both want it off the hand rather than out of a local.
        cur.span = span
        cur.hand_up = (wrist.y - mcp.y) / span if span > 0 else 0.0
        cur.wrist = (wrist.x, wrist.y * to_wu)
        cur.mcp = (mcp.x, mcp.y * to_wu)

        gap = _dist(lms[4], lms[8])
        ratio = gap / span if span > 0 else 1.0

        # Cursor position: midpoint of thumb tip and index tip, smoothed 0.45.
        px = (lms[8].x + lms[4].x) / 2
        py = ((lms[8].y + lms[4].y) / 2) * to_wu
        if not cur.seeded:
            cur.x, cur.y, cur.seeded = px, py, True
        else:
            cur.x += (px - cur.x) * 0.45
            cur.y += (py - cur.y) * 0.45
        cur.history.append((cur.x, cur.y, now))
        if len(cur.history) > 10:
            cur.history.pop(0)
        if cur.fx is None:
            from core.one_euro import OneEuro, OneEuroAngle
            cur.fx, cur.fy, cur.fknob = OneEuro(1.2, 8.0), OneEuro(1.2, 8.0), OneEuroAngle(1.0, 0.3)
        t_s = now / 1000.0
        cur.sx, cur.sy = cur.fx(px, t_s), cur.fy(py, t_s)

        was_pinched = cur.pinched

        # v3.6.1 -- a fist folds every finger; a real pinch leaves three out.
        ext = [
            _dist(lms[t], wrist) > 1.45 * _dist(lms[m], wrist)
            for t, m in ((8, 5), (12, 9), (16, 13), (20, 17))
        ]
        ext_fingers = sum(ext)
        cur.ext = tuple(ext)
        cur.pinch_ratio = ratio
        cur.near = (ratio, *(_dist(lms[4], lms[t]) / span if span > 0 else 1.0 for t in (12, 16, 20)))
        cur.knuckles = ((lms[5].x + lms[9].x) / 2, (lms[5].y + lms[9].y) / 2 * to_wu)

        # Thumb abducted or folded? The tip of a thumb held out to the side is
        # further from the pinky knuckle than the joint below it; a thumb
        # folded across the palm travels the other way and ends up closer.
        cur.thumb_out = _dist(lms[4], lms[17]) > 1.10 * _dist(lms[3], lms[17])

        # A closed fist: nothing extended and the thumb wrapped in rather than
        # held out. The thumb test is what keeps a "thumbs up" -- which also
        # folds all four fingers -- from muting the microphone.
        cur.fist = ext_fingers == 0 and not cur.thumb_out

        # The knob vector: thumb tip to the midpoint of the index and middle
        # tips — the line between the two halves of a pinched grip. Turning the
        # hand as if on a dial rotates it. Measured in isotropic width units,
        # because an angle taken in signature space would be sheared by the
        # per-axis normalisation and would read a pure rotation as uneven.
        tip_mx = (lms[8].x + lms[12].x) / 2
        tip_my = (lms[8].y + lms[12].y) / 2
        vx = tip_mx - lms[4].x
        vy = (tip_my - lms[4].y) * to_wu
        # Image y grows downward, so a rising atan2 is clockwise on screen.
        cur.knob_angle = math.atan2(vy, vx)
        cur.knob_arm = math.hypot(vx, vy) / span if span > 0 else 0.0
        cur.sknob = cur.fknob(cur.knob_angle, now / 1000.0)

        def arch(tip: int, knuckle: int) -> float:
            td = _dist(lms[tip], wrist)
            md = _dist(lms[knuckle], wrist)
            return td / md if md > 0 else 9.0

        # v3.8.2 THE CONTRAST LAW -- the index curls in to the thumb while
        # middle/ring/pinky stay arched out past the knuckle circle.
        f8 = arch(8, 5)
        back = (arch(12, 9), arch(16, 13), arch(20, 17))
        back_mean = sum(back) / 3
        cur.arch = (f8, *back)

        # v3.8.4 -- palm aspect picks the orientation regime; in profile the
        # thumb is the judge instead of the arch contrast.
        palm_w = _dist(lms[5], lms[17])
        palm_aspect = span / palm_w if palm_w > 0 else 9.0
        t_rel = _dist(lms[4], lms[13]) / span if span > 0 else 0.0

        # v3.8.5 -- either signature admits: contrast (frontal) OR far thumb.
        ok_back = (back_mean - f8 > 0.18 and back_mean > 1.30) or (
            palm_aspect < 2.0 and t_rel > 0.95
        )
        cur.ok_ema = 0.70 * cur.ok_ema + 0.30 * (1.0 if ok_back else 0.0)
        ok_now = ok_back and cur.ok_prev  # v3.8.6 two clean frames enter at once
        cur.ok_prev = ok_back

        # v3.9.8 / v3.9.25 -- speed-aware release; a fast hand must open wide.
        speed = self._speed(cur.history)
        rel_bar = 0.70 if speed > FAST_HAND_SPEED else 0.55
        open_read = ratio >= rel_bar
        rel_ok = (open_read and cur.open_prev) if speed > FAST_HAND_SPEED else open_read
        cur.open_prev = open_read

        # v3.9.30 THE SANITY BOUND -- no real hand exceeds palm aspect 5.5.
        hand_garbage = palm_aspect > 6
        if hand_garbage:
            cur.prob_kill = True

        if hand_garbage:
            cur.pinched = False
        elif was_pinched:
            cur.pinched = not rel_ok
        else:
            # v3.9.32 -- frontal gap ceiling 0.32, rotated palm 0.38.
            ceiling = 0.38 if palm_aspect < 2.0 else 0.32
            cur.pinched = ratio < ceiling and (ok_now or cur.ok_ema > 0.55)

        # v3.9.15 PINCH PROBATION -- a fresh pinch must keep its signature
        # through its first 400ms or it is silently dropped.
        if cur.pinched and not was_pinched:
            cur.bad_run = 0
            cur.prob_kill = False
        elif (
            cur.pinched
            and was_pinched
            and now - cur.pinch_t < 400
            and speed < PROBATION_SPEED
        ):
            cur.bad_run = 0 if ok_back else cur.bad_run + 1
            if cur.bad_run >= 4:
                cur.pinched = False
                cur.prob_kill = True
        else:
            cur.bad_run = 0

        if cur.pinched:
            cur.last_pinch_t = now

        # THE PALM ENGINE -- extension and gross travel, never stillness.
        cur.palm_open = ext_fingers >= 4 and ratio > 0.8
        cur.soft_open = ext_fingers >= 3 and ratio > 0.7
        if cur.soft_open:
            cur.last_soft_t = now

        if cur.pinched and not was_pinched:
            cur.pinch_t = now
            cur.pinch_origin = (cur.x, cur.y)
            cur.drag_last = (cur.x, cur.y)
            # v19.2 THE BIRTH-SPEED GATE -- a pinch born mid-sweep is blur.
            cur.ghost = speed > GHOST_BIRTH_SPEED
        elif cur.pinched and cur.ghost and speed < SELF_HEAL_SPEED:
            # v3.9.8 -- ghosts self-heal once the hand decelerates.
            cur.ghost = False
            cur.pinch_t = now
            cur.pinch_origin = (cur.x, cur.y)
            cur.drag_last = (cur.x, cur.y)

    def _track_history(self, cur: _Hand, now: float) -> None:
        """The swipe and thrust windows, recorded after the gate has run.

        Deliberately after: a suppressed frame must not be able to contribute
        the far end of a swipe or the near end of a thrust. Its palm reads as
        closed here because the gate cleared it, so the swipe window breaks at
        exactly the frame the hand stopped being believed.
        """
        cur.span_hist.append((now, cur.span))
        while cur.span_hist and now - cur.span_hist[0][0] > THRUST_WINDOW_MS:
            cur.span_hist.pop(0)
        # In a fast sweep the thumb is read a little close for a frame or two;
        # with all four fingers out it is still the same open palm. Without
        # this no swipe survived a camera giving 15 pictures a second, which
        # is what many give in a dim room.
        open_ = cur.palm_open or (all(cur.ext) and not cur.pinched)
        cur.open_hist.append((now, cur.x if open_ else math.nan, cur.palm_open))
        while cur.open_hist and now - cur.open_hist[0][0] > SWIPE_WINDOW_MS:
            cur.open_hist.pop(0)

    @staticmethod
    def _speed(history: list[tuple[float, float, float]]) -> float:
        if len(history) < 2:
            return 0.0
        x0, y0, t0 = history[0]
        x1, y1, t1 = history[-1]
        dt = (t1 - t0) / 1000.0
        if dt <= 0:
            return 0.0
        return math.hypot(x1 - x0, y1 - y0) / dt

    # ------------------------------------------------------------- gestures

    def _detect_drag(self, cur: _Hand, now: float) -> None:
        """A held pinch that travels moves the orb, in width units per frame.

        The drag only arms once the pinch has outlived the tap window, so a
        tap and a drag never fire from the same pinch.
        """
        if not cur.pinched or cur.ghost or cur.prob_kill or cur.dial_armed:
            cur.dragging = False
            return
        # Both hands pinched is a resize, and a hand that took part in one
        # stays out of the drag until it lets go -- otherwise the second a
        # hand is released the other would yank the orb across the screen.
        if cur.resized or self._both_pinched():
            cur.resized = cur.resized or self._both_pinched()
            cur.dragging = False
            return
        held = now - cur.pinch_t
        travel = math.hypot(cur.x - cur.pinch_origin[0], cur.y - cur.pinch_origin[1])
        if not cur.dragging:
            if held <= TAP_MAX_MS and travel < DRAG_MIN_TRAVEL:
                return
            cur.dragging = True
            cur.drag_last = (cur.sx, cur.sy)
            return
        dx, dy = cur.sx - cur.drag_last[0], cur.sy - cur.drag_last[1]
        cur.drag_last = (cur.sx, cur.sy)
        if self._on_drag is not None and (dx or dy):
            try:
                self._on_drag(dx, dy)
            except Exception as exc:
                print(f"[Gestures] drag handler failed: {exc}")

    def _detect_dial(self, cur: _Hand, now: float, only: str | None = None) -> None:
        """Index and middle out; the thumb says which dial and how it moves.

        Thumb out  -> volume, turned like a knob (clockwise raises it).
        Thumb in   -> brightness, slid up and down.

        Both demand the thumb be well clear of the index tip, which is exactly
        what a pinch is not, so the two can never be confused for each other.
        """
        pose = None
        if (
            not cur.pinched
            and cur.ext == DIAL_FINGERS
            and cur.pinch_ratio >= DIAL_MIN_GAP
        ):
            pose = "volume" if cur.thumb_out else "brightness"
            if pose == "volume" and cur.knob_arm < DIAL_MIN_ARM:
                pose = None      # too small a vector to read an angle from
        if only is not None and pose != only:
            pose = None

        if pose is None:
            cur.dial_pose = None
            cur.dial_frames = 0
            cur.dial_armed = None
            cur.knob_accum = 0.0
            return

        if pose != cur.dial_pose:
            cur.dial_pose = pose
            cur.dial_frames = 1
            cur.dial_armed = None
            cur.knob_accum = 0.0
            return

        cur.dial_frames += 1
        if cur.dial_armed is None:
            if cur.dial_frames < DIAL_ARM_FRAMES:
                return
            # Arm where the hand is now, so holding the pose costs nothing
            # until it actually moves.
            cur.dial_armed = pose
            cur.dial_anchor = cur.sy
            cur.knob_prev = cur.sknob
            cur.knob_accum = 0.0
            return

        if pose == "volume":
            self._turn_knob(cur)
        else:
            # y grows downward, so travel upward is a positive step.
            while cur.dial_anchor - cur.sy >= DIAL_STEP:
                cur.dial_anchor -= DIAL_STEP
                self._emit_dial(pose, +1)
            while cur.sy - cur.dial_anchor >= DIAL_STEP:
                cur.dial_anchor += DIAL_STEP
                self._emit_dial(pose, -1)

    def _turn_knob(self, cur: _Hand) -> None:
        """Accumulate rotation and pay it out one step at a time.

        The angle is unwrapped across the +/-pi seam: without that, a hand
        crossing straight up would register half a turn in one frame and jump
        the volume across its whole range.
        """
        delta = cur.sknob - cur.knob_prev
        while delta > math.pi:
            delta -= 2 * math.pi
        while delta < -math.pi:
            delta += 2 * math.pi
        cur.knob_prev = cur.sknob

        # A jump this large in one frame is a tracking glitch, not a wrist.
        if abs(delta) > math.pi / 2:
            return

        cur.knob_accum += delta
        while cur.knob_accum >= DIAL_ANGLE_STEP:
            cur.knob_accum -= DIAL_ANGLE_STEP
            self._emit_dial("volume", +1)      # clockwise
        while cur.knob_accum <= -DIAL_ANGLE_STEP:
            cur.knob_accum += DIAL_ANGLE_STEP
            self._emit_dial("volume", -1)      # counter-clockwise

    def _emit_dial(self, kind: str, direction: int) -> None:
        """Dials bypass _fire: they are continuous, and the cooldowns there
        exist to stop one-shot poses being counted twice."""
        if self._on_dial is None:
            return
        try:
            self._on_dial(kind, direction)
        except Exception as exc:
            print(f"[Gestures] dial handler for {kind} failed: {exc}")

    def _detect_tap(self, cur: _Hand, now: float) -> None:
        """A quick pinch released without travel = wake voice input."""
        if cur.pinched or cur.pinch_t == 0 or cur.prob_kill or cur.ghost:
            return
        if cur.dial_armed:
            cur.pinch_t = 0          # a dial is running; this is not a tap
            return
        if cur.resized:
            cur.pinch_t = 0          # this pinch was half of a resize, not a tap
            cur.resized = False
            cur.dragging = False
            return
        held = now - cur.pinch_t
        was_drag = cur.dragging
        cur.pinch_t = 0  # consume the release either way
        cur.dragging = False
        if was_drag or held > TAP_MAX_MS:
            return
        travel = math.hypot(cur.x - cur.pinch_origin[0], cur.y - cur.pinch_origin[1])
        if travel < TAP_MAX_TRAVEL:
            self._fire("wake", {"held_ms": round(held)})

    def _detect_swipe(self, cur: _Hand, now: float) -> None:
        """An open palm thrown sideways = hide the hub."""
        samples = [(t, x) for t, x, _ in cur.open_hist if not math.isnan(x)]
        if len(samples) < 4 or len(samples) != len(cur.open_hist):
            return  # the palm must stay open for the whole window
        if sum(sure for _, _, sure in cur.open_hist) * 2 < len(samples):
            return  # and plainly so for most of it
        travel = samples[-1][1] - samples[0][1]
        if abs(travel) >= SWIPE_MIN_TRAVEL:
            cur.open_hist.clear()
            self._fire("dismiss", {"direction": "right" if travel > 0 else "left"})

    def _detect_thrust(self, cur: _Hand, now: float) -> None:
        """An open palm pushed at the camera = halt."""
        if not cur.palm_open or len(cur.span_hist) < 4:
            return
        spans = [s for _, s in cur.span_hist]
        first, last = spans[0], spans[-1]
        if first > 0 and last / first >= THRUST_GROWTH:
            cur.span_hist.clear()
            self._fire("halt", {"growth": round(last / first, 2)})

    def _detect_clap(self, now: float) -> None:
        """v3.9.7 THE PRAYER LAW -- two open, vertical palms brought together."""
        ids = list(self._hands)
        if len(ids) == 2:
            a, b = self._hands[ids[0]], self._hands[ids[1]]
            # Any hand that pinched in the last 800ms is disqualified.
            recent_pinch = (
                a.pinched
                or b.pinched
                or now - max(a.last_pinch_t, b.last_pinch_t) < 800
            )
            if recent_pinch:
                self._clap_hist.clear()
                return

            wrist_d = math.hypot(a.wrist[0] - b.wrist[0], a.wrist[1] - b.wrist[1])
            mcp_d = math.hypot(a.mcp[0] - b.mcp[0], a.mcp[1] - b.mcp[1])
            both_open = (a.soft_open or now - a.last_soft_t < 250) and (
                b.soft_open or now - b.last_soft_t < 250
            )
            both_up = a.hand_up > 0.85 and b.hand_up > 0.85

            self._clap_hist.append((now, wrist_d, both_open and both_up))
            while self._clap_hist and now - self._clap_hist[0][0] > 900:
                self._clap_hist.pop(0)

            was_apart = any(now - t <= 800 and d > 0.18 for t, d, _ in self._clap_hist)
            if wrist_d < 0.11 and mcp_d < 0.09 and both_up and both_open and was_apart:
                self._clap_hist.clear()
                self._fire("summon", {})
        elif self._clap_hist:
            # Palms merged into one detection at contact: the vanish read,
            # honoured only if the last qualified pose was already closing.
            t_last, d_last, q_last = self._clap_hist[-1]
            was_apart = any(
                t_last - t <= 800 and d > 0.18 for t, d, _ in self._clap_hist
            )
            if now - t_last < 200 and q_last and d_last < 0.16 and was_apart:
                self._clap_hist.clear()
                self._fire("summon", {"via": "vanish"})
            else:
                self._clap_hist.clear()

    def _detect_fist(self) -> None:
        """A closed fist holds the microphone muted; opening it releases.

        A held state rather than a toggle, so there is no way to end up out of
        sync with it: what the camera sees is what the mic is doing. Losing
        the hand entirely counts as no fist, which is the safe direction --
        the mic comes back rather than staying dead once you walk away.
        """
        if self._on_hold is None:
            return

        showing = any(h.fist and not h.ghost for h in self._hands.values())
        if showing:
            self._fist_on += 1
            self._fist_off = 0
        else:
            self._fist_off += 1
            self._fist_on = 0

        if not self._fist_held and self._fist_on >= FIST_ON_FRAMES:
            self._fist_held = True
        elif self._fist_held and self._fist_off >= FIST_OFF_FRAMES:
            self._fist_held = False
        else:
            return

        print(f"[Gestures] fist-mute {'on' if self._fist_held else 'off'}")
        try:
            self._on_hold("mute", self._fist_held)
        except Exception as exc:
            print(f"[Gestures] hold handler failed: {exc}")

    def _both_pinched(self) -> bool:
        hands = list(self._hands.values())
        return len(hands) == 2 and all(h.pinched and not h.ghost for h in hands)

    def _detect_resize(self) -> None:
        """Both hands pinched, moving apart or together = resize the orb.

        Reported as the ratio of this frame's hand separation to the last
        one's. A ratio composes: the caller multiplies whatever size it
        currently has by it and needs no notion of where the gesture started,
        which also means letting go and grabbing again simply continues from
        the current size instead of snapping.
        """
        if self._on_resize is None:
            return

        ids = list(self._hands)
        both = [self._hands[i] for i in ids] if len(ids) == 2 else []
        pinching = self._both_pinched() and not (self.steering is not None and self.mouse.busy)
        if not pinching:
            # The tracker drops a pinch for a frame now and then; a resize
            # that has already started survives a short gap instead of
            # resetting and re-arming, which read as the orb sticking.
            self._resize_miss += 1
            if self._resize_miss > RESIZE_DROPOUT_FRAMES:
                self._resize_frames = 0
                self._resize_span = 0.0
            self._twist_angle = None
            return
        resumed = self._resize_miss > 0
        self._resize_miss = 0
        for h in both:
            h.resized = True         # this pinch is now a resize: no drag, no tap

        a, b = both
        span = math.hypot(a.x - b.x, a.y - b.y)
        if span < RESIZE_MIN_SPAN:
            return

        self._resize_frames += 1
        if self._resize_frames < RESIZE_ARM_FRAMES:
            self._resize_span = span      # settle before acting on it
            return
        self._turn_wheel(a, b)
        if self._resize_span <= 0.0 or resumed:
            # First measurement, or the pinch just came back after a dropout:
            # anchor to where the hands are now. Measuring against the span
            # from before the gap would make the orb jump.
            self._resize_span = span
            return

        ratio = span / self._resize_span
        if abs(ratio - 1.0) < RESIZE_DEADZONE:
            return
        self._resize_span = span
        try:
            self._on_resize(ratio)
        except Exception as exc:
            print(f"[Gestures] resize handler failed: {exc}")

    def _turn_wheel(self, a: _Hand, b: _Hand) -> None:
        """The line between two pinched hands, turning.

        Read as a line and not an arrow, because the tracker may swap which
        hand it calls first from one frame to the next.
        """
        angle = math.atan2(b.y - a.y, b.x - a.x)
        if self._twist_angle is None:
            self._twist_angle = angle
            return
        turn = (angle - self._twist_angle + math.pi / 2) % math.pi - math.pi / 2
        if abs(turn) < TWIST_DEADZONE:
            return
        self._twist_angle = angle
        if abs(turn) < TWIST_GLITCH:
            self._call(self._on_twist, turn)

    def _fire(self, name: str, meta: dict) -> None:
        now = time.monotonic()
        if now - self._last_any_fire < GLOBAL_LOCKOUT:
            return
        if now - self._last_fire.get(name, 0.0) < COOLDOWNS.get(name, 1.0):
            return
        self._last_fire[name] = now
        self._last_any_fire = now
        print(f"[Gestures] {name} {meta or ''}")
        try:
            self._on_gesture(name, meta)
        except Exception as exc:
            print(f"[Gestures] handler for {name} failed: {exc}")


# ---------------------------------------------------------------- singleton

_ENGINE: GestureEngine | None = None


def set_engine(engine: GestureEngine | None) -> None:
    global _ENGINE
    _ENGINE = engine


def get_engine() -> GestureEngine | None:
    return _ENGINE


@contextlib.contextmanager
def camera_lease():
    """Hand the camera to another feature for the duration of the block.

    The gesture engine holds the webcam for the life of the process so a
    gesture can summon the UI cold; anything else that wants the camera
    (vision captures, the live HUD feed) borrows it through here.
    """
    engine = _ENGINE
    borrowed = False
    try:
        if engine is not None and engine.running and not engine.paused:
            engine.pause()
            borrowed = True
        yield
    finally:
        if borrowed and engine is not None:
            engine.resume()
