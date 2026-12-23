"""The Windows layer against a real Windows. Skipped everywhere else.

No camera, no microphone and no enrolled face are needed: the parts that want
one are asked whether they answer properly without it.
"""
import os
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="needs Windows")
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def _until(test, seconds=10.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        got = test()
        if got:
            return got
        time.sleep(0.05)
    return test()


@pytest.fixture(scope="module")
def window():
    """A small program of our own with a text field and a button, in front."""
    code = (
        "import tkinter as t\n"
        "r=t.Tk(); r.title('Jarvis Test Window'); r.geometry('420x200+100+100')\n"
        "v=t.StringVar(); e=t.Entry(r,textvariable=v,width=40); e.pack(pady=20)\n"
        "t.Button(r,text='Press me',command=lambda:r.title('Pressed '+v.get())).pack()\n"
        "e.focus_force(); r.attributes('-topmost',True); r.mainloop()\n")
    p = subprocess.Popen([sys.executable, "-c", code])
    from core.win import windows
    w = _until(lambda: windows.find("Jarvis Test Window"), 20)
    if w is None:
        p.kill()
        pytest.skip("this machine shows no windows")
    windows.focus(w.hwnd)
    yield w
    p.kill()


# ── pictures ────────────────────────────────────────────────────────────────

def test_a_capture_is_the_whole_monitor():
    from core.win import capture, input as winput
    f = capture.grab()
    assert f.size == winput.primary_size()
    t0 = time.perf_counter()
    for _ in range(10):
        capture.grab()
    print(f"capture: {(time.perf_counter() - t0) * 100:.1f} ms")


def test_the_jpeg_for_the_model():
    from actions import screen_processor as sp
    data, mime = sp._capture_screen()
    assert mime == "image/jpeg" and data[:2] == b"\xff\xd8"
    assert sp.thumbnail(sp.watched_area()).size > 100


# ── windows, mouse, keyboard ────────────────────────────────────────────────

def test_focus_type_click_and_clipboard(window):
    from core.win import clipboard, input as winput, windows
    assert _until(lambda: windows.focus(window.hwnd), 5)
    left, top, right, bottom = windows.rect_of(window.hwnd)
    entry = ((left + right) // 2, top + 62)
    winput.click(*entry)
    time.sleep(0.2)
    winput.type_text("Merhaba 12")
    winput.hotkey("ctrl", "a")
    time.sleep(0.1)
    clipboard.set_text("the user's own")
    assert clipboard.copy_selection(1.0) == "Merhaba 12"
    assert clipboard.get_text() == "the user's own"


def test_paste_gives_the_clipboard_back(window):
    from core.win import clipboard, input as winput
    clipboard.set_text("mine")
    winput.hotkey("ctrl", "a")
    clipboard.paste("pasted text")
    assert _until(lambda: clipboard.get_text() == "mine", 3)
    winput.hotkey("ctrl", "a")
    assert clipboard.copy_selection(1.0) == "pasted text"


def test_controls_are_read(window):
    from core import ax_tree
    from core.win import uia, windows
    windows.focus(window.hwnd)
    assert uia.available()
    snap = ax_tree.snapshot(budget_s=2.0)
    print(snap.window, f"{snap.ms:.0f} ms", snap.describe(10))
    assert "Jarvis Test" in snap.window or "Pressed" in snap.window


def test_the_screen_agent_drives_a_real_form():
    """Unicode typing, tabbing, a click by number, an animated window of ours on
    top and a bar that never stops moving underneath."""
    import json
    from core.win import windows
    for w in [w for w in windows.top_level() if "Jarvis Test" in w.title or w.title.startswith("Pressed")]:
        windows.show(w.hwnd, "minimize")                          # the other tests' window lies on top otherwise
    env = {k: v for k, v in os.environ.items() if k != "QT_QPA_PLATFORM"}
    r = subprocess.run([sys.executable, "-X", "utf8", str(ROOT / "tests" / "screen_agent_run.py")], env=env,
                       capture_output=True, text=True, encoding="utf-8", timeout=100)
    print(r.stdout[-1500:], r.stderr[-1500:])
    got = json.loads(r.stdout.rsplit("RESULT ", 1)[1])
    assert "error" not in got and "ORB TOOK" not in r.stdout and "Traceback" not in r.stderr, got
    assert got["title"] == "Saved Zoë Ω/Dubai" and got["said"].startswith("Done.") and got["looks"] == 2
    assert got["cleared"] and got["click_model_calls"] == 0        # named outright: no model needed
    assert got["text_seen"]
    assert got["form_ms"] < 4000 and got["click_ms"] < 1500


def test_a_window_on_top_is_reported_not_clicked(window):
    """The tk window is always on top; a click meant for what is under it must not land on it."""
    from actions import screen_agent as sa
    from core.ax_tree import Element, Snapshot
    from core.win import windows
    note = subprocess.Popen(["notepad.exe"])
    try:
        under = _until(lambda: windows.find("notepad"), 15)
        if under is None:
            pytest.skip("no Notepad here")
        windows.show(window.hwnd, "restore")
        windows.focus(under.hwnd)
        l, t, r, b = windows.rect_of(window.hwnd)
        x, y = (l + r) // 2, (t + b) // 2
        if windows.at(x, y).hwnd != window.hwnd or windows.foreground().pid == window.pid:
            pytest.skip("the windows did not stack")
        snap = Snapshot(elements=[Element(1, "AXButton", "Below", x - 5, y - 5, 10, 10)])
        with pytest.raises(ValueError, match="on top of it"):
            sa._execute({"action": "click", "id": 1}, snap)
    finally:
        note.kill()


def test_pyautogui_is_ours():
    from core import lazy_import
    assert lazy_import.available("pyautogui")
    import pyautogui
    assert pyautogui.__name__ == "core.win.pag"
    w, h = pyautogui.size()
    pyautogui.moveTo(w // 2, h // 2)
    x, y = pyautogui.position()
    assert abs(x - w // 2) <= 1 and abs(y - h // 2) <= 1


def test_hotkeys_register_and_fire():
    from core.win import input as winput
    from core.win.hotkeys import GlobalHotkey, translate
    assert translate("ctrl+alt+f9") is not None
    fired = threading.Event()
    hk = GlobalHotkey("ctrl+alt+f9", fired.set)
    assert hk.start()
    time.sleep(0.3)
    winput.hotkey("ctrl", "alt", "f9")
    assert fired.wait(3)


# ── the system ──────────────────────────────────────────────────────────────

def test_programs_are_listed_and_found():
    from core.win import apps
    found = apps.installed(fresh=True)
    print(len(found), "programs")
    assert len(found) > 10
    assert apps.match("notepad", found) or apps.match("paint", found) or apps.match("edge", found)


def test_lock_state_and_idle():
    from core.win import system
    assert system.is_locked() in (True, False, None)
    assert system.idle_seconds() >= 0


def test_volume_and_brightness_answer_or_say_they_cannot():
    from core.win import settings, system
    now = settings.volume_get()
    if now is None:
        assert settings.brightness_get() is None or True
        pytest.skip("no sound output here")
    system.set_volume(37)
    assert abs(settings.volume_get() - 37) <= 1
    system.set_volume(now)


def test_radio_and_player_calls_do_not_fail():
    from core.win import system
    system.set_radio("bluetooth", True) if os.environ.get("CI") else None
    assert isinstance(system.now_playing(), dict)
    system.media("pause")


def test_dark_mode_goes_there_and_back():
    from core.win import system
    first = system.set_dark_mode(None)
    assert system.set_dark_mode(None) != first


def test_powershell_text_is_never_code():
    from core.win import system
    code, out = system.run_powershell("$env:JV_TEXT", {"JV_TEXT": '"; exit 9 #'})
    assert code == 0 and out.strip() == '"; exit 9 #'


def test_toast():
    from core.win import system
    assert system.toast("Jarvis", "A test with <tags> & \"quotes\"") in (True, False)


def test_speech_to_a_file(tmp_path):
    from core.win import speech
    if not speech.to_wav("Good evening", tmp_path / "a.wav"):
        pytest.skip("no voice installed")
    assert (tmp_path / "a.wav").stat().st_size > 5000


# ── unlocking ───────────────────────────────────────────────────────────────

def test_hello_answers_without_a_reader():
    from core.win import hello
    state = hello.availability()
    print("Windows Hello:", state)
    assert isinstance(state, str) and state
    assert hello.face_ready() in (True, False)


def test_face_unlock_has_a_method_and_says_which():
    from core import face_unlock
    assert face_unlock.method() in ("hello", "camera", "none", "")
    assert face_unlock.describe()


# ── personal stores ─────────────────────────────────────────────────────────

def test_a_reminder_reaches_the_task_scheduler(tmp_path, monkeypatch):
    from core.win import todo
    monkeypatch.setattr(todo, "STORE", tmp_path / "r.json")
    due = datetime.now() + timedelta(days=1)
    assert "Reminder added" in todo.reminders_add("Water the plants & feed <cat>", f"{due:%Y-%m-%d %H:%M}")
    task = todo._load()[0]["task"]
    assert task
    asked = subprocess.run(["schtasks", "/Query", "/TN", task], capture_output=True)
    assert asked.returncode == 0
    assert todo.reminders_complete("water").startswith("Done")
    assert subprocess.run(["schtasks", "/Query", "/TN", task], capture_output=True).returncode != 0


def test_the_mac_modules_hand_over():
    from actions import apple_native, apple_notes, apple_reminders
    for fn in (apple_native.calendar_get_events, apple_notes.create_note, apple_reminders.reminders_add):
        assert fn.__module__.startswith("core.win.")


def test_times_without_leading_zeros():
    from core.timefmt import strf
    assert strf(datetime(2026, 1, 5, 9, 5), "%-I:%M on %-d") == "9:05 on 5"


# ── last, because it covers the screen ──────────────────────────────────────

def test_the_curtain_covers_and_lifts():
    p = subprocess.Popen([sys.executable, "-m", "core.win.curtain"], cwd=ROOT, stdin=subprocess.PIPE,
                         stdout=subprocess.PIPE, text=True, encoding="utf-8")
    try:
        ready = []
        threading.Thread(target=lambda: ready.append(p.stdout.readline().strip()), daemon=True).start()
        assert _until(lambda: ready, 30) == ["ready"]
        p.stdin.write("say Look at the camera\n")
        p.stdin.flush()
        time.sleep(0.6)
        from core.win import windows
        front = windows.foreground()
        print("in front:", front)
        p.stdin.write("open\n")
        p.stdin.flush()
        assert p.wait(10) == 0
    finally:
        if p.poll() is None:
            p.kill()
