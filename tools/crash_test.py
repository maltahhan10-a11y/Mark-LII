"""Try to break the hub: open, switch, close, pop out, put to sleep and click everything, many times over.

    venv/bin/python tools/crash_test.py [--rounds 3] [--no-click] [--native] [--only content,remote] [--json out.json]

Nothing real can be touched. The project's code is copied to a temporary folder with made-up settings, and the
copy runs inside macOS's own sandbox: no network, no Apple Events, no other programs, and no writing outside
that folder. Elsewhere there is no such sandbox, so sockets and other programs are refused inside Python. Clicks are Qt's, sent to JARVIS's own widgets, never to the screen.

--native uses real windows at 1% opacity so the WebGL pages (reactor, globe, Sketch Lab) are in the test too.
Without it the pages are left out and Qt draws off screen, which is what the test suite runs.

Ends with 0 when nothing went wrong, 1 when a panel raised an error, and the signal's number when the app died.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
COPY = ("actions", "assets", "brain", "core", "dashboard", "memory", "orb3d", "plugins", "skills", "tests", "tools")
SKIP = shutil.ignore_patterns("__pycache__", "node_modules", "models", "*.gguf", "*.safetensors", "*.db", "*.db-*", "long_term.json", "journal.json", "journal", "*.mlmodelc")
FAKE = {"gemini_api_key": "made-up", "os_system": "mac", "assistant_name": "JARVIS", "owner_name": "Test", "hud_style": "exploded", "graphics_mode": "auto",
        "local_only": False, "guardian_enabled": False, "ui_theme": "carbon"}
PROFILE = """(version 1)(allow default)
(deny network*)(allow network* (local unix-socket))(allow network* (remote unix-socket))
(deny appleevent-send)
(deny process-exec)(allow process-exec (literal "{python}")(subpath "{base}")){web}
(deny file-write*)(allow file-write* (subpath "{tmp}")(subpath "/private/var/folders")(subpath "/dev"))"""


def _copy(to: Path) -> Path:
    app = to / "app"
    app.mkdir()
    for f in ROOT.glob("*.py"):
        shutil.copy(f, app)
    for d in COPY:
        if (ROOT / d).is_dir() and d != "brain":
            shutil.copytree(ROOT / d, app / d, ignore=SKIP)
    (app / "config" / "cache").mkdir(parents=True)
    (app / "config" / "api_keys.json").write_text(json.dumps(FAKE))
    for f in ("__init__.py", "agents.json", "api_keys.example.json", "mcp_servers.example.json"):
        if (ROOT / "config" / f).exists():
            shutil.copy(ROOT / "config" / f, app / "config")
    (app / "config" / "cache" / "results.json").write_text(json.dumps([["Morning brief", "# Today\n**Two things.** See [the page](https://example.com).\n- one\n- two\n```\ncode\n```", time.time() - 90000],
                                                                       ["News", "", time.time()], ["<b>odd</b> & title", "1 < 2 && 3 > 2\n\n| a | b |", time.time()]]))
    return app


def launch(argv: list[str], native: bool, keep_json: str = "") -> int:
    tmp = Path(tempfile.mkdtemp(prefix="jarvis-crash-")).resolve()
    try:
        app = _copy(tmp)
        home = tmp / "home"
        (home / "Library" / "Logs").mkdir(parents=True)
        web = ""
        if native:
            import PyQt6
            web = f'(allow process-exec (subpath "{Path(PyQt6.__file__).resolve().parent}"))'
        env = {**os.environ, "HOME": str(home), "USERPROFILE": str(home), "LOCALAPPDATA": str(home), "APPDATA": str(home), "CFFIXED_USER_HOME": str(home), "JARVIS_CRASH_CHILD": "1", "MARKLII_NO_LOCAL": "1", "PYTHONPATH": str(app), "PYTHONDONTWRITEBYTECODE": "1",
               "PYTHONFAULTHANDLER": "1", "QTWEBENGINE_DISABLE_SANDBOX": "1"}
        out = tmp / "report.json"
        cmd = [sys.executable, str(app / "tools" / "crash_test.py"), *argv, "--json", str(out)]
        if sys.platform == "darwin":
            cmd = ["/usr/bin/sandbox-exec", "-p", PROFILE.format(tmp=tmp, web=web, python=sys.executable, base=Path(sys.base_prefix).resolve()), *cmd]
        code = subprocess.run(cmd, cwd=app, env=env).returncode
        if keep_json and out.exists():
            shutil.copy(out, keep_json)
        return code
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ── inside the sandbox ──────────────────────────────────────────────────────
class Trouble:
    def __init__(self):
        self.found: list[dict] = []
        self.step = "starting"

    def take(self, text: str) -> None:
        self.found.append({"during": self.step, "what": text})


def _quiet(trouble) -> None:
    """Everything that would wait for a person, end the program or start another one."""
    from PyQt6.QtWidgets import QDialog, QFileDialog, QMenu, QMessageBox
    import subprocess as sp

    def no_program(*a, **_k):
        if a and isinstance(a[0], (list, tuple)) and a[0] and str(a[0][0]).endswith("open"):      # "Show in Finder"
            return sp.CompletedProcess(a[0], 0, b"", b"")
        raise FileNotFoundError(2, "no other programs in the crash test", str(a[0] if a else ""))
    if sys.platform != "darwin":
        import socket

        import asyncio  # noqa: F401  (on Windows it builds on the real Popen, replaced below)
        real = socket.socket.connect

        def no_network(*_a, **_k):
            raise OSError("no network in the crash test")

        def connect(self, to):                            # asyncio talks to itself over 127.0.0.1 on Windows
            return real(self, to) if isinstance(to, tuple) and to[0] in ("127.0.0.1", "::1") else no_network()
        socket.socket.connect = connect
        socket.getaddrinfo = no_network
    sp.Popen = sp.run = sp.call = sp.check_output = sp.check_call = no_program
    os.system = lambda *_a: 1
    os.startfile = lambda *_a, **_k: None
    QDialog.exec = lambda self, *a: 0
    QMenu.exec = lambda self, *a: None
    QMenu.popup = lambda self, *a: None
    for n in ("getOpenFileName", "getSaveFileName"):
        setattr(QFileDialog, n, staticmethod(lambda *a, **k: ("", "")))
    QFileDialog.getExistingDirectory = staticmethod(lambda *a, **k: "")
    QFileDialog.getOpenFileNames = staticmethod(lambda *a, **k: ([], ""))
    for n in ("question", "information", "warning", "critical"):
        setattr(QMessageBox, n, staticmethod(lambda *a, **k: QMessageBox.StandardButton.No))

    class MP:                                             # what tests/_no_real_input.py needs of pytest's monkeypatch
        setattr = staticmethod(lambda o, n, v: setattr(o, n, v))
    from tests import _no_real_input
    _no_real_input.install(MP)


def _clickable(page):
    from PyQt6.QtWidgets import QAbstractButton, QLineEdit, QListWidget, QPlainTextEdit, QTextEdit
    for w in page.findChildren(QAbstractButton):
        yield "button", w
    for w in page.findChildren(QListWidget):
        yield "list", w
    for w in (*page.findChildren(QLineEdit), *page.findChildren(QPlainTextEdit), *page.findChildren(QTextEdit)):
        yield "text", w


def _press(page, trouble, say, pump, quick) -> int:
    from PyQt6 import sip
    from PyQt6.QtCore import QPoint, Qt
    from PyQt6.QtTest import QTest
    n = 0
    for kind, w in list(_clickable(page)):
        try:
            if sip.isdeleted(w) or not w.isVisibleTo(page) or not w.isEnabled():
                continue
            name = (getattr(w, "text", lambda: "")() or w.toolTip() or type(w).__name__) if kind == "button" else type(w).__name__
            if "quit" in str(name).lower():
                continue
            trouble.step = f"{say}: {kind} “{str(name).strip()[:40]}”"
            if kind == "button":
                QTest.mouseClick(w, Qt.MouseButton.LeftButton, pos=w.rect().center())
            elif kind == "list":
                for i in (*range(min(6, w.count())), -1, 0):
                    w.setCurrentRow(i)
            elif hasattr(w, "isReadOnly") and not w.isReadOnly():
                QTest.keyClicks(w, "a(")
                if not sip.isdeleted(w):
                    w.clear()
            n += 1
        except RuntimeError as exc:                        # gone because an earlier click closed it
            if "deleted" not in str(exc):
                raise
        pump(quick)
    if not sip.isdeleted(page):                            # panels that paint their own controls: a click on a grid of places
        trouble.step = f"{say}: clicks all over"
        for gx in range(1, 8):
            for gy in range(1, 8):
                if sip.isdeleted(page):
                    return n
                at = QPoint(page.width() * gx // 8, page.height() * gy // 8)
                child = page.childAt(at)
                w = child or page
                if isinstance(w, __import__("PyQt6.QtWidgets", fromlist=["x"]).QAbstractButton):
                    continue
                QTest.mouseMove(w, w.mapFrom(page, at) if child else at)
                QTest.mouseClick(w, Qt.MouseButton.LeftButton, pos=w.mapFrom(page, at) if child else at)
        pump(quick)
    return n


def _page(win, key: str):
    """What opening that section put in front: its own page, or the card laid over the hub."""
    if hasattr(win, "panels"):
        return win.panels.widget(key)
    import ui
    over = [w for w in win.centralWidget().findChildren(ui.QWidget)
            if isinstance(w, (ui.MemoryOverlay, ui.PluginManagerOverlay, ui.AudioDeviceOverlay, ui.CustomizeOverlay, ui.RemoteKeyOverlay)) and w.isVisible()]
    if key == "controls":
        return win._quick_drawer
    return over[-1] if over else win._hud_cam_stack.currentWidget()


def child(a) -> int:
    import faulthandler
    faulthandler.enable()
    sys.path.insert(0, str(ROOT))
    sys.path.insert(0, str(ROOT / "tools"))
    sys.argv = ["jarvis-crash-test"]
    import ui_shots
    trouble = Trouble()
    print("building the hub", flush=True)
    qapp, ui, win = ui_shots.build(a.native)
    from core import crash_guard
    crash_guard.catch()
    crash_guard.on_error = trouble.take
    _quiet(trouble)
    from PyQt6.QtCore import QTimer
    from PyQt6.QtWidgets import QApplication

    def dismiss():                                        # a colour picker and the like: shut it and go on
        m = QApplication.activeModalWidget()
        if m is not None:
            m.close()
    closer = QTimer(); closer.timeout.connect(dismiss); closer.start(40)
    end = []
    ui.os._exit = lambda code=0: end.append(code)         # "Quit" must not end the test
    qapp.quit = lambda: None
    pump = lambda s: ui_shots.pump(qapp, s)               # noqa: E731
    win._holo_fullscreen = lambda on: None
    win._toggle_fullscreen = lambda: None
    if not a.native:
        for mod, cls, m in (("hub_globe", "GlobeView", "_ensure_web"), ("hub_sketch", "SketchView", "_ensure_web")):
            setattr(getattr(__import__(mod), cls), m, lambda self: setattr(self, "_web", False))
    win.resize(1280, 800); win.show(); pump(.5)
    win.get_plugins = lambda: [{"name": f"plugin {i}", "valid": i % 5 > 0, "enabled": i % 2 == 0, "description": "x " * 90, "error": "broken on purpose", "file": "x.py"} for i in range(12)]
    keys = [k for k in win.section_names() if not a.only or k in a.only.split(",")]
    long = a.settle if a.native else .03
    clicks = 0
    for r in range(a.rounds):
        for k in keys:                                     # open each, click around, leave it open
            trouble.step = f"round {r + 1}: opening {k}"; print(trouble.step, flush=True)
            win._open_section(k); pump(long)
            w = _page(win, k)
            if w is not None and not a.no_click and r < 2:
                clicks += _press(w, trouble, f"round {r + 1}: {k}", pump, .005)
        trouble.step = f"round {r + 1}: results arriving"
        for i in range(25):
            win._show_content(f"RESULT {i}", "**bold** `x` <b>&</b>\n- a\n1. b\n" * i)
        pump(long)
        for k in keys * 2:                                 # flick through them faster than they can settle
            trouble.step = f"round {r + 1}: switching to {k}"
            win._open_section(k); pump(.004)
        for k in keys if hasattr(win, "panels") else ():
            if k != "overview":
                trouble.step = f"round {r + 1}: popping out {k}"
                win._open_section(k); win.panels.pop_out(k); pump(.01)
                trouble.step = f"round {r + 1}: docking {k}"
                win.panels.dock(k); pump(.004)
                win.panels.pop_out(k)
                trouble.step = f"round {r + 1}: closing the window of {k}"
                w = win.panels._windows.get(k)
                if w is not None:
                    w.close()
                pump(.004)
        trouble.step = f"round {r + 1}: everything asleep"
        for k in keys:
            win._open_section(k)
        win._apply_hub("hide"); pump(.02)
        if hasattr(win, "panels"):
            win.panels._doze(time.monotonic() + 9999)
        pump(.05)
        win._apply_hub("show", "content"); pump(long)
        trouble.step = f"round {r + 1}: themes"
        if hasattr(win, "panels"):
            import hub_theme as T
            for t in T.THEMES:
                T.set_look(theme=t); pump(.004)
            for s in (.9, 1.3, 1.0):
                T.set_look(scale=s); pump(.004)
            trouble.step = f"round {r + 1}: closing every tab"
            for t in list(win.panels.tabs()):
                win.panels.close(t["key"]); pump(.004)
        else:
            for m in ("light", "dark", "light", "dark"):
                win.set_theme(m, save=False); pump(.02)
        for size in ((640, 420), (1900, 1100), (1280, 800)):
            win.resize(*size); pump(.01)
        # A message from the phone after its page was closed: what took JARVIS down on 17 December.
        trouble.step = f"round {r + 1}: phone message after the Phone page closed"
        _late_message(win, pump)
        import gc
        gc.collect(); pump(.05)
    pump(.3)
    report = {"rounds": a.rounds, "panels": len(keys), "clicks": clicks, "trouble": trouble.found, "caught": [dict(e) for e in crash_guard.errors]}
    if a.json:
        Path(a.json).write_text(json.dumps(report, indent=1, default=str))
    print(f"{len(keys)} panels, {a.rounds} rounds, {clicks} clicks, {len(trouble.found)} problems", flush=True)
    for t in trouble.found:
        print(" -", t["during"], "->", t["what"], flush=True)
    sys.stdout.flush()
    os.__dict__["_exit_real"](1 if trouble.found else 0)


def _late_message(win, pump) -> None:
    import gc
    import threading
    from types import SimpleNamespace as NS
    from core import remote
    from core.remote import desk as desk_mod
    d = desk_mod.Desk(NS(live=None, declarations=lambda: []), log=lambda t: None)
    real, remote.get = remote.get, lambda: d
    try:
        win._open_section("remote"); pump(.02)
        win.panels.close("remote") if hasattr(win, "panels") else win._close_section_overlays(); pump(.02); gc.collect()
        ts = [threading.Thread(target=d.changed) for _ in range(8)]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
        pump(.02)
    finally:
        remote.get = real


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--rounds", type=int, default=3)
    ap.add_argument("--no-click", action="store_true")
    ap.add_argument("--native", action="store_true")
    ap.add_argument("--only", default="")
    ap.add_argument("--settle", type=float, default=1.2, help="seconds a web page gets to load (--native)")
    ap.add_argument("--json", default="")
    a = ap.parse_args()
    if os.environ.get("JARVIS_CRASH_CHILD"):
        os.__dict__["_exit_real"] = os._exit
        return child(a)
    argv = [x for x in sys.argv[1:]]
    if "--json" in argv:
        i = argv.index("--json"); del argv[i:i + 2]
    return launch(argv, a.native, a.json)


if __name__ == "__main__":
    raise SystemExit(main())
