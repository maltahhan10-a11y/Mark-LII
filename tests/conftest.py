"""QtWebEngine has to be imported (and GL contexts shared) before any
QApplication exists, and Chromium needs the app to have a program name --
so the session's one QApplication is made here, first, with one."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
# Hermetic inference: never divert models.call to a real local server in
# tests (live config may prefer local). Inference tests that exercise
# diversion delete this explicitly.
os.environ.setdefault("MARKLII_NO_LOCAL", "1")
try:
    from PyQt6.QtCore import QCoreApplication, Qt
    from PyQt6 import QtWebEngineWidgets  # noqa: F401
    QCoreApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
    from PyQt6.QtWidgets import QApplication
    _APP = QApplication.instance() or QApplication(["pytest"])
except Exception:
    pass


import pytest  # noqa: E402


# What only the Mac has: its notes scripts, its helper's socket, the tree-first screen loop, file modes, and the
# exploded reactor it draws (the PC has its own, which tests/reactor_run.py and app.yml look at with a real window).
MAC_ONLY = {"test_helix_core", "test_reactor_pages", "test_missing_helper_is_reported_not_raised_raw",
            "test_do_stops_when_the_user_moves_the_mouse_and_uses_the_tree_first", "test_adding_to_a_note_never_rewrites_one_with_a_checklist",
            "test_the_hub_steps_aside_before_the_first_look"}


def pytest_collection_modifyitems(items):
    import sys
    if sys.platform == "win32":
        for it in items:
            if it.module.__name__.rsplit(".", 1)[-1] in MAC_ONLY or it.originalname in MAC_ONLY:
                it.add_marker(pytest.mark.skip(reason="the Mac's own"))


@pytest.fixture(autouse=True)
def _keep_off_the_real_desktop(monkeypatch, request):
    from tests import _no_real_input as guard
    guard.install(monkeypatch, live_models=request.module.__name__.rsplit(".", 1)[-1] in ("test_inference", "test_models_routing"))


@pytest.fixture(autouse=True)
def _errors_in_slots_fail_the_test(monkeypatch):
    """PyQt ends the program when a slot raises and sys.excepthook is Python's own: the run would simply stop.
    Here the error fails the test it happened in. (In the app, crash_guard.catch() does this job.)"""
    import sys
    import traceback
    seen = []
    monkeypatch.setattr(sys, "excepthook", lambda t, e, tb: seen.append("".join(traceback.format_exception(t, e, tb))))
    yield
    assert not seen, "an error nobody caught:\n" + seen[0]
