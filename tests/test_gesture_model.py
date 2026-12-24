import time
"""Tests for the learned layer over the geometric gesture engine.

Two things are being checked, and they are different in kind.

The first is that the pose signature behaves: the same hand held closer, in a
different corner of the frame, or on the other arm has to land in the same
place, because that invariance is the only reason a few hundred recorded
frames can stand in for every way a pose can be made.

The second is that every path through the gate ends with the hand driving
nothing. A misfire here is not a wrong answer on a benchmark, it is the
assistant waking up because somebody rested their chin on their hand, so the
tests drive the engine directly with hand state and assert on what reached the
callbacks.
"""
import math
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.gesture_model import budget as gm_budget  # noqa: E402
from core.gesture_model import PER_LABEL_CAP as gm_PER_LABEL_CAP  # noqa: E402
from core.gesture_model import VECTOR_BUDGET as gm_VECTOR_BUDGET  # noqa: E402
from core.gesture_model import (  # noqa: E402
    PoseClassifier, PoseRead, PoseVoter, Sample, augment, canonical,
    pose_features, train,
)
from core.gesture_poses import NEGATIVE_LABELS, allows  # noqa: E402
from core.gestures import (  # noqa: E402
    CANNED_MIN_CONF, FIST_ON_FRAMES, MIN_HAND_SPAN, POSE_NEED,
    GestureEngine, _Hand,
)


# ── synthetic hands ─────────────────────────────────────────────────────────
# Not anatomy -- just four shapes far enough apart to tell whether the
# machinery keeps them apart, and close enough to be plausible landmark sets.

_MCP = {5: (-0.075, -0.17), 9: (-0.025, -0.185), 13: (0.025, -0.18),
        17: (0.070, -0.16)}
_SEG = 0.055


def synth_hand(curls=(0.0, 0.0, 0.0, 0.0), thumb="out", scale=1.0,
               at=(0.5, 0.7), noise=0.0, seed=0) -> np.ndarray:
    """A 21-landmark hand. `curls` is 0 (straight) to 1 (folded) per finger."""
    rng = np.random.default_rng(seed)
    pts = np.zeros((21, 3))
    for finger, (mcp, curl) in enumerate(zip(_MCP.items(), curls)):
        idx, (mx, my) = mcp
        pts[idx] = (mx, my, 0.0)
        for joint in range(1, 4):
            # A straight finger walks up the frame; a folded one turns over
            # and comes back down toward the palm.
            angle = math.radians(90 + curl * 150 * joint / 3.0)
            pts[idx + joint] = (
                pts[idx + joint - 1][0] + _SEG * math.cos(angle) * 0.35,
                pts[idx + joint - 1][1] - _SEG * math.sin(angle),
                pts[idx + joint - 1][2] + curl * 0.01,
            )
    out = thumb == "out"
    pts[1] = (-0.055, -0.055, 0.0)
    pts[2] = (-0.090 if out else -0.055, -0.090, 0.0)
    pts[3] = (-0.115 if out else -0.030, -0.120, 0.0)
    pts[4] = (-0.135 if out else 0.000, -0.145, 0.0)
    if thumb == "pinch":                       # thumb tip meets the index tip
        pts[4] = pts[8] + np.array([0.004, 0.004, 0.0])
        pts[3] = (pts[2] + pts[4]) / 2

    pts *= scale
    pts[:, :2] += np.array(at)
    if noise:
        pts += rng.normal(0.0, noise, pts.shape)
    return pts


def pinch_hand(**kw):
    return synth_hand(curls=(0.45, 0.05, 0.05, 0.05), thumb="pinch", **kw)


def fist_hand(**kw):
    return synth_hand(curls=(1.0, 1.0, 1.0, 1.0), thumb="in", **kw)


def palm_hand(**kw):
    return synth_hand(curls=(0.0, 0.0, 0.0, 0.0), thumb="out", **kw)


def chin_hand(**kw):
    """Loosely curled, thumb tucked -- the shape a hand makes doing nothing."""
    return synth_hand(curls=(0.7, 0.65, 0.6, 0.55), thumb="in", **kw)


# ── the pose signature ──────────────────────────────────────────────────────

def test_the_signature_ignores_distance_and_position():
    """The same pose near and far, left and right of frame, is one pose."""
    near = pose_features(pinch_hand(scale=1.0, at=(0.5, 0.5)))
    far = pose_features(pinch_hand(scale=0.45, at=(0.15, 0.85)))
    # The deliberate exception is the hand-size feature, which exists to say
    # "this hand is far away" -- so compare everything except it.
    shape_near, shape_far = near[:-3], far[:-3]
    assert np.abs(shape_near - shape_far).max() < 1e-6


