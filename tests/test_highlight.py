"""Highlight-to-ask: hotkey parsing, the prompt, the voice tool, the bubble flow.

No real keyboard, pasteboard or model: the selection reader and the model
call are stubbed, and the bubble runs offscreen.
"""
import os
import sys
import types
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core import hotkey
from hub_ask import ACTIONS, build_prompt
from actions import highlight as hl


def test_hotkey_parse():
    assert hotkey.parse("alt+space") == (49, frozenset({"Alternate"}))
    assert hotkey.parse("Cmd+Shift+J") == (38, frozenset({"Command", "Shift"}))
    assert hotkey.parse("option-space") == (49, frozenset({"Alternate"}))
    assert hotkey.parse("hyper+space") is None          # unknown modifier
    assert hotkey.parse("alt+") is None
    assert hotkey.parse("") is None


def test_prompt_carries_text_app_and_instruction():
    p = build_prompt("E = mc^2", "Safari", "what is c?")
    assert "E = mc^2" in p and "Safari" in p and "what is c?" in p
    assert "Explain this." in build_prompt("x", "", "  ")
    nothing = build_prompt("", "", "what time is it in Tokyo")
    assert "highlighted" not in nothing and "Tokyo" in nothing


def test_the_four_main_actions_and_which_can_replace_the_selection():
    from hub_ask import MAIN_ACTIONS
    assert [a[0] for a in MAIN_ACTIONS] == ["Explain", "Answer", "Write", "Grade / Mark"]
    replaceable = {name for name, _i, r in ACTIONS if r}
    assert {"Write", "Fix", "Simplify", "Translate"} <= replaceable
    assert not {"Explain", "Answer", "Grade / Mark"} & replaceable


def test_prompt_says_where_the_text_came_from():
    assert "copied this text" in build_prompt("x", "", "Explain", source="clipboard")
    assert "highlighted this text" in build_prompt("x", "Safari", "Explain")


def test_voice_tool_reads_the_selection(monkeypatch):
    fake = types.SimpleNamespace(read_selection=lambda: ("The mitochondria is the powerhouse.", "Chrome"))
    monkeypatch.setitem(sys.modules, "core.selection", fake)
    out = hl.highlight({"action": "read", "question": "is this right?"})
    assert "mitochondria" in out and "Chrome" in out and "is this right?" in out


def test_voice_tool_with_nothing_highlighted(monkeypatch):
    fake = types.SimpleNamespace(read_selection=lambda: ("", "Chrome"))
    monkeypatch.setitem(sys.modules, "core.selection", fake)
    assert "Nothing is highlighted" in hl.highlight({"action": "read"})


def test_voice_tool_clips_long_text(monkeypatch):
    fake = types.SimpleNamespace(read_selection=lambda: ("a" * (hl.MAX_CHARS + 500), ""))
    monkeypatch.setitem(sys.modules, "core.selection", fake)
    out = hl.highlight({"action": "read"})
    assert f"first {hl.MAX_CHARS}" in out and "a" * (hl.MAX_CHARS + 1) not in out


def test_voice_tool_open_calls_the_window():
    calls = []
    player = types.SimpleNamespace(_win=types.SimpleNamespace(ask_about_selection=lambda: calls.append(1)))
    assert "Ask bubble" in hl.highlight({"action": "open"}, player)
    assert calls == [1]


def test_panel_answers_and_offers_replace_only_for_rewrites(monkeypatch):
    from PyQt6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    from core import models
    seen = []
    monkeypatch.setattr(models, "call", lambda task, prompt, **kw: (seen.append(prompt),
                                                                    types.SimpleNamespace(text="**Better** text"))[1])
    import hub_ask
    thinking = []
    b = hub_ask.OrbAskPanel(on_thinking=thinking.append)
    b.open_for("teh quick brown fox", "Safari", 123)
    assert all(t.isVisibleTo(b._card) for t in b._tiles)
    assert "HIGHLIGHTED TEXT" in b._src.text() and "Safari" in b._src.text()

    def finish():
        for _ in range(200):
            app.processEvents()
            if not b._busy:
                return
            import time; time.sleep(0.01)
    b._tiles[2].click()                                   # Write
    finish()
    assert "teh quick brown fox" in seen[-1] and thinking == [True, False]
    assert b.answer == "**Better** text"
    assert b._replace.isVisibleTo(b._card)

    b.open_for("teh quick brown fox", "Safari", 123)
    b._tiles[3].click()                                   # Grade / Mark
    finish()
    assert "teacher" in seen[-1] and not b._replace.isVisibleTo(b._card)

    b.open_for("some copied paragraph", source="clipboard", peek=True)
    assert "CLIPBOARD" in b._src.text() and b._peek
    b._tiles[2].click(); finish()
    assert not b._replace.isVisibleTo(b._card)                  # nothing highlighted to replace
    b.open_for("", "", 0)
    assert not any(t.isVisibleTo(b._card) for t in b._tiles)    # nothing to act on: just the question line
    b.close()


def test_a_clipboard_peek_folds_itself_away(monkeypatch):
    from PyQt6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    import hub_ask
    b = hub_ask.OrbAskPanel()
    b.open_for("copied words here", source="clipboard", peek=True)
    b._born -= hub_ask.PEEK_S + 1
    b._open_t = 1.0
    b._step()
    assert b._closing >= 0                                # started to fold away
    b.close()


def test_own_clipboard_changes_are_ignored():
    from core import selection
    selection.mark_own_clipboard(0.5)
    assert selection.own_clipboard()
