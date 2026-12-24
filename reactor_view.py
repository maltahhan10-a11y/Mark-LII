"""The 3D arc reactor (orb3d/) in a Qt widget, for the orb and the overview.

    view = reactor_view.make(parent, "orb", ready=..., lost=...)

`ready` runs once the reactor is really on screen, `lost` if this computer
cannot draw it well: no WebGL, no graphics card behind it, frames too slow
to look smooth, or the graphics process died. The
caller paints presence.py's reactor before the first and after the second, at
the same place and size, so there is always a reactor to see.
"""
from __future__ import annotations

import os
from pathlib import Path

from PyQt6.QtCore import Qt, QTimer, QUrl
from PyQt6.QtGui import QColor

_DIR = Path(__file__).resolve().parent / "orb3d"
_retired: list = []
RADIUS = 0.394                     # the housing's radius as a share of the view's side


def wanted() -> bool:
    """3D unless the user chose the light version in Settings."""
    from core import models
    return str(models.config().get("orb_style") or "reactor").lower() != "minimal"


def retire(view) -> None:
    """Take a view that cannot draw the reactor off the screen for good.

    It is kept, not deleted: Python's garbage collector crashed on Windows
    over what a deleted web view leaves behind. Discarding the page ends its
    renderer process, so what is kept is only an empty widget.
    """
    if view is None:
        return
    _retired.append(view)
    view.hide()

    def discard() -> None:
        try:
            page = view.page()
            page.setLifecycleState(page.LifecycleState.Discarded)
        except RuntimeError:                                # the window it was in has gone
            pass
    QTimer.singleShot(1000, discard)


def make(parent, page: str, ready, lost, background: str = ""):
    """`background` is the colour behind it. Leave it out only for a window that
    is see-through itself: Qt draws a see-through page over everything else in
    its window, so nothing could ever be shown on top of the reactor."""
    try:
        from PyQt6.QtWebEngineWidgets import QWebEngineView
        v = QWebEngineView(parent)
    except Exception as exc:
        print(f"[Reactor] 3D is not available here ({exc})")
        QTimer.singleShot(0, lost)
        return None
    if not background:
        v.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
    v.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
    v.setContextMenuPolicy(Qt.ContextMenuPolicy.NoContextMenu)
    v.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    v.setStyleSheet(f"background: {background or 'transparent'}")
    v.page().setBackgroundColor(QColor(background) if background else QColor(0, 0, 0, 0))
    state = {"done": False}

    def settle(ok) -> None:
        if state["done"] and ok:
            return
        state["done"] = True
        (ready if ok else lost)()

    def loaded(ok: bool) -> None:
        if ok:
            v.page().runJavaScript(f"!!window.{page}", settle)      # false when WebGL refused to start
        else:
            settle(False)

    v.loadFinished.connect(loaded)
    v.renderProcessTerminated.connect(lambda *_: v not in _retired and settle(False))
    v.titleChanged.connect(lambda title: settle(False) if title == "too slow" else None)
    url = QUrl.fromLocalFile(str(_DIR / f"{page}.html"))
    if os.environ.get("JARVIS_REACTOR") == "anyway":      # tests on machines without a graphics card
        url.setFragment("anyway")
    v.setUrl(url)
    return v