def test_left_and_right_hands_land_on_the_same_pose():
    right = pinch_hand()
    left = right.copy()
    left[:, 0] = 1.0 - left[:, 0]          # mirror it across the frame
    assert np.abs(
        pose_features(right, "Right") - pose_features(left, "Left")
    ).max() < 1e-9


def test_rotation_is_removed_from_the_shape_but_kept_as_a_feature():
    aspect = 9 / 16
    upright = palm_hand()
    turned = upright.copy()
    centre = turned[0, :2].copy()
    theta = math.radians(35)
    rot = np.array([[math.cos(theta), -math.sin(theta)],
                    [math.sin(theta), math.cos(theta)]])
    # Rotate in square-pixel space: MediaPipe normalises x and y against
    # different edges, so spinning the raw coordinates would shear the hand
    # rather than turn it.
    iso = (turned[:, :2] - centre) * np.array([1.0, aspect])
    turned[:, :2] = (iso @ rot.T) / np.array([1.0, aspect]) + centre

    a, b = pose_features(upright), pose_features(turned)
    shape_dims = 40
    assert np.abs(a[:shape_dims] - b[:shape_dims]).max() < 1e-6, \
        "the shape should not care how the hand was rotated"
    assert np.abs(a[-5:-3] - b[-5:-3]).max() > 0.1, \
        "...but how it was held must survive as its own feature"


def test_the_canonical_frame_is_wrist_centred_and_palm_scaled():
    canon, span, _ = canonical(palm_hand())
    assert np.allclose(canon[0, :2], 0.0), "the wrist is the origin"
    assert abs(np.linalg.norm(canon[9, :2]) - 1.0) < 1e-9, "palm is one unit"
    assert canon[9, 1] < 0, "the middle knuckle points up (image y grows down)"
    assert 0.0 < span < 1.0


def test_augmentation_moves_a_hand_without_destroying_the_pose():
    rng = np.random.default_rng(3)
    base = pose_features(fist_hand())
    variants = [pose_features(augment(fist_hand(), rng)) for _ in range(40)]
    spread = np.array([np.abs(v - base).max() for v in variants])
    assert spread.min() > 0.0, "augmentation produced identical copies"
    # Still nearer its own pose than a different one, or it is teaching lies.
    other = pose_features(palm_hand())
    for v in variants:
        assert np.linalg.norm(v - base) < np.linalg.norm(v - other)


# ── the classifier ──────────────────────────────────────────────────────────

def _dataset() -> list[Sample]:
    rows = []
    makers = {"pinch": pinch_hand, "fist": fist_hand,
              "open_palm": palm_hand, "none_chin": chin_hand}
    for label, make in makers.items():
        for i in range(30):
            pts = make(scale=0.8 + 0.02 * (i % 10), noise=0.002, seed=i)
            rows.append(Sample(label, "Right", 9 / 16,
                               [list(p) for p in pts]))
    return rows


def _model() -> PoseClassifier:
    return train(_dataset(), k=5, augment_factor=3, seed=1)


def test_a_fist_is_not_read_as_a_pinch():
    """The misread the whole layer exists to stop."""
    model = _model()
    for seed in range(60, 70):
        read = model.classify(fist_hand(noise=0.003, seed=seed))
        assert read.label == "fist", f"read {read.label} (raw {read.raw_label})"


def test_an_idle_pose_is_recognised_as_idle_rather_than_as_a_command():
    model = _model()
    for seed in range(70, 80):
        read = model.classify(chin_hand(noise=0.003, seed=seed))
        assert read.label in NEGATIVE_LABELS or read.label is None, \
            f"a resting hand read as {read.label}"


def test_a_pose_it_was_never_shown_is_rejected_not_guessed():
    """Nearest-neighbour will always name something; the radius is what stops
    an unheard-of hand being forced into the nearest command."""
    model = _model()
    rng = np.random.default_rng(11)
    rejected = 0
    for _ in range(20):
        junk = rng.normal(0.5, 0.25, (21, 3))
        if model.classify(junk).label is None:
            rejected += 1
    assert rejected >= 18, f"only {rejected}/20 nonsense hands were rejected"


def test_the_model_survives_a_save_and_reload(tmp_path=None):
    import tempfile
    model = _model()
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "model.npz"
        model.save(path)
        again = PoseClassifier.load(path)
        assert again is not None
        hand = pinch_hand(noise=0.002, seed=99)
        assert again.classify(hand).label == model.classify(hand).label
        assert again.labels == model.labels


