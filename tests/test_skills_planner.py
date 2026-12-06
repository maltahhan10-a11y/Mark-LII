"""The SKILLS and PLANNER tabs: catalogue honesty, search, quick-add parsing,
and both views built offscreen against a temporary schedule."""
import os
import re
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import pytest

import hub_skills as hs
from core import scheduler as sch
from hub_planner import parse_quick


def _real_tools() -> set[str]:
    src = (ROOT / "main.py").read_text(encoding="utf-8")
    return set(re.findall(r'^\s{4,8}"name": "([a-z_]+)",\s*$', src, re.M))


def test_every_card_is_a_real_tool_and_every_tool_is_shown_or_hidden():
    real = _real_tools()
    listed = {e[0] for e in hs.CATALOGUE}
    assert listed <= real, f"cards for tools that don't exist: {listed - real}"
    assert hs.HIDDEN <= real
    missing = real - listed - hs.HIDDEN
    assert not missing, f"tools with no card (add one or put them in HIDDEN): {missing}"


def test_cards_are_complete_and_categorised():
    for tool, name, glyph, cat, blurb, examples in hs.CATALOGUE:
        assert name and glyph and blurb and examples, tool
        assert cat in hs.CATEGORIES


def test_search_and_category_filter():
    timer = next(e for e in hs.CATALOGUE if e[0] == "timer")
    assert hs.matches(timer, "pasta", "All")
    assert hs.matches(timer, "TIMER wake", "Everyday")
    assert not hs.matches(timer, "timer", "Computer")
    assert not hs.matches(timer, "spreadsheet", "All")


@pytest.mark.parametrize("text, want", [
    ("10m pasta", {"kind": "timer", "seconds": 600, "label": "pasta"}),
    ("pasta 1h30m", {"kind": "timer", "seconds": 5400, "label": "pasta"}),
    ("90s", {"kind": "timer", "seconds": 90, "label": ""}),
    ("15", {"kind": "timer", "seconds": 900, "label": ""}),
    ("7:30 weekdays wake up", {"kind": "alarm", "hm": (7, 30), "repeat": "weekdays", "label": "wake up"}),
    ("gym at 6pm", {"kind": "alarm", "hm": (18, 0), "repeat": "", "label": "gym"}),
    ("focus 50/10", {"kind": "focus", "work": 50, "break": 10}),
    ("focus", {"kind": "focus", "work": 25, "break": 5}),
])
def test_quick_add(text, want):
    got = parse_quick(text)
    assert got is not None
    for k, v in want.items():
        assert got[k] == pytest.approx(v) if isinstance(v, float) else got[k] == v, (text, got)


def test_quick_add_rejects_nonsense():
    assert parse_quick("") is None and parse_quick("hello there") is None


# ── views, offscreen ───────────────────────────────────────────────────────
_APP = None


@pytest.fixture
def qt(tmp_path, monkeypatch):
    from PyQt6.QtWidgets import QApplication
    global _APP
    _APP = QApplication.instance() or QApplication([])
    monkeypatch.setattr(sch, "_instance", sch.Scheduler(tmp_path / "s.json"))
    from actions import routines as rt
    monkeypatch.setattr(rt, "STORE", tmp_path / "r.json")
    return _APP


def test_skills_view_builds_lazily_and_filters(qt):
    put, run = [], []
    v = hs.SkillsView(put.append, run.append, plugins=lambda: [{"name": "dice_roller", "description": "Rolls dice."}])
    v.resize(900, 700)
    assert v._cards == []                                  # nothing built until shown
    v.show(); qt.processEvents()
    assert len(v._cards) == len(hs.CATALOGUE) + 1          # + the plugin
    v._search.setText("timer"); v._fill()
    assert v._count.text().startswith("1 of") or int(v._count.text().split()[0]) >= 1
    v._search.setText(""); v._pick("Plugins")
    assert v._count.text().startswith("1 of")
    v.close()


def test_planner_view_reflects_the_schedule(qt):
    from hub_planner import PlannerView
    sent = []
    v = PlannerView(run_text=sent.append)
    v.resize(900, 800); v.show(); qt.processEvents()
    assert not v._dials and v._empty.isVisibleTo(v)
    v._quick.setText("10m pasta"); v._add_quick()
    v._quick.setText("7:30 weekdays wake up"); v._add_quick()
    assert len(v._dials) == 1 and sch.get().items("alarm")[0].label == "wake up"
    v._r_name.setText("study mode"); v._r_steps.setText("open Notes; volume 20"); v._save_routine()
    v._run_routine("study mode")
    assert sent and sent[0].startswith("[ROUTINE: study mode]")
    d = next(iter(v._dials.values()))
    d.b_x.click(); qt.processEvents()
    assert not sch.get().items("timer") and not v._dials
    v.close()
