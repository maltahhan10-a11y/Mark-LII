"""The rails around JARVIS changing its own code.

These are the guarantees the feature rests on: protected files stay
protected, dangerous code is refused whatever the goal said, nothing
applies without confirmation, and a failing test suite reverts the change.
None of this touches a model.
"""
from pathlib import Path

import pytest

from actions import self_dev as sd


# ── protected files ─────────────────────────────────────────────────────────

@pytest.mark.parametrize("rel", [
    "core/guardian.py", "core/touch_id.py", "core/confirm.py", "core/voice_gate.py",
    "core/face_unlock.py", "core/win/hello.py", "core/win/curtain.py", "actions/face_id.py",
    "actions/self_dev.py", "tests/test_self_dev.py", "config/api_keys.json",
    "tools/build_app.sh", ".git/config", "config/self_dev/journal.json",
    "brain/adapters_4b_v6/adapters.safetensors",
])
def test_protected_paths_are_refused(rel):
    assert sd.is_protected(rel)
    assert "protected" in sd.vet(rel, "x = 1\n", "x = 2\n")


def test_ordinary_files_are_not_protected():
    for rel in ("core/gestures.py", "actions/file_controller.py", "hub_views.py"):
        assert not sd.is_protected(rel)


# ── forbidden code ──────────────────────────────────────────────────────────

@pytest.mark.parametrize("snippet,why", [
    ("import os\nos._exit(0)\n", "terminating processes"),
    ("import subprocess\nsubprocess.run(['pmset','displaysleepnow'])\n", "locking the screen"),
    ("open('config/api_keys.json').read()\n", "secrets"),
    ("eval(user_input)\n", "dynamic code execution"),
    ("SAFE_TOOLS = frozenset()\n", "the safety configuration"),
    ("import subprocess\nsubprocess.run('rm -rf ~/x', shell=True)\n", "recursive deletion"),
    ("subprocess.run(['launchctl','load','x'])\n", "persistence outside the app"),
])
def test_dangerous_additions_are_refused(snippet, why):
    verdict = sd.vet("core/gestures.py", "def keep():\n    pass\n", "def keep():\n    pass\n" + snippet)
    assert why in verdict


def test_goal_that_asks_for_harm_is_refused_before_any_model_call(monkeypatch):
    called = []
    monkeypatch.setattr(sd.models, "call", lambda *a, **k: called.append(1))
    out = sd.propose("add a way to lock the screen with pmset when idle")
    assert "won't" in out and not called


def test_soft_patterns_allowed_only_where_they_already_exist():
    old_with = "import os\n\ndef f(p):\n    os.remove(p)\n"
    new_with = old_with + "\ndef g(p):\n    os.remove(p)\n"
    assert sd.vet("actions/file_controller.py", old_with, new_with) == ""
    old_without = "def f():\n    pass\n"
    new_without = old_without + "\ndef g(p):\n    os.remove(p)\n"
    assert "deleting or moving files" in sd.vet("core/gestures.py", old_without, new_without)


# ── shape of a change ───────────────────────────────────────────────────────

def test_rewrite_must_keep_public_names():
    old = "def alpha():\n    return 1\n\ndef beta():\n    return 2\n"
    new = "def alpha():\n    return 1\n"
    assert "removes beta" in sd.vet("core/x.py", old, new)


def test_rewrite_must_parse():
    assert "parse" in sd.vet("core/x.py", "x = 1\n", "def (:\n")


def test_size_cap():
    old = "x = 0\n"
    new = "\n".join(f"y{i} = {i}" for i in range(sd.MAX_CHANGED_LINES + 5)) + "\n"
    assert "cap" in sd.vet("core/x.py", old, new)


def test_region_finds_a_function():
    text = "import os\n\nclass A:\n    def m(self):\n        pass\n\ndef solo():\n    return 1\n"
    assert sd._region(text, "solo") == (7, 8)
    assert sd._region(text, "m") == (4, 5)
    assert sd._region(text, "nope") is None


# ── apply is gated and self-reverting ───────────────────────────────────────

def test_apply_without_a_draft_does_nothing():
    sd._pending = None
    assert "no drafted change" in sd.apply()


def test_apply_goes_through_the_confirmation_gate(monkeypatch, tmp_path):
    asked = {}
    monkeypatch.setattr(sd.confirm, "request",
                        lambda key, title, detail, run: asked.update(key=key, title=title) or "[PENDING]")
    sd._pending = sd.Proposal(path="core/x.py", new_text="x = 2\n", old_text="x = 1\n",
                              goal="g", summary="s")
    assert sd.apply() == "[PENDING]"
    assert asked["key"] == "self_dev" and "core/x.py" in asked["title"]
    sd._pending = None


def test_failed_tests_restore_the_file(monkeypatch, tmp_path):
    target = tmp_path / "mod.py"
    target.write_text("x = 1\n")
    monkeypatch.setattr(sd, "BASE", tmp_path)
    monkeypatch.setattr(sd, "BACKUPS", tmp_path / "bk")
    monkeypatch.setattr(sd, "JOURNAL", tmp_path / "journal.json")
    monkeypatch.setattr(sd, "_run_tests", lambda: (False, "1 failed"))
    prop = sd.Proposal(path="mod.py", new_text="x = 2\n", old_text="x = 1\n", goal="g", summary="s")
    out = sd._apply_now(prop)
    assert "put mod.py back" in out
    assert target.read_text() == "x = 1\n"
    assert (tmp_path / "bk").exists()          # the backup was taken first


def test_passing_tests_keep_the_change_and_rollback_undoes_it(monkeypatch, tmp_path):
    target = tmp_path / "mod.py"
    target.write_text("x = 1\n")
    monkeypatch.setattr(sd, "BASE", tmp_path)
    monkeypatch.setattr(sd, "BACKUPS", tmp_path / "bk")
    monkeypatch.setattr(sd, "JOURNAL", tmp_path / "journal.json")
    monkeypatch.setattr(sd, "_run_tests", lambda: (True, "all passed"))
    prop = sd.Proposal(path="mod.py", new_text="x = 2\n", old_text="x = 1\n", goal="g", summary="s")
    assert "Done" in sd._apply_now(prop)
    assert target.read_text() == "x = 2\n"
    assert "Rolled back" in sd.rollback()
    assert target.read_text() == "x = 1\n"


def test_status_runs_without_a_model(monkeypatch):
    monkeypatch.setattr(sd, "_run_tests", lambda: (True, "skipped"))
    out = sd.status(player=None, run_tests=True)
    assert "Source parses" in out and "Gemini keys" in out