def test_a_model_from_an_older_feature_layout_is_refused_not_misread():
    import json
    import tempfile
    model = _model()
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "model.npz"
        model.save(path)
        blob = dict(np.load(path, allow_pickle=True))
        meta = json.loads(str(blob["meta"]))
        meta["feature_version"] = -1
        blob["meta"] = np.array(json.dumps(meta))
        np.savez_compressed(path, **blob)
        assert PoseClassifier.load(path) is None


# ── temporal voting ─────────────────────────────────────────────────────────

def _read(label, conf=0.9):
    return PoseRead(label, conf, 0.1, label or "unknown")


def test_one_stray_frame_cannot_change_the_verdict():
    voter = PoseVoter(window=5, need=POSE_NEED)
    for _ in range(POSE_NEED):
        voter.push(_read("fist"))
    assert voter.label == "fist"
    voter.push(_read("pinch"))
    assert voter.label == "fist", "a single frame flipped the pose"


def test_a_sustained_change_is_believed():
    voter = PoseVoter(window=5, need=POSE_NEED)
    for _ in range(POSE_NEED):
        voter.push(_read("fist"))
    for _ in range(POSE_NEED):
        voter.push(_read("pinch"))
    assert voter.label == "pinch"


def test_a_low_confidence_read_does_not_count_as_a_vote():
    voter = PoseVoter(window=5, need=POSE_NEED, min_confidence=0.6)
    for _ in range(5):
        voter.push(_read("pinch", conf=0.4))
    assert voter.label is None


# ── the gate, driven through the engine ─────────────────────────────────────

def _engine(**kw):
    fired, holds = [], []
    eng = GestureEngine(
        on_gesture=lambda n, m: fired.append(n),
        on_hold=lambda n, a: holds.append((n, a)),
        **kw,
    )
    eng._use_face_guard = False       # each test switches on what it needs
    eng._pose_model = None
    return eng, fired, holds


def _live_hand(**kw):
    """A hand mid-pinch, close to the camera, with nothing suppressing it."""
    hand = _Hand(span=0.15, pinched=True, pinch_t=1000.0, x=0.5, y=0.3,
                 wrist=(0.5, 0.4), last_pinch_t=1000.0,
                 ext=(True, True, True, True), palm_open=True, soft_open=True)
    for k, v in kw.items():
        setattr(hand, k, v)
    return hand


def test_with_nothing_trained_the_geometry_is_left_alone():
    """The layers are additive. A machine with no model and no prior must
    behave exactly as the engine did before they existed."""
    eng, _, _ = _engine()
    hand = _live_hand()
    eng._gate(hand, now=1200.0, aspect=0.5625)
    assert hand.pinched and not hand.suppressed
    assert hand.ext == (True, True, True, True)


def test_a_hand_too_far_away_drives_nothing():
    eng, _, _ = _engine()
    hand = _live_hand(span=MIN_HAND_SPAN * 0.8)
    eng._gate(hand, now=1200.0, aspect=0.5625)
    assert hand.suppressed and not hand.pinched
    assert hand.reason == "too far"


def test_the_canned_prior_takes_a_pinch_off_a_fist():
    eng, fired, _ = _engine()
    hand = _live_hand(canned="Closed_Fist", canned_conf=0.95)
    eng._gate(hand, now=1200.0, aspect=0.5625)
    assert not hand.pinched, "a confident fist still read as a pinch"
    assert hand.fist, "...and was not credited as a fist"
    assert not hand.suppressed, "the prior corrects a reading, it does not veto"


def test_an_unsure_canned_read_changes_nothing():
    eng, _, _ = _engine()
    hand = _live_hand(canned="Closed_Fist", canned_conf=CANNED_MIN_CONF - 0.05)
    eng._gate(hand, now=1200.0, aspect=0.5625)
    assert hand.pinched, "a low-confidence prior overruled the geometry"


def test_correcting_a_pinch_does_not_fire_a_phantom_tap():
    """The tap fires on release, so withdrawing a pinch must not look like
    one -- otherwise every correction wakes the assistant."""
    eng, fired, _ = _engine()
    hand = _live_hand(canned="Closed_Fist", canned_conf=0.95)
    eng._gate(hand, now=1200.0, aspect=0.5625)
    eng._detect_tap(hand, now=1250.0)
    assert fired == []


