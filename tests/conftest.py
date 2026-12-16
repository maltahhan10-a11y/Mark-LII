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


@pytest.fixture(autouse=True)
def _keep_off_the_real_desktop(monkeypatch, request):
    from tests import _no_real_input as guard
    guard.install(monkeypatch, live_models=request.module.__name__.rsplit(".", 1)[-1] in ("test_inference", "test_models_routing"))
