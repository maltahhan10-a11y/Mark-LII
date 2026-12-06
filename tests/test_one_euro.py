import math
import random

from core.one_euro import OneEuro, OneEuroAngle


def test_still_hand_jitter_is_suppressed():
    rng = random.Random(1)
    f = OneEuro(min_cutoff=1.2, beta=8.0)
    raw, out = [], []
    for i in range(120):
        x = 0.5 + rng.gauss(0, 0.004)
        raw.append(x); out.append(f(x, i / 30))
    spread = lambda v: max(v[60:]) - min(v[60:])
    assert spread(out) < spread(raw) * 0.35


def test_fast_motion_barely_lags():
    f = OneEuro(min_cutoff=1.2, beta=8.0)
    for i in range(20):
        y = f(i * 0.04, i / 30)          # 1.2 width/s sweep
    assert abs(y - 19 * 0.04) < 0.03     # under a frame's travel behind


def test_angle_crossing_the_seam_is_continuous():
    f = OneEuroAngle()
    outs = [f(math.pi - 0.05 + i * 0.02, i / 30) for i in range(10)]   # wraps past +pi
    for a, b in zip(outs, outs[1:]):
        d = (b - a + math.pi) % (2 * math.pi) - math.pi
        assert abs(d) < 0.1