def test_an_idle_pose_silences_the_hand_completely():
    eng, fired, holds = _engine()
    eng._pose_model = object()                     # only its presence matters
    hand = _live_hand(pose_label="none_chin", pose_conf=0.9,
                      voter=PoseVoter(), fist=True)
    eng._gate(hand, now=1200.0, aspect=0.5625)
    assert hand.suppressed and hand.reason == "idle:none_chin"
    assert not (hand.pinched or hand.fist or hand.palm_open or hand.soft_open)
    assert hand.ext == (False, False, False, False), "a dial could still arm"

    eng._hands = {0: hand}
    for _ in range(FIST_ON_FRAMES + 2):
        eng._detect_fist()
    assert holds == [], "a hand on a chin muted the microphone"


def test_a_hand_the_model_cannot_place_is_held_back():
    eng, _, _ = _engine()
    eng._pose_model = object()
    hand = _live_hand(pose_label=None, pose_raw="unknown", voter=PoseVoter())
    eng._gate(hand, now=1200.0, aspect=0.5625)
    assert hand.suppressed and hand.reason.startswith("unrecognised")


def test_the_model_can_move_a_reading_between_commands():
    eng, _, _ = _engine()
    eng._pose_model = object()
    hand = _live_hand(pose_label="fist", pose_conf=0.9, voter=PoseVoter())
    eng._gate(hand, now=1200.0, aspect=0.5625)
    assert not hand.suppressed
    assert hand.fist and not hand.pinched


def test_a_hand_resting_on_the_face_is_blocked():
    eng, _, _ = _engine()
    eng._use_face_guard = True
    eng._face_boxes = [(0.40, 0.15, 0.22, 0.30)]    # x, y, w, h of the face
    hand = _live_hand(x=0.50, y=0.25 * 0.5625, wrist=(0.50, 0.30 * 0.5625))
    eng._gate(hand, now=1200.0, aspect=0.5625)
    assert hand.suppressed and hand.reason == "at face"


def test_a_gesture_made_away_from_the_face_is_not_blocked():
    eng, _, _ = _engine()
    eng._use_face_guard = True
    eng._face_boxes = [(0.40, 0.15, 0.22, 0.30)]
    hand = _live_hand(x=0.80, y=0.70 * 0.5625, wrist=(0.80, 0.75 * 0.5625))
    eng._gate(hand, now=1200.0, aspect=0.5625)
    assert not hand.suppressed and hand.pinched


def test_a_confident_command_outranks_the_face_zone():
    """Making a deliberate sign in front of your face is still a sign."""
    eng, _, _ = _engine()
    eng._use_face_guard = True
    eng._pose_model = object()
    eng._face_boxes = [(0.40, 0.15, 0.22, 0.30)]
    hand = _live_hand(x=0.50, y=0.25 * 0.5625, wrist=(0.50, 0.30 * 0.5625),
                      pose_label="pinch", pose_conf=0.95, voter=PoseVoter())
    eng._gate(hand, now=1200.0, aspect=0.5625)
    assert not hand.suppressed and hand.pinched


def test_a_suppressed_frame_cannot_complete_a_swipe():
    """The swipe needs an unbroken run of open-palm frames; a gated frame has
    to break the run rather than quietly contributing its position."""
    eng, fired, _ = _engine()
    for i, x in enumerate((0.10, 0.25, 0.40, 0.55, 0.70, 0.85)):
        hand = eng._hands.setdefault(0, _Hand())
        hand.x, hand.span, hand.palm_open = x, 0.15, True
        hand.pinched = False
        if i == 3:                                  # one frame goes bad
            hand.canned, hand.canned_conf = "", 0.0
            eng._silence(hand, "test")
        eng._track_history(hand, now=1000.0 + i * 60)
        eng._detect_swipe(hand, now=1000.0 + i * 60)
    assert fired == [], "a swipe completed across a suppressed frame"


# ── the label sheet ─────────────────────────────────────────────────────────

def test_every_idle_pose_is_barred_from_every_gesture():
    """Global idle poses bar everything; a distractor recorded against one
    command bars that command (and is checked on its own below)."""
    from core.gesture_poses import BLOCKS
    for label in NEGATIVE_LABELS:
        if label in BLOCKS:
            continue
        for gesture in ("pinch", "tap", "drag", "palm", "swipe", "clap",
                        "dial_volume", "fist"):
            assert not allows(label, gesture), f"{label} may drive {gesture}"


def test_an_untrained_label_is_permissive():
    """A pose sheet nobody has trained must not disable gesture control."""
    assert allows(None, "pinch")
    assert allows("something_new", "pinch")


# ── end to end ──────────────────────────────────────────────────────────────

