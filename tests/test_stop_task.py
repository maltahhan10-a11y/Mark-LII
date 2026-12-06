"""STOP on a running task: the TASKS view's pill, and main's cancellation path.

main.JarvisLive's real methods run against a stand-in object, with a slow
fake tool, so no session, model or Qt main window is involved.
"""
import asyncio
import os
import sys
import time
import types
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

_APP = None


# ── the TASKS view ─────────────────────────────────────────────────────────
@pytest.fixture
def view():
    from PyQt6.QtWidgets import QApplication
    global _APP
    _APP = QApplication.instance() or QApplication([])
    from hub_views import TasksView
    v = TasksView(); v.resize(640, 420); v.show()
    yield v
    v.close()


def _paint(v):
    v.repaint()
    _APP.processEvents()


def test_running_tasks_get_a_stop_pill_and_clicking_it_asks_to_stop(view):
    asked = []
    view.stop_requested.connect(asked.append)
    view._on_event("start", "screen_agent", "goal=fill the form", None, "call-1")
    _paint(view)
    pills = [k for _r, k in view._hits]
    assert pills == ["call-1"]
    rect = view._hits[0][0]

    from PyQt6.QtCore import QPointF
    class _E:                                             # just what mousePressEvent reads
        def button(self): from PyQt6.QtCore import Qt; return Qt.MouseButton.LeftButton
        def position(self): return QPointF(rect.center())
    view.mousePressEvent(_E())
    assert asked == ["call-1"] and view._rows[0]["stopping"]
    _paint(view)
    assert view._hits == []                               # no second click while stopping

    view._on_event("done", "screen_agent", "Stopped by you", False, "call-1")
    assert view._rows[0]["stopped"] and view._rows[0]["t1"] is not None


def test_stop_all_appears_with_two_running_and_finished_rows_have_no_pill(view):
    view._on_event("start", "web_search", "q=x", None, "a")
    view._on_event("start", "dev_agent", "goal=y", None, "b")
    view._on_event("start", "open_app", "", None, "c")
    view._on_event("done", "open_app", "Opened", True, "c")
    _paint(view)
    keys = [k for _r, k in view._hits]
    assert "*" in keys and set(keys) == {"*", "a", "b"}


def test_finishing_matches_by_id_not_name(view):
    view._on_event("start", "web_search", "", None, "first")
    view._on_event("start", "web_search", "", None, "second")
    view._on_event("done", "web_search", "ok", True, "first")
    rows = {r["id"]: r for r in view._rows}
    assert rows["first"]["t1"] is not None and rows["second"]["t1"] is None


# ── main: a stopped call answers the model and frees the loop ──────────────
def _jarvis():
    import main
    ui = types.SimpleNamespace(muted=False, finished=[], set_state=lambda s: None)
    ui.task_finished = lambda name, result, ok=True, call_id=None: ui.finished.append((name, result, ok, call_id))
    j = types.SimpleNamespace(_running_tools={}, _stopped_tools=set(), ui=ui, _vision_busy=False, _loop=None,
                              _journal_turns=[])

    async def slow_tool(fc):
        await asyncio.sleep(30)
    j._execute_tool = slow_tool
    for name in ("_run_stoppable", "stop_task", "_report_done"):
        setattr(j, name, types.MethodType(getattr(main.JarvisLive, name), j))
    return j


def test_stop_cancels_the_call_and_tells_the_model():
    j = _jarvis()
    fc = types.SimpleNamespace(id="c1", name="dev_agent", args={})

    async def go():
        j._loop = asyncio.get_running_loop()
        run = asyncio.ensure_future(j._run_stoppable(fc, "c1"))
        await asyncio.sleep(0.05)
        assert "c1" in j._running_tools
        assert j.stop_task("c1") == 1
        t0 = time.monotonic()
        fr = await asyncio.wait_for(run, 2)
        return fr, time.monotonic() - t0
    fr, waited = asyncio.run(go())
    assert waited < 1.0
    assert "pressed STOP" in fr.response["result"]
    assert j.ui.finished == [("dev_agent", "Stopped by you", False, "c1")]
    assert j._running_tools == {} and j._stopped_tools == set()


def test_a_session_teardown_is_not_mistaken_for_stop():
    j = _jarvis()
    fc = types.SimpleNamespace(id="c2", name="web_search", args={})

    async def go():
        j._loop = asyncio.get_running_loop()
        run = asyncio.ensure_future(j._run_stoppable(fc, "c2"))
        await asyncio.sleep(0.05)
        run.cancel()                                     # the receive loop itself going down
        with pytest.raises(asyncio.CancelledError):
            await run
    asyncio.run(go())
    assert j.ui.finished == [] and j._running_tools == {}


def test_a_normal_call_reports_done_once():
    import main
    j = _jarvis()

    async def quick(fc):
        return main.types.FunctionResponse(id=fc.id, name=fc.name, response={"result": "Opened Spotify."})
    j._execute_tool = quick
    fc = types.SimpleNamespace(id="c3", name="open_app", args={})
    fr = asyncio.run(j._run_stoppable(fc, "c3"))
    assert fr.response["result"] == "Opened Spotify."
    assert j.ui.finished == [("open_app", "Opened Spotify.", True, "c3")]
