"""The floating orb's travel, and the gestures that drive it, without a camera."""
import math
import os
import sys
import types
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import orb_motion as om
from core import gestures as g

SCREEN = [(0, 0, 1920, 1040)]
W, H = 168, 218


def clamp(screens=SCREEN):
    return lambda x, y: om.keep_on_screens(x, y, W, H, screens)


def drag(m, dx, frames=8, dt=1 / 30, still=0):
    """A hand moving `dx` a frame at camera rate, the window stepping at 60 Hz."""
    t = 0.0
    for i in range(frames + still):
        m.drag(dx if i < frames else 0.0, 0, t)
        for _ in range(2):
            m.step(dt / 2, clamp())
        t += dt
    return t


def run(m, screens=SCREEN, seconds=6.0):
    hits = []
    for _ in range(int(seconds * 60)):
        hit = m.step(1 / 60, clamp(screens))
        if hit:
            hits.append(hit)
        if not m.moving:
            break
    return hits


def test_slow_moves_are_not_rounded_away():
    m = om.Motion()
    m.hold(500, 300)
    t = drag(m, 0.4, frames=50)
    m.let_go(t)
    run(m)
    assert abs(m.x - 520) < 0.6 and m.mode == "still"


def test_it_eases_to_the_hand_without_overshooting():
    m = om.Motion()
    m.hold(100, 100)
    m.to(200, 100, 0.0)
    xs = []
    for _ in range(30):
        m.step(1 / 60, clamp())
        xs.append(m.x)
    assert xs == sorted(xs) and 199 < xs[-1] <= 200


def test_letting_go_in_mid_swing_throws_it():
    m = om.Motion()
    m.hold(300, 300)
    t = drag(m, 40)
    m.let_go(t)
    assert m.mode == "free" and 900 < m.vx < 1500
    x = m.x
    run(m)
    assert m.x > x + 200 and m.mode == "still"


def test_stopping_before_letting_go_leaves_it_there():
    m = om.Motion()
    m.hold(300, 300)
    t = drag(m, 40, still=6)
    m.let_go(t)
    run(m)
    assert abs(m.x - 620) < 1


def test_a_hand_that_vanished_long_ago_does_not_throw():
    m = om.Motion()
    m.hold(300, 300)
    t = drag(m, 40)
    m.let_go(t + 0.5)
    assert m.mode == "settling"


def test_it_bounces_off_an_edge_and_stays_on_the_screen():
    m = om.Motion()
    m.hold(1500, 300)
    m.vx, m.mode = 4000.0, "free"
    hits = run(m)
    assert hits and hits[0][0] > 0 and hits[0][1] == 0
    assert m.x + W <= 1920 + 12.01 and m.mode == "still"


def test_it_crosses_to_a_second_screen_but_not_into_nothing():
    two = SCREEN + [(1920, 0, 3840, 1040)]
    m = om.Motion()
    m.hold(1600, 300)
    m.vx, m.mode = 4000.0, "free"
    run(m, two)
    assert m.x > 1920
    assert om.keep_on_screens(5000, 300, W, H, two)[0] == 3840 + 12 - W
    assert om.keep_on_screens(-500, -500, W, H, two) == (-12, -12)


# ── the engine ───────────────────────────────────────────────────────────────

def engine():
    log = []
    e = g.GestureEngine(on_gesture=lambda n, m: log.append(("fire", n)),
                        on_drag=lambda dx, dy: log.append(("drag", dx, dy)),
                        on_resize=lambda r: log.append(("resize", r)),
                        on_grip=lambda how, on: log.append((how, on)),
                        on_twist=lambda a: log.append(("twist", a)),
                        on_hand=lambda at: log.append(("hand", at)))
    return e, log


def hand(x=0.5, y=0.3, **kw):
    h = g._Hand(x=x, y=y, wrist=(x, y + 0.1), mcp=(x, y))
    for k, v in kw.items():
        setattr(h, k, v)
    return h


def test_a_grip_survives_one_lost_frame_and_then_lets_go():
    e, log = engine()
    e._hands = {0: hand(dragging=True)}
    e._emit_grips()
    e._hands[0].dragging = False
    e._emit_grips()
    e._hands[0].dragging = True
    e._emit_grips()
    assert log == [("one", True)]
    e._hands = {}
    for _ in range(4):
        e._emit_grips()
    assert log == [("one", True), ("one", False)]


def test_two_pinched_hands_turn_it_whichever_is_called_first():
    e, log = engine()
    total = 0.0
    for i in range(20):
        a = i * 0.05
        p = hand(0.5 + 0.2 * math.cos(a), 0.3 + 0.2 * math.sin(a), pinched=True)
        q = hand(0.5 - 0.2 * math.cos(a), 0.3 - 0.2 * math.sin(a), pinched=True)
        e._hands = {0: p, 1: q} if i % 3 else {0: q, 1: p}
        e._detect_resize()
        e._emit_grips()
    total = sum(x[1] for x in log if x[0] == "twist")
    assert 0.75 < total < 0.95 and ("two", True) in log
    assert not [x for x in log if x[0] == "resize"]        # turned, not resized


def test_where_the_hand_is_comes_in_steps_and_ends_with_none():
    e, log = engine()
    e._hands = {0: hand(0.75, 0.28)}
    e._emit_hand(0.5625)
    e._emit_hand(0.5625)                                   # a still hand costs nothing
    assert len(log) == 1
    x, y, lean = log[0][1]
    assert abs(x - 0.5) < 1e-6 and abs(y) < 0.01 and abs(lean) < 1e-6
    e._hands[0].suppressed = True                          # a hand at rest is not followed
    e._emit_hand(0.5625)
    assert log[-1] == ("hand", None)


def test_losing_the_camera_drops_everything():
    e, log = engine()
    e._hands = {0: hand(dragging=True)}
    e._emit_grips()
    e._emit_hand(0.5625)
    e._let_go()
    assert log[-2:] == [("one", False), ("hand", None)]


# ── the orb itself ───────────────────────────────────────────────────────────

def orb(live=True):
    import overlay
    s = types.SimpleNamespace(_scale=1.0, _scale_to=1.0, _open=0.0, _live3d=live, js=[])
    s._js = s.js.append
    s._start_glide = lambda: None
    s.scaled = types.SimpleNamespace(emit=lambda: None)
    return overlay, s, lambda r, **k: overlay.FloatingOrb.pull(s, r, **k)


def test_pulling_past_the_largest_opens_it_and_closing_comes_first():
    ov, s, pull = orb()
    for _ in range(40):
        pull(1.05)
    assert s._scale_to == ov.ORB_SCALE_MAX and s._open == 1.0
    pull(0.8)
    assert 0 < s._open < 1 and s._scale_to == ov.ORB_SCALE_MAX
    for _ in range(20):
        pull(0.95)
    assert s._open == 0.0 and s._scale_to < ov.ORB_SCALE_MAX


def test_a_wheel_or_a_painted_orb_never_opens():
    for live, kw in ((True, {"may_open": False}), (False, {})):
        ov, s, pull = orb(live)
        for _ in range(40):
            pull(1.05, **kw)
        assert s._open == 0.0 and s._scale_to == ov.ORB_SCALE_MAX
    for bad in ("x", float("nan"), -1, 0):
        assert pull(bad) == ""


def test_a_throw_survives_a_window_that_was_busy():
    """Every move and the release arrive in one go, long after they happened:
    what counts is when the hand made them."""
    m = om.Motion()
    m.hold(300, 300)
    for i in range(8):
        m.drag(40, 0, i / 30)
    m.let_go(8 / 30)
    assert m.mode == "free" and 900 < m.vx < 1500