def test_a_trained_engine_acts_on_commands_and_sits_through_idle_poses():
    """The whole path: recorded frames -> trained model -> engine decisions.

    Everything above tests one joint at a time. This is the claim the feature
    actually makes: with a reference set in place, a fist mutes, a pinch stays
    a pinch, and a hand resting under a chin does nothing at all.
    """
    import tempfile
    import types

    model = train(_dataset(), k=7, augment_factor=4, seed=2)
    fired, holds = [], []
    eng = GestureEngine(
        on_gesture=lambda n, m: fired.append(n),
        on_hold=lambda n, a: holds.append((n, a)),
    )
    eng._use_face_guard = False
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "model.npz"
        model.save(path)
        eng._pose_model = PoseClassifier.load(path)
    assert eng._pose_model is not None

    def feed(make, frames=12, seed0=500):
        eng._hands.clear()
        fired.clear()
        holds.clear()
        for i in range(frames):
            pts = make(scale=0.95, noise=0.0025, seed=seed0 + i)
            eng._process(
                1000.0 + i * 50,
                [[types.SimpleNamespace(x=float(p[0]), y=float(p[1]),
                                        z=float(p[2])) for p in pts]],
                9 / 16, 1.0, handed=["Right"], canned=[("", 0.0)],
            )
        return eng._hands[0]

    hand = feed(pinch_hand)
    assert hand.pose_label == "pinch" and hand.pinched and not hand.suppressed

    hand = feed(fist_hand)
    assert hand.pose_label == "fist" and hand.fist and not hand.pinched
    assert holds == [("mute", True)], "a held fist did not mute the microphone"

    hand = feed(chin_hand)
    assert hand.pose_label == "none_chin" and hand.suppressed
    assert not (hand.pinched or hand.fist)
    assert fired == [], f"a resting hand fired {fired}"
    assert holds == [("mute", False)], "the mute did not come back"


# ── per-gesture distractors ─────────────────────────────────────────────────
# A hand on the chin recorded during the pinch session means "not a pinch",
# not "not anything". The label sheet, the gate and the enrolment session all
# have to agree on that.

from core.gesture_poses import (  # noqa: E402
    BLOCKS, BY_LABEL, COMMAND_LABELS, DISTRACTORS, distractors_for,
)


def test_every_command_has_its_own_distractors_bound_to_it():
    for command in COMMAND_LABELS:
        group = distractors_for(command)
        assert len(group) >= 3, f"{command} has {len(group)} distractors"
        for d in group:
            assert d.guards == command
            assert d.label.startswith(f"not_{command}_")
            assert set(d.blocks) == set(BY_LABEL[command].allows)
            assert d.label in NEGATIVE_LABELS, "a distractor must never drive anything"
            assert BLOCKS[d.label] == frozenset(d.blocks)
    # ...and they are different per gesture, which is the whole point.
    sheets = {c: tuple(d.label.split("_", 2)[-1] for d in g) for c, g in DISTRACTORS.items()}
    assert len(set(sheets.values())) == len(sheets)


def test_a_scoped_negative_bars_only_the_gesture_it_guards():
    assert not allows("not_pinch_chin", "pinch")
    assert not allows("not_pinch_chin", "tap")
    assert allows("not_pinch_chin", "fist")
    assert allows("not_pinch_chin", "dial_volume")
    assert not allows("not_fist_rest", "fist")
    assert allows("not_fist_rest", "pinch")


def test_a_pinch_distractor_withdraws_the_pinch_but_leaves_the_fist():
    eng, fired, holds = _engine()
    eng._pose_model = object()
    hand = _live_hand(pose_label="not_pinch_chin", pose_conf=0.9,
                      voter=PoseVoter(), fist=True)
    eng._gate(hand, now=1200.0, aspect=0.5625)
    assert not hand.pinched and hand.pinch_t == 0.0, "the pinch survived"
    assert hand.fist, "a not-a-pinch example took the fist away too"
    assert hand.palm_open and hand.ext == (True, True, True, True)
    assert not hand.suppressed and hand.reason == "not:not_pinch_chin"


def test_a_fist_distractor_leaves_the_pinch_alone():
    eng, _, _ = _engine()
    eng._pose_model = object()
    hand = _live_hand(pose_label="not_fist_rest", pose_conf=0.9,
                      voter=PoseVoter(), fist=True)
    eng._gate(hand, now=1200.0, aspect=0.5625)
    assert not hand.fist
    assert hand.pinched, "a not-a-fist example took the pinch away"


