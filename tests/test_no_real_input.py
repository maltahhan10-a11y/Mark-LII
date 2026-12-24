"""The guard that keeps a test run off the user's desktop is really on (see _no_real_input)."""
import sys

import pytest

from actions import computer_control as cc
from actions import screen_agent as sa
from core import ax, models
from tests._no_real_input import RealInput


@pytest.mark.skipif(sys.platform != "darwin" or not ax._OK, reason="macOS only")
def test_presses_fills_keys_and_clicks_are_blocked():
    el = ax.Element(id=1, role="AXButton", title="Send", ref=object())
    for act in (lambda: ax.press(el), lambda: ax.set_value(el, "x"), lambda: cc._press("enter"), lambda: cc._click(1, 1)):
        with pytest.raises(RealInput):
            act()


def test_the_takeover_loop_cannot_reach_a_model_or_the_tree():
    assert not sa._ax_wanted()
    with pytest.raises(RealInput):
        models.call("fast", "x")
