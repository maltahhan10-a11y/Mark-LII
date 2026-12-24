"""Nothing in a test run may read or touch the real desktop.

2026-12-16: the screen agent's tests faked the mouse and the screenshot model,
but the agent had since learned to act through the accessibility tree, and
neither that nor its planner was faked. With a readable app in front, the run
pressed real buttons in the user's browser. So it is blocked here, for every
test, at the lowest level: no accessibility action, no posted event, no live
model call. A test that needs one of these fakes it.
"""


class RealInput(AssertionError):
    pass


def _blocked(what):
    def no(*_a, **_k):
        raise RealInput(f"a test tried to {what}; fake it in the test")
    return no


def install(mp, live_models: bool = False) -> None:
    """`live_models`: the test is about models.call itself and fakes what is under it."""
    try:
        import ApplicationServices as AS
        import Quartz
        mp.setattr(AS, "AXUIElementPerformAction", _blocked("press something in a real app"))
        mp.setattr(AS, "AXUIElementSetAttributeValue", _blocked("change something in a real app"))
        for mod in (AS, Quartz):
            for name in ("CGEventPost", "CGEventPostToPid", "CGWarpMouseCursorPosition"):
                if hasattr(mod, name):
                    mp.setattr(mod, name, _blocked("send real keys or clicks"))
    except ImportError:
        pass
    from core import ax, models
    mp.setattr(ax, "trusted", lambda: False)              # so the tree is never read either, unless a test says so
    mp.setattr(ax, "activate", lambda pid, wait_s=0: False)
    if not live_models:
        mp.setattr(models, "call", _blocked("ask a live model"))