def test_a_dial_distractor_clears_only_the_dial_the_thumb_says_it_would_be():
    eng, _, _ = _engine()
    eng._pose_model = object()
    hand = _live_hand(pose_label="not_dial_volume_point", pose_conf=0.9,
                      voter=PoseVoter(), thumb_out=True, pinched=False)
    eng._gate(hand, now=1200.0, aspect=0.5625)
    assert hand.ext == (False, False, False, False), "the volume knob could still arm"
    hand = _live_hand(pose_label="not_dial_volume_point", pose_conf=0.9,
                      voter=PoseVoter(), thumb_out=False, pinched=False)
    eng._gate(hand, now=1200.0, aspect=0.5625)
    assert hand.ext == (True, True, True, True), "brightness was blocked by a volume distractor"


# ── the enrolment session ───────────────────────────────────────────────────

def test_the_capture_tap_diverts_frames_and_suspends_detection():
    import types

    eng, fired, _ = _engine()
    seen = []
    eng.arm_capture(lambda hands, names, aspect: seen.append((len(hands), names, aspect)))
    assert eng.capturing
    # `_process` is what the worker calls when no sink is armed; the tap is
    # checked in the worker, so emulate the worker's branch here.
    pts = pinch_hand()
    hands = [[types.SimpleNamespace(x=float(p[0]), y=float(p[1]), z=float(p[2])) for p in pts]]
    sink = eng._capture_sink
    sink(hands, ["Right"], 9 / 16)
    assert seen == [(1, ["Right"], 9 / 16)]
    assert eng._hands == {}, "a recorded frame reached the detectors"
    eng.disarm_capture()
    assert not eng.capturing and eng._capture_sink is None


class _FakeSource:
    """Feeds synthetic hands to whatever sink is armed, on a thread."""

    def __init__(self, maker_for_label, fps=60):
        import threading
        self.maker_for_label = maker_for_label
        self.label = None
        self._sink = None
        self._stop = threading.Event()
        self.fps = fps
        self.reloaded = 0
        self._t = threading.Thread(target=self._run, daemon=True)
        self._t.start()

    ready = True

    def _run(self):
        import time
        import types
        i = 0
        while not self._stop.is_set():
            sink, label = self._sink, self.label
            if sink is not None and label is not None:
                pts = self.maker_for_label[label](scale=0.9 + 0.01 * (i % 8),
                                                  noise=0.002, seed=i)
                sink([[types.SimpleNamespace(x=float(p[0]), y=float(p[1]),
                                             z=float(p[2])) for p in pts]],
                     ["Right"], 9 / 16)
                i += 1
            time.sleep(1.0 / self.fps)

    def arm(self, sink):
        self._sink = sink

    def disarm(self):
        self._sink = None

    def reload(self):
        self.reloaded += 1
        return True

    def close(self):
        self._stop.set()
        self._t.join(timeout=2)


