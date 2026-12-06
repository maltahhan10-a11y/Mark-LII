"""The orb's scale_by/set_scale must actually resize (a bad edit once made both
return before doing anything). Run on a stub so no window or web view is built."""
import os
import sys
import types
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import overlay


def _stub(scale=1.0):
    s = types.SimpleNamespace(_scale=scale, placed=0, moved=None)
    s._apply_size = lambda: None
    s.width = lambda: int(200 * s._scale)
    s.height = lambda: int(200 * s._scale)
    s.frameGeometry = lambda: types.SimpleNamespace(topLeft=lambda: types.SimpleNamespace(x=lambda: 100, y=lambda: 100))
    s._move_to = lambda x, y: setattr(s, "moved", (x, y))
    s.update = lambda: None
    s._place_3d = lambda: setattr(s, "placed", s.placed + 1)
    s.set_scale = lambda v: overlay.FloatingOrb.set_scale(s, v)
    return s


def test_scale_by_grows_shrinks_and_clamps():
    s = _stub()
    assert overlay.FloatingOrb.scale_by(s, 1.25) == 1.25
    assert s.placed == 1 and s.moved is not None          # re-centred, web view re-placed
    assert overlay.FloatingOrb.scale_by(s, 0.8) == 1.0
    assert overlay.FloatingOrb.scale_by(s, 100) == overlay.ORB_SCALE_MAX
    assert overlay.FloatingOrb.scale_by(s, 1e-6) == overlay.ORB_SCALE_MIN


def test_bad_ratios_are_ignored():
    s = _stub(1.1)
    for bad in ("x", float("nan"), -1, 0):
        assert overlay.FloatingOrb.scale_by(s, bad) == 1.1
    assert s.placed == 0
