"""QtWebEngine has to be imported (and GL contexts shared) before any
QApplication exists, and Chromium needs the app to have a program name --
so the session's one QApplication is made here, first, with one."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
try:
    from PyQt6.QtCore import QCoreApplication, Qt
    from PyQt6 import QtWebEngineWidgets  # noqa: F401
    QCoreApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
    from PyQt6.QtWidgets import QApplication
    _APP = QApplication.instance() or QApplication(["pytest"])
except Exception:
    pass