def test_an_enrolment_records_each_gesture_then_its_own_distractors(monkeypatch, tmp_path):
    from core import gesture_enroll as ge
    from core import gesture_model as gm

    monkeypatch.setattr(gm, "DATASET_FILE", tmp_path / "dataset.jsonl")
    monkeypatch.setattr(ge, "MODEL_FILE", tmp_path / "model.npz")
    monkeypatch.setattr(ge, "SETTLE_SECONDS", 0.0)
    monkeypatch.setattr(ge, "MIN_CLIP_FRAMES", 5)
    monkeypatch.setattr(ge, "MIN_TRAIN_FRAMES", 5)

    makers = {"pinch": pinch_hand, "fist": fist_hand}
    for d in distractors_for("pinch"):
        makers[d.label] = chin_hand
    for d in distractors_for("fist"):
        makers[d.label] = palm_hand
    source = _FakeSource(makers)

    said, steps = [], []
    enroller = ge.GestureEnroller(source, say_fn=said.append, log=lambda m: None, beeps=False)

    def on_step(i, n, step):
        source.label = step.label
        steps.append((step.kind, step.label))

    try:
        result = enroller.run(["pinch", "fist"], seconds=0.4, on_step=on_step)
    finally:
        source.close()

    assert result["ok"] and result["trained"], result
    # Order: the command, then *its* distractors, then the next command.
    kinds = [k for k, _ in steps]
    labels = [l for _, l in steps]
    assert labels[0] == "pinch" and kinds[1:1 + len(distractors_for("pinch"))] == \
        ["distractor"] * len(distractors_for("pinch"))
    assert all(l.startswith("not_pinch_") for l in labels[1:1 + len(distractors_for("pinch"))])
    assert "fist" in labels and labels.index("fist") > labels.index("not_pinch_chin")
    assert all(l.startswith("not_fist_") for l in labels[labels.index("fist") + 1:])

    # Every clip was spoken, every clip got frames, and the dataset holds them.
    assert any("Pinch" in s for s in said) and any("not a pinch" in s for s in said)
    assert all(c.frames >= 5 for c in result["clips"]), result["clips"]
    have = gm.counts(gm.load_dataset())
    assert set(have) == set(labels)
    assert source.reloaded == 1, "the engine was not handed the new model"

    # Learning ONE gesture again ADDS to it -- a second take in different
    # light is variety, not a correction -- and leaves every other class
    # exactly as it was.
    before = dict(have)
    source2 = _FakeSource(makers)
    enroller2 = ge.GestureEnroller(source2, say_fn=lambda t: None, log=lambda m: None, beeps=False)
    try:
        r2 = enroller2.run(["pinch"], seconds=0.4,
                           on_step=lambda i, n, s: setattr(source2, "label", s.label))
    finally:
        source2.close()
    assert r2["ok"] and r2["replaced"] == 0, "a second take should not delete the first"
    after = gm.counts(gm.load_dataset())
    assert after["pinch"] > before["pinch"], "the new frames were not kept"
    assert after["not_pinch_chin"] > before["not_pinch_chin"]
    assert after["fist"] == before["fist"], "an unrelated gesture was touched"
    assert after["not_fist_rest"] == before["not_fist_rest"]

    # ...but a take that was genuinely bad can still be thrown away.
    mid = dict(after)
    source3 = _FakeSource(makers)
    enroller3 = ge.GestureEnroller(source3, say_fn=lambda t: None, log=lambda m: None,
                                   beeps=False, replace=True)
    try:
        r3 = enroller3.run(["pinch"], seconds=0.4,
                           on_step=lambda i, n, s: setattr(source3, "label", s.label))
    finally:
        source3.close()
    assert r3["ok"] and r3["replaced"] == sum(v for k, v in mid.items()
                                              if k == "pinch" or k.startswith("not_pinch_"))
    assert gm.counts(gm.load_dataset())["fist"] == before["fist"]


def test_forgetting_one_gesture_takes_its_distractors_with_it(monkeypatch, tmp_path):
    from core import gesture_enroll as ge
    from core import gesture_model as gm

    monkeypatch.setattr(gm, "DATASET_FILE", tmp_path / "dataset.jsonl")
    monkeypatch.setattr(ge, "MODEL_FILE", tmp_path / "model.npz")
    rows = []
    for label in ("pinch", "not_pinch_chin", "fist", "not_fist_rest"):
        rows += [Sample(label, "Right", 9 / 16, [list(p) for p in pinch_hand(seed=i)])
                 for i in range(3)]
    gm.append_samples(rows)
    (tmp_path / "model.npz").write_bytes(b"x")

    out = ge.forget(["pinch"])
    assert out["dropped"] == 6
    assert set(gm.counts(gm.load_dataset())) == {"fist", "not_fist_rest"}
    assert not (tmp_path / "model.npz").exists()


def test_the_reference_set_stays_bounded_however_big_the_archive_gets():
    """The archive may grow forever; what the classifier loads may not.

    Every hand, every frame, is matched against the whole reference set on
    the camera thread -- which shares an interpreter with the audio callback.
    Measured on an M5 Air: 27k vectors cost 0.24 ms per hand, 218k cost
    3.17 ms and scan 77 MB. So re-learning a pose for a year must not end in
    a classifier that stutters the voice.
    """
    # The real sheet is 21 classes; use that, because the budget only has to
    # bite once there is enough data to exceed it.
    labels = [f"pose_{i}" for i in range(21)]
    one = [Sample(l, "Right", 9 / 16, [list(p) for p in pinch_hand(seed=i)])
           for l in labels for i in range(50)]

    for mult in (1, 10, 100):
        kept, factor = gm_budget(one * mult, 6)
        vectors = len(kept) * (factor + 1)
        assert vectors <= gm_VECTOR_BUDGET, f"{mult}x archive -> {vectors} vectors"
        assert len(kept) <= gm_PER_LABEL_CAP * len(labels)

    # Under the budget, the requested augmentation is honoured in full...
    _, small = gm_budget(one, 6)
    assert small == 6, "a small archive should not be padded less than asked"
    # ...and once real frames are plentiful they displace the synthetic ones.
    _, large = gm_budget(one * 100, 6)
    assert large < small, "augmentation should fall as real data accumulates"

    # The newest frames are the ones kept -- your hands and camera as they
    # are now, not as they were a year ago.
    old_take = [Sample("pinch", "Right", 9 / 16, [[0.0, 0.0, 0.0]] * 21)
                for _ in range(gm_PER_LABEL_CAP)]
    new_take = [Sample("pinch", "Right", 9 / 16, [[1.0, 1.0, 1.0]] * 21)
                for _ in range(10)]
    kept, _ = gm_budget(old_take + new_take, 0)
    assert sum(1 for s in kept if s.lms[0][0] == 1.0) == 10, "newest take was dropped"


