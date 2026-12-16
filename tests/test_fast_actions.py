"""Direct actions: names, dates and the native services' wire. Opens nothing."""
import socket
import threading
from datetime import date, datetime

import pytest

from core import native
from core.fast import apps, when

T = date(2026, 12, 16)                                # a Wednesday


@pytest.fixture
def installed(monkeypatch):
    have = {n.lower(): f"/Applications/{n}.app" for n in ("Notes", "WhatsApp", "Visual Studio Code", "Calendar")}
    monkeypatch.setattr(apps, "installed", lambda refresh=False: have)


@pytest.mark.parametrize("said,app", [("no its", "Notes"), ("whats app", "WhatsApp"), ("vs code", "Visual Studio Code"),
                                      ("my calender app", "Calendar"), ("blah blah", None), ("", None)])
def test_misheard_app_names(installed, said, app):
    hit = apps.find(said)
    assert (hit[0] if hit else None) == app


@pytest.mark.parametrize("said,want", [("next thursday", date(2026, 12, 24)), ("thursday", date(2026, 12, 17)),
                                       ("10 january", date(2027, 1, 10)), ("tomorrow", date(2026, 12, 17)),
                                       ("31 february", None), ("whenever", None)])
def test_days(said, want):
    assert when.day(said, T) == want


def test_return_day_follows_the_first():
    assert when.day("sunday", T, after=date(2026, 12, 24)) == date(2026, 12, 27)


def test_clock_and_lengths():
    assert when.clock("at 6", datetime(2026, 12, 16, 14)) == (18, 0)
    assert when.clock("7:30 pm") == (19, 30)
    assert when.seconds("half an hour") == 1800
    assert when.seconds("an hour and a half") == 5400
    assert when.seconds("soon") is None


def test_open_url_refuses_other_schemes():
    with pytest.raises(ValueError):
        apps.open_url("file:///etc/passwd")


def test_wire_round_trip():
    a, b = socket.socketpair()
    t = threading.Thread(target=native._send, args=(a, {"op": "hear"}, b"\x01\x02"))
    t.start()
    head, body = native._receive(b)
    t.join(); a.close(); b.close()
    assert head["op"] == "hear" and body == b"\x01\x02"


def test_missing_helper_is_reported_not_raised_raw(monkeypatch, tmp_path):
    monkeypatch.setattr(native, "BINARY", tmp_path / "none")
    monkeypatch.setattr(native, "RUN", tmp_path)
    with pytest.raises(native.Unavailable):
        native.Part("ears").ask("health")
