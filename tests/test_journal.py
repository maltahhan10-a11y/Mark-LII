"""The journal and quiet learning: dates people say, short recall, safe facts.
No model and no real memory files -- a fake model call and a temp folder."""
import json
import sys
from datetime import date, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

from memory import journal as jr

TODAY = date(2026, 10, 7)                      # a Wednesday


@pytest.mark.parametrize("text, want", [
    ("today", [date(2026, 10, 7)]),
    ("yesterday", [date(2026, 10, 6)]),
    ("2026-10-05", [date(2026, 10, 5)]),
    ("October 5th 2026", [date(2026, 10, 5)]),
    ("oct 5", [date(2026, 10, 5)]),
    ("5 October", [date(2026, 10, 5)]),
    ("december 25", [date(2025, 12, 25)]),     # no year: the most recent one
    ("monday", [date(2026, 10, 5)]),
    ("last wednesday", [date(2026, 9, 30)]),
    ("wednesday", [date(2026, 10, 7)]),
])
def test_resolve_dates(text, want):
    assert jr.resolve_dates(text, TODAY) == want


def test_ranges():
    assert len(jr.resolve_dates("last week", TODAY)) == 7
    r = jr.resolve_dates("2026-10-01 to 2026-10-04", TODAY)
    assert r[0] == date(2026, 10, 1) and r[-1] == date(2026, 10, 4) and len(r) == 4
    assert jr.resolve_dates("september", TODAY)[-1] == date(2026, 9, 30)
    assert jr.resolve_dates("blah", TODAY) == []


def test_episodes_build_a_day_and_recall_is_short(tmp_path):
    jr.add_episode(datetime(2026, 10, 5, 14, 5), "Built a Planner tab with live timer dials.",
                   "Worked on JARVIS's hub: a Planner tab.", ["jarvis", "planner"], root=tmp_path)
    jr.add_episode(datetime(2026, 10, 5, 16, 40), "Set a 25-minute focus session for chemistry.",
                   "Worked on JARVIS's hub (Planner tab), then studied chemistry in a focus session.",
                   ["chemistry"], root=tmp_path)
    day = jr.get_day(date(2026, 10, 5), tmp_path)
    assert len(day["episodes"]) == 2 and "chemistry" in day["summary"]
    out = jr.recall("october 5th 2026", TODAY, root=tmp_path)
    assert "Monday 5 October 2026" in out and "14:05" in out and "16:40" in out
    assert len(out) < 700
    assert "Nothing in the journal" in jr.recall("2026-10-04", TODAY, root=tmp_path)
    assert "2026-10-05" in jr.search("chemistry focus", root=tmp_path)
    assert "Mon 5 Oct" in jr.recent(root=tmp_path, today=TODAY)


def test_recall_respects_its_budget(tmp_path):
    for d in range(1, 8):
        jr.add_episode(datetime(2026, 10, d, 10, 0), "x" * 200, "y" * 400, root=tmp_path)
    assert len(jr.recall("2026-10-01 to 2026-10-07", TODAY, root=tmp_path, budget=900)) <= 901


def test_only_safe_new_facts_are_learned():
    memory = {"preferences": {"music": {"value": "lofi"}}}
    facts = [
        {"category": "preferences", "key": "coffee", "value": "oat flat white, no sugar"},
        {"category": "preferences", "key": "music", "value": "metal"},          # known: never overwritten
        {"category": "notes", "key": "wifi_password", "value": "hunter2"},       # secret
        {"category": "notes", "key": "locker", "value": "code is 48213"},        # a number code
        {"category": "weird", "key": "x", "value": "y"},                         # unknown category
        {"category": "projects", "key": "Science Fair!", "value": "volcano model due Friday"},
    ]
    out = jr.safe_facts(facts, memory)
    assert out == {"preferences": {"coffee": {"value": "oat flat white, no sugar"}}}  # MAX_FACTS caps at 4 inputs


def test_parse_digest_tolerates_fences():
    raw = "```json\n{\"episode\": \"Did a thing.\", \"day\": \"A day.\", \"topics\": [\"a\"], \"facts\": []}\n```"
    d = jr.parse_digest(raw)
    assert d["episode"] == "Did a thing." and d["topics"] == ["a"]
    assert jr.parse_digest("not json")["episode"] == ""


def test_digest_files_the_episode_and_learns_quietly(tmp_path, monkeypatch):
    from memory import memory_manager as mm
    saved = []
    monkeypatch.setattr(mm, "update_memory", lambda u: saved.append(u))
    seen = {}

    def fake_model(prompt):
        seen["prompt"] = prompt
        return json.dumps({"episode": "Asked for a study sheet on photosynthesis; JARVIS made one.",
                           "day": "Made a photosynthesis study sheet.", "topics": ["biology"],
                           "facts": [{"category": "projects", "key": "biology_test", "value": "biology test next Tuesday"}]})
    out = jr.digest(["10:01 User: make me a study sheet on photosynthesis, my biology test is next tuesday",
                     "JARVIS: Done, it's on your desktop.", "[did create_document] Saved study_sheet.pdf"],
                    when=datetime(2026, 10, 7, 10, 5), call=fake_model, memory={}, root=tmp_path)
    assert "photosynthesis" in out["episode"]
    assert saved == [{"projects": {"biology_test": {"value": "biology test next Tuesday"}}}]
    assert "study_sheet.pdf" in seen["prompt"]
    assert "photosynthesis" in jr.recall("today", date(2026, 10, 7), root=tmp_path)


def test_a_failed_model_writes_nothing(tmp_path):
    out = jr.digest(["User: hi"], when=datetime(2026, 10, 7, 9, 0), call=lambda p: "", memory={}, root=tmp_path)
    assert out == {"episode": "", "learned": {}} and jr.get_day(date(2026, 10, 7), tmp_path) is None