# ── capture pacing ──────────────────────────────────────────────────────────
# The engine's responsiveness is the gap between detections, and its idle
# cost is the same number when nobody is there. Both are decided by the
# constants below and by _next_frame, so they are worth pinning down.

def test_capture_constants_match_the_camera():
    """The engine must not pace itself slower than the camera delivers.

    Measured: the Mac's camera gives 30 fps at 720p, cap.read() blocks
    16-33 ms for it, and detection is 10 ms. Targeting fewer frames than
    the camera provides adds latency for nothing.
    """
    from core import gestures as g
    assert g.CAPTURE_FPS == 30
    assert g.IDLE_FPS < g.CAPTURE_FPS          # idling is cheaper, not faster
    assert g._CAMERA_PERIOD == 1.0 / g.CAPTURE_FPS


def test_next_frame_returns_newest_and_waits_only_for_unseen(monkeypatch):
    """_next_frame hands back the newest frame without re-waiting for it."""
    import threading
    from core.gestures import GestureEngine

    eng = GestureEngine(lambda *a, **k: None)
    eng._grab_new = threading.Condition()
    eng._grab_frame, eng._grab_seq = "frame-1", 1

    # A frame we have not seen comes back at once, with its sequence number.
    frame, seq = eng._next_frame(0, timeout=0.2)
    assert (frame, seq) == ("frame-1", 1)

    # Asking again for the same one waits (and times out) rather than
    # handing the detector a frame it has already processed.
    t0 = time.perf_counter()
    frame, seq = eng._next_frame(1, timeout=0.15)
    assert time.perf_counter() - t0 >= 0.1
    assert seq == 1


def test_stop_grabber_is_safe_before_start():
    """Stopping a camera that never opened must not raise."""
    from core.gestures import GestureEngine
    GestureEngine(lambda *a, **k: None)._stop_grabber()


def test_face_guard_is_off_by_default():
    """A gesture made in front of your face is still a gesture.

    The zone refused any hand inside the detected face box unless the pose
    model was very confident, which meant deliberate commands held near the
    face did nothing. The trained model already separates a chin-rest from
    a pinch, so the zone is opt-in now.
    """
    from core.gestures import GestureEngine
    assert GestureEngine(lambda *a, **k: None)._use_face_guard is False


def test_with_no_hand_in_view_only_wanted_pictures_are_copied_out():
    """The camera's queue is always emptied, but a copy costs time and is only
    made for a picture somebody will look at, and that one must be fresh."""
    from core.gestures import GestureEngine

    class Camera:
        n = copied = 0

        def grab(self):
            time.sleep(0.005)
            self.n += 1
            return True

        def retrieve(self):
            self.copied += 1
            return True, self.n

    cam, eng = Camera(), GestureEngine(lambda *a, **k: None)
    eng._start_grabber(cam)
    try:
        time.sleep(0.1)
        assert cam.copied > 5                              # a hand is about: every one
        eng._grab_all = False
        time.sleep(0.05)
        before, seq = cam.copied, eng._grab_seq
        time.sleep(0.1)
        assert cam.copied == before                        # nobody asked
        asked = cam.n
        frame, seq2 = eng._next_frame(seq, timeout=1.0)
        assert frame >= asked and seq2 == seq + 1 and cam.copied == before + 1
    finally:
        eng._stop_grabber()


def test_a_camera_that_does_not_wait_is_not_asked_flat_out():
    """DirectShow answers grab() at once and waits in retrieve(). Skipping
    pictures there once kept a whole processor core busy."""
    from core.gestures import GestureEngine

    class Camera:
        n = 0

        def grab(self):
            self.n += 1
            return True

        def retrieve(self):
            time.sleep(0.03)
            return True, self.n

    cam, eng = Camera(), GestureEngine(lambda *a, **k: None)
    eng._start_grabber(cam)
    try:
        eng._grab_all = False
        time.sleep(0.1)
        before = cam.n
        time.sleep(0.5)
        assert cam.n - before < 40
        t = time.perf_counter()
        frame, _ = eng._next_frame(eng._grab_seq, timeout=1.0)
        assert frame and time.perf_counter() - t < 0.15          # and a picture still comes at once when wanted
    finally:
        eng._stop_grabber()
