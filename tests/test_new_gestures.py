"""Synthetic tests for the fist-mute and two-hand resize gestures.

Neither can be checked by eye without a camera and a pair of hands, and both
are held states, so the thing worth testing is the *transitions*: engaging,
releasing, and the near-misses each guard against. The detectors are driven
directly with hand state, which keeps MediaPipe and the webcam out of it.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.gestures import (
    FIST_OFF_FRAMES, FIST_ON_FRAMES, RESIZE_ARM_FRAMES, RESIZE_DEADZONE,
    GestureEngine, _Hand,
)


def _engine():
    holds, resizes = [], []
    eng = GestureEngine(
        on_gesture=lambda n, m: None,
        on_hold=lambda name, active: holds.append((name, active)),
        on_resize=resizes.append,
    )
    return eng, holds, resizes


def _hand(**kw):
    h = _Hand()
    for k, v in kw.items():
        setattr(h, k, v)
    return h


# ── fist -> mute ────────────────────────────────────────────────────────────

def test_fist_engages_after_debounce_and_releases_on_open():
    eng, holds, _ = _engine()
    eng._hands = {0: _hand(fist=True)}
    for _ in range(FIST_ON_FRAMES - 1):
        eng._detect_fist()
    assert holds == [], "engaged before the debounce elapsed"
    eng._detect_fist()
    assert holds == [("mute", True)]

    eng._hands = {0: _hand(fist=False)}
    for _ in range(FIST_OFF_FRAMES - 1):
        eng._detect_fist()
    assert holds == [("mute", True)], "released before the debounce elapsed"
    eng._detect_fist()
    assert holds == [("mute", True), ("mute", False)]


def test_hand_leaving_frame_releases_the_mute():
    """Walking away must give the microphone back, not leave it dead."""
    eng, holds, _ = _engine()
    eng._hands = {0: _hand(fist=True)}
    for _ in range(FIST_ON_FRAMES):
        eng._detect_fist()
    eng._hands = {}
    for _ in range(FIST_OFF_FRAMES):
        eng._detect_fist()
    assert holds[-1] == ("mute", False)


def test_thumbs_up_does_not_mute():
    """A thumbs-up folds all four fingers too; the thumb is what separates it."""
    eng, holds, _ = _engine()
    eng._hands = {0: _hand(fist=False, thumb_out=True)}
    for _ in range(FIST_ON_FRAMES * 3):
        eng._detect_fist()
    assert holds == []


def test_a_flicker_does_not_release():
    """One dropped tracking frame must not flick the microphone back on."""
    eng, holds, _ = _engine()
    eng._hands = {0: _hand(fist=True)}
    for _ in range(FIST_ON_FRAMES):
        eng._detect_fist()
    eng._hands = {}
    eng._detect_fist()                      # a single lost frame
    eng._hands = {0: _hand(fist=True)}
    for _ in range(FIST_ON_FRAMES):
        eng._detect_fist()
    assert holds == [("mute", True)]


def test_a_ghost_hand_is_ignored():
    eng, holds, _ = _engine()
    eng._hands = {0: _hand(fist=True, ghost=True)}
    for _ in range(FIST_ON_FRAMES * 3):
        eng._detect_fist()
    assert holds == []


# ── two-hand pinch -> resize ────────────────────────────────────────────────

def _pinch_pair(ax, ay, bx, by):
    return {0: _hand(pinched=True, x=ax, y=ay),
            1: _hand(pinched=True, x=bx, y=by)}


def _arm(eng, span=0.30):
    eng._hands = _pinch_pair(0.0, 0.0, span, 0.0)
    for _ in range(RESIZE_ARM_FRAMES + 1):
        eng._detect_resize()


def test_pulling_apart_grows_and_together_shrinks():
    eng, _, sizes = _engine()
    _arm(eng, 0.30)
    sizes.clear()
    eng._hands = _pinch_pair(0.0, 0.0, 0.45, 0.0)     # apart
    eng._detect_resize()
    assert sizes and sizes[-1] > 1.0

    sizes.clear()
    eng._hands = _pinch_pair(0.0, 0.0, 0.22, 0.0)     # together
    eng._detect_resize()
    assert sizes and sizes[-1] < 1.0


def test_a_diagonal_pull_is_measured_on_the_true_separation():
    """The gesture is described as diagonal, so it must not read one axis."""
    eng, _, sizes = _engine()
    _arm(eng, 0.30)
    sizes.clear()
    # Same separation, rotated 45 degrees: distance is unchanged, so nothing
    # should be emitted just for turning the hands.
    d = 0.30 / (2 ** 0.5)
    eng._hands = _pinch_pair(0.0, 0.0, d, d)
    eng._detect_resize()
    assert sizes == []

    # Now pull along the diagonal: that is a real change and must register.
    eng._hands = _pinch_pair(0.0, 0.0, d * 1.5, d * 1.5)
    eng._detect_resize()
    assert sizes and sizes[-1] > 1.0


def test_ratios_compose_to_the_total_change():
    eng, _, sizes = _engine()
    _arm(eng, 0.20)
    sizes.clear()
    for span in (0.24, 0.30, 0.40):
        eng._hands = _pinch_pair(0.0, 0.0, span, 0.0)
        eng._detect_resize()
    total = 1.0
    for r in sizes:
        total *= r
    assert abs(total - (0.40 / 0.20)) < 1e-6


def test_one_hand_or_an_open_hand_does_nothing():
    eng, _, sizes = _engine()
    eng._hands = {0: _hand(pinched=True, x=0.0, y=0.0)}
    for _ in range(RESIZE_ARM_FRAMES * 2):
        eng._detect_resize()
    eng._hands = {0: _hand(pinched=True, x=0.0, y=0.0),
                  1: _hand(pinched=False, x=0.3, y=0.0)}
    for _ in range(RESIZE_ARM_FRAMES * 2):
        eng._detect_resize()
    assert sizes == []


def test_jitter_below_the_deadzone_is_ignored():
    eng, _, sizes = _engine()
    _arm(eng, 0.30)
    sizes.clear()
    eng._hands = _pinch_pair(0.0, 0.0, 0.30 * (1 + RESIZE_DEADZONE / 2), 0.0)
    eng._detect_resize()
    assert sizes == []


def test_releasing_and_regrabbing_does_not_jump():
    """A new grab continues from the current size, it does not snap back."""
    eng, _, sizes = _engine()
    _arm(eng, 0.30)
    sizes.clear()
    eng._hands = {}                       # let go
    eng._detect_resize()
    _arm(eng, 0.80)                       # grab again, hands much wider apart
    assert sizes == [], "re-grabbing emitted a jump"


# ── two-hand pinch is THE orb-size gesture: the one-hand pinch gestures stay out ──

def _drag_engine():
    drags, fired, sizes = [], [], []
    eng = GestureEngine(on_gesture=lambda n, m: fired.append(n), on_drag=lambda dx, dy: drags.append((dx, dy)),
                        on_resize=sizes.append)
    return eng, drags, fired, sizes


def _pinched_hand(x, t0=0.0):
    # held well past the tap window, so a lone hand would be a drag
    return _hand(pinched=True, x=x, y=0.0, sx=x, sy=0.0, pinch_t=t0, pinch_origin=(x, 0.0))


def test_one_hand_pinch_drag_still_moves_the_orb():
    eng, drags, _, _ = _drag_engine()
    h = _pinched_hand(0.2)
    eng._hands = {0: h}
    now = 1000.0
    for step in range(4):
        h.x = h.sx = 0.2 + 0.05 * step
        eng._detect_drag(h, now + step * 33)
    assert drags, "a single pinch-drag must still move the orb"


def test_no_drag_while_both_hands_pinch_or_after_until_let_go():
    eng, drags, _, sizes = _drag_engine()
    a, b = _pinched_hand(0.1), _pinched_hand(0.4)
    eng._hands = {0: a, 1: b}
    now = 1000.0
    for step in range(RESIZE_ARM_FRAMES + 4):
        a.x = a.sx = 0.1 - 0.02 * step          # pulling apart
        b.x = b.sx = 0.4 + 0.02 * step
        for h in (a, b):
            eng._detect_drag(h, now + step * 33)
        eng._detect_resize()
    assert sizes and all(r > 1.0 for r in sizes), "apart must grow the orb"
    assert drags == [], "a resize must never also drag the orb"
    # one hand lets go; the other is still pinched and moving -- still no drag
    del eng._hands[1]
    for step in range(4):
        a.x = a.sx = 0.0 + 0.05 * step
        eng._detect_drag(a, now + 1000 + step * 33)
    assert drags == [], "the leftover pinch must not yank the orb"


def test_releasing_a_resize_pinch_is_not_a_wake_tap():
    eng, _, fired, _ = _drag_engine()
    a, b = _pinched_hand(0.1, t0=950.0), _pinched_hand(0.4, t0=950.0)
    eng._hands = {0: a, 1: b}
    for _ in range(RESIZE_ARM_FRAMES + 1):
        eng._detect_resize()
    for h in (a, b):                            # quick release, inside the tap window
        h.pinched = False
        eng._detect_tap(h, 1100.0)
    assert "wake" not in fired
    assert not a.resized and not b.resized      # cleared, so the next pinch can tap again


def test_a_dropped_frame_does_not_end_or_jump_the_resize():
    eng, _, _, sizes = _drag_engine()
    _arm(eng, 0.30)
    sizes.clear()
    eng._hands = {0: _hand(pinched=True, x=0.0), 1: _hand(pinched=False, x=0.30)}   # tracker blinks
    eng._detect_resize()
    assert eng._resize_frames >= RESIZE_ARM_FRAMES, "one blink must not disarm the resize"
    eng._hands = _pinch_pair(0.0, 0.0, 0.36, 0.0)   # back, a little wider
    eng._detect_resize()
    assert sizes == [], "the frame after a blink re-anchors instead of jumping"
    eng._hands = _pinch_pair(0.0, 0.0, 0.45, 0.0)
    eng._detect_resize()
    assert sizes and sizes[-1] > 1.0, "and keeps resizing without re-arming"


# ── a fast palm the tracker loses for a moment ──────────────────────────────

def _sweep(eng, xs, step=70.0, t=1000.0):
    """Open palms at `xs`, None where the tracker found nothing."""
    from core import gestures as g

    def read(hand, lms, now, aspect, y_scale):
        hand.x, hand.ext, hand.palm_open, hand.span = lms[0].x, (True,) * 4, True, 0.2
    eng._read_hand = read
    eng._pose_model = None
    lm = type("L", (), {"y": 0.5, "z": 0.0})
    for x in xs:
        hands = []
        if x is not None:
            p = lm()
            p.x = x
            hands = [[p]]
        eng._process(t, hands, 0.5625, 1.0)
        t += step
    return g


def test_a_sweep_survives_a_lost_picture_but_not_a_real_absence():
    fired = []
    eng = GestureEngine(on_gesture=lambda n, m: fired.append((n, m.get("direction"))))
    _sweep(eng, [0.2, 0.2, 0.3, 0.42, None, None, 0.68, 0.76])
    assert fired == [("dismiss", "right")]

    fired.clear()
    eng = GestureEngine(on_gesture=lambda n, m: fired.append((n, m.get("direction"))))
    _sweep(eng, [0.2, 0.2, 0.2, 0.2, None, None, None, None, None, 0.8, 0.8, 0.8, 0.8])
    assert fired == []                         # one hand lowered, then another raised
