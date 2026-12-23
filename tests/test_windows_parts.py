"""The parts of the Windows edition that are plain logic, checked anywhere."""
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.win import apps, notes, search, todo  # noqa: E402

APPS = [("Word", "w"), ("WordPad", "wp"), ("Google Chrome", "c"), ("Visual Studio Code", "v"),
        ("Visual Studio 2022", "vs"), ("Spotify", "s")]


@pytest.mark.parametrize("said,ident", [
    ("word", "w"), ("chrome", "c"), ("visual studio code", "v"), ("spotfy", "s"), ("Photoshop", None), ("", None)])
def test_the_program_that_was_meant(said, ident):
    hit = apps.match(said, APPS)
    assert (hit[1] if hit else None) == ident


def test_a_search_cannot_carry_sql():
    sql = search.statement("x' OR 1=1 --", [Path("C:/Users/O'Neil")], "pdf", 7, 5)
    assert "x OR 11 --" in sql and "O''Neil" in sql and "TOP 5" in sql and "'.pdf'" in sql


def test_notes_there_and_back(tmp_path, monkeypatch):
    monkeypatch.setattr(notes, "root", lambda: tmp_path)
    notes.create_note("Einkauf: Äpfel?", "Brot und Käse")
    assert "Käse" in notes.read_note("einkauf")
    assert "Einkauf" in notes.search_notes("käse") and "Einkauf" in notes.list_notes()


def test_a_note_title_stays_inside_the_folder(tmp_path, monkeypatch):
    (tmp_path / "in").mkdir()
    monkeypatch.setattr(notes, "root", lambda: tmp_path / "in")
    notes.create_note("..\\..\\evil/../x", "body")
    assert [p for p in tmp_path.rglob("*.md")] == list((tmp_path / "in").rglob("*.md"))


def test_reminders_there_and_back(tmp_path, monkeypatch):
    monkeypatch.setattr(todo, "STORE", tmp_path / "reminders.json")
    monkeypatch.setattr(todo, "_notify_at", lambda title, dt: "task")
    monkeypatch.setattr(todo, "_unschedule", lambda r: None)
    todo.reminders_add("Buy milk", "2099-01-02 09:00")
    todo.reminders_add("Call Sam", list_name="Work")
    assert "Buy milk" in todo.reminders_open() and "Call Sam" not in todo.reminders_open("Reminders")
    todo.reminders_complete("milk")
    assert "Buy milk" not in todo.reminders_open()


def test_a_damaged_list_is_kept(tmp_path, monkeypatch):
    monkeypatch.setattr(todo, "STORE", tmp_path / "reminders.json")
    todo.STORE.write_text("{broken", encoding="utf-8")
    assert todo._load() == [] and (tmp_path / "reminders.damaged.json").exists()


def test_the_live_view_sends_changes_only(monkeypatch):
    from actions import screen_agent, screen_processor
    from core import screen_share
    monkeypatch.setattr(screen_share, "EVERY_S", 0.01)
    pictures, sent = iter([1, 1, 1, 2, 2]), []
    monkeypatch.setattr(screen_processor, "watched_area", lambda: None)
    monkeypatch.setattr(screen_processor, "thumbnail", lambda area: next(pictures, 2))
    monkeypatch.setattr(screen_processor, "_capture_screen", lambda: (b"jpeg", "image/jpeg"))
    monkeypatch.setattr(screen_agent, "_moved", lambda a, b: float(a != b))
    share = screen_share.ScreenShare(sent.append).start()
    time.sleep(0.4)
    share.stop()
    assert len(sent) == 2


def test_the_live_view_sees_nothing_while_locked(monkeypatch):
    from core import screen_share
    monkeypatch.setattr(screen_share, "EVERY_S", 0.01)
    sent, over = [], threading.Event()
    share = screen_share.ScreenShare(sent.append, may_send=lambda: False, ended=lambda why: over.set(),
                                     minutes=0.2 / 60).start()
    assert over.wait(3) and not sent and not share.running


def test_wording_follows_the_machine(monkeypatch):
    import config
    monkeypatch.setattr(config, "is_windows", lambda: True)
    monkeypatch.setattr(config, "OWNER_CHECK", "Windows Hello")
    assert config.for_this_machine("Lock the Mac with Touch ID") == "Lock the PC with Windows Hello"
    assert config.for_this_machine("MacBook, machine") == "MacBook, machine"


def test_times_read_the_same_everywhere():
    from core.timefmt import strf
    assert strf(datetime(2026, 3, 4, 9, 5), "%-I:%M %p, %-d %B") == "9:05 AM, 4 March"
