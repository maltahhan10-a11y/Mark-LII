"""Letting phones in through the Windows firewall: only when asked, only what is needed."""
import ctypes
import subprocess
import sys
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from dashboard import server


def _windows(monkeypatch, exists=False, allowed=True):
    runs, asked = [], []
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(server, "_fw_asked", False)
    monkeypatch.setattr(subprocess, "run", lambda cmd, **k: runs.append(cmd) or types.SimpleNamespace(returncode=0 if exists else 1, stdout=""))
    shell = types.SimpleNamespace(ShellExecuteW=lambda *a: asked.append(a) or (42 if allowed else 5))
    monkeypatch.setattr(ctypes, "windll", types.SimpleNamespace(shell32=shell), raising=False)
    return runs, asked


def test_starting_jarvis_never_asks_for_administrator_rights(monkeypatch):
    runs, asked = _windows(monkeypatch)
    server._ensure_network_access(8000)
    assert not runs and not asked


def test_opening_the_phone_page_asks_once_for_one_narrow_rule(monkeypatch):
    runs, asked = _windows(monkeypatch)
    server.allow_phone(lambda _: None)
    server.allow_phone(lambda _: None)
    assert len(asked) == 1
    rule = asked[0][3]
    assert "localport=8000,8001" in rule and "remoteip=localsubnet" in rule and "program=" not in rule
    assert not any("NetConnectionProfile" in str(r) for r in runs)      # the network stays as the user set it


def test_a_rule_that_exists_is_left_alone_and_no_means_ask_next_time(monkeypatch):
    _, asked = _windows(monkeypatch, exists=True)
    server.allow_phone(lambda _: None)
    assert not asked
    _, asked = _windows(monkeypatch, allowed=False)
    server.allow_phone(lambda _: None)
    server.allow_phone(lambda _: None)
    assert len(asked) == 2
