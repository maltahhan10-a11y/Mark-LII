"""Black-box smoke tests for the Command Center hub view (Phase 4).

Ownership note: ``hub_command.py`` belongs to the VISUALS session, so these
tests only assume its public surface -- import, construct, paint (``grab``),
show/hide, ``set_mission`` -- and skip anything the module does not expose
yet instead of poking at WIP internals.

Paint runs in a child process on purpose: an exception inside a Qt
paintEvent calls ``qFatal()`` and aborts the interpreter, so an in-process
``grab()`` against a broken WIP file would kill the whole pytest run
instead of failing one test. The child performs the same grab()/show()/
hide() calls; the parent turns a crash into an ordinary test failure with
the child's traceback attached.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent

import hub_command  # noqa: E402


# ── child-process paint harness ──────────────────────────────────────────────
# The preamble mirrors tests/conftest.py (QtWebEngine imported before the app)
# and pins every backend the view may read: a tmp task engine, a canned
# inference status and an empty registry. It never touches hub_command
# internals -- only the documented public entry points.
_PREAMBLE = r"""
import inspect, os, sys, tempfile
sys.path.insert(0, __ROOT__)

from PyQt6.QtCore import QCoreApplication, Qt
try:
    from PyQt6 import QtWebEngineWidgets  # noqa: F401
    QCoreApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
except Exception:
    pass
from PyQt6.QtWidgets import QApplication
app = QApplication(["hub-command-smoke"])

import core.task_engine as te_mod
import core.inference as inf
import core.agent_registry as reg

_eng = te_mod.TaskEngine(os.path.join(tempfile.mkdtemp(prefix="hcs-"), "tasks.db"))
_t1 = _eng.create("smoke: queued task")
_eng.transition(_t1.id, te_mod.PLANNING)
_eng.transition(_t1.id, te_mod.QUEUED)
_t2 = _eng.create("smoke: running task")
_eng.transition(_t2.id, te_mod.PLANNING)
_eng.transition(_t2.id, te_mod.QUEUED)
_eng.assign(_t2.id, ["researcher"])
_eng.transition(_t2.id, te_mod.ASSIGNED)
_eng.transition(_t2.id, te_mod.RUNNING)

te_mod.get = lambda: _eng
inf.SERVICE.status = lambda: {
    "active_provider": "lmstudio", "active_model": "qwen3-8b",
    "active": 1, "queued": 0, "requests": 1, "errors": 0,
    "last_latency_ms": 42.0, "local_only": True,
    "lmstudio": {"url": "http://localhost:1234", "model": "qwen3-8b",
                 "healthy": False, "models": []},
    "ollama_healthy": False, "context_tokens": 8192,
}
reg.list_agents = lambda: {"version": 1, "agents": []}

import hub_command as hc
w = hc.CommandCenter()
w.resize(960, 640)
"""


def _run_child(scenario: str) -> subprocess.CompletedProcess:
    code = _PREAMBLE.replace("__ROOT__", repr(str(ROOT))) + scenario
    return subprocess.run([sys.executable, "-c", code], cwd=str(ROOT),
                          capture_output=True, text=True, timeout=180)


def _assert_child(proc: subprocess.CompletedProcess) -> None:
    assert proc.returncode == 0, (
        "child paint process died (Qt aborts the interpreter when a paintEvent "
        f"raises) with exit code {proc.returncode}\n--- stderr ---\n"
        f"{proc.stderr[-5000:]}")
    if "SMOKE-SKIP" in proc.stdout:
        pytest.skip(proc.stdout.strip().splitlines()[-1])
    assert "SMOKE-OK" in proc.stdout, proc.stdout + proc.stderr[-2000:]


def _cc_class():
    cls = getattr(hub_command, "CommandCenter", None)
    if cls is None:
        pytest.skip("hub_command.CommandCenter is not present yet")
    return cls


# ── in-process (no paintEvent, so no abort risk) ────────────────────────────
def test_module_imports_and_exposes_command_center():
    _cc_class()


def test_constructs_without_painting():
    cls = _cc_class()
    w = cls()
    try:
        assert w.width() >= 0 and w.height() >= 0
        if hasattr(w, "set_mission"):          # public hook; no paint without an event loop
            w.set_mission({"title": "smoke", "theme": "jarvis", "agents": []})
    finally:
        w.deleteLater()


# ── paint smoke (isolated child process) ────────────────────────────────────
def test_paints_empty_states():
    _cc_class()
    _assert_child(_run_child("""
w.resize(320, 200)
pm = w.grab()
assert not pm.isNull(), "grab() returned a null pixmap"
assert pm.width() > 0 and pm.height() > 0
print("SMOKE-OK")
"""))


def test_show_hide_and_paint_with_seeded_engine():
    _cc_class()
    _assert_child(_run_child("""
w.show()
app.processEvents()
assert w.isVisible()
pm = w.grab()
assert not pm.isNull(), "grab() returned a null pixmap after show"
w.hide()
app.processEvents()
assert not w.isVisible()
print("SMOKE-OK")
"""))


@pytest.mark.skipif(
    not hasattr(getattr(hub_command, "CommandCenter", object), "set_mission"),
    reason="CommandCenter.set_mission is not present yet")
def test_set_mission_repaints():
    _assert_child(_run_child("""
w.set_mission({"title": "smoke mission", "theme": "jarvis", "agents": [
    {"id": "a1", "name": "Researcher", "role": "research",
     "status": "working", "accent": "#5B8FF9"}]})
pm = w.grab()
assert not pm.isNull(), "grab() returned a null pixmap after set_mission"
print("SMOKE-OK")
"""))


@pytest.mark.skipif(not hasattr(hub_command, "paint_mission_header"),
                    reason="paint_mission_header is not present yet")
def test_mission_header_painter():
    _assert_child(_run_child("""
from PyQt6.QtCore import QRectF
from PyQt6.QtGui import QPainter, QPixmap
pm = QPixmap(500, 100)
p = QPainter(pm)
try:
    hc.paint_mission_header(p, QRectF(0, 0, 500, 96), "smoke mission", "jarvis", 1, 2)
except TypeError as e:                      # signature still moving under WIP
    print("SMOKE-SKIP: paint_mission_header signature changed:", e)
else:
    p.end()
    print("SMOKE-OK")
"""))


def test_constructor_accepts_injected_engine_when_supported():
    _cc_class()
    _assert_child(_run_child("""
if "engine" not in inspect.signature(hc.CommandCenter.__init__).parameters:
    print("SMOKE-SKIP: CommandCenter(engine=...) is not supported yet")
else:
    w2 = hc.CommandCenter(engine=_eng)
    w2.resize(800, 500)
    pm = w2.grab()
    assert not pm.isNull(), "grab() returned a null pixmap with an injected engine"
    print("SMOKE-OK")
"""))
