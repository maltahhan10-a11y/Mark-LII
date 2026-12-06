"""Workout counting, nutrition logging, the disk map, flashcards (SM-2) and the
clear Holo Desk -- synthetic poses and canned model answers only."""
import importlib.util
import math
import sys
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import numpy as np
from PyQt6.QtCore import QRectF
from PyQt6.QtGui import QColor, QImage, QPainter
from PyQt6.QtWidgets import QApplication

_APP = QApplication.instance() or QApplication(["tests"])


def _load(name):
    s = importlib.util.spec_from_file_location(f"plugins.{name}", ROOT / "plugins" / f"{name}.py")
    m = importlib.util.module_from_spec(s)
    sys.modules[s.name] = m
    s.loader.exec_module(m)
    return m


def _ctx(tmp_path):
    return SimpleNamespace(data_dir=tmp_path, say=lambda t: None, gui=lambda fn: fn(), win=None, state={})


def _paint(fn, w=340, h=220):
    img = QImage(w, h, QImage.Format.Format_ARGB32_Premultiplied); img.fill(0)
    p = QPainter(img); fn(p, QRectF(8, 8, w - 16, h - 16), QColor("#00d4ff"), 3.0); p.end()


def _arm_pose(fc, elbow_deg):
    """A body whose elbows bend to `elbow_deg` (everything visible)."""
    lm = [(0.5, 0.5, 0.99)] * 33
    lm = list(lm)
    for sh, el, wr, side in ((fc.LSH, fc.LEL, fc.LWR, -1), (fc.RSH, fc.REL, fc.RWR, 1)):
        sx, sy = 0.5 + side * .1, 0.4
        ex, ey = sx, sy + .15
        a = math.radians(180 - elbow_deg)
        lm[sh], lm[el] = (sx, sy, .99), (ex, ey, .99)
        lm[wr] = (ex + side * .15 * math.sin(a), ey + .15 * math.cos(a), .99)
    return lm


def test_pushups_count_only_full_reps():
    fc = _load("fitness_coach")
    c = fc.Counter("pushups")
    seq = [170, 120, 80, 120, 170, 160, 110, 160, 85, 170, 90, 175]       # 1 full, 1 half (110 never < 95), 2 full
    reps = sum(c.feed(_arm_pose(fc, a)) for a in seq)
    assert reps == 3 == c.reps
    assert abs(fc.angle((0, 1), (0, 0), (1, 0)) - 90) < 1e-6


def test_jumping_jacks_need_arms_up_and_feet_apart():
    fc = _load("fitness_coach")
    c = fc.Counter("jumping_jacks")
    closed = [(0.5, 0.5, .99)] * 33
    closed = list(closed)
    closed[fc.NOSE] = (.5, .2, .99); closed[fc.LSH], closed[fc.RSH] = (.45, .3, .99), (.55, .3, .99)
    closed[fc.LHIP], closed[fc.RHIP] = (.47, .55, .99), (.53, .55, .99)
    closed[fc.LWR], closed[fc.RWR] = (.44, .6, .99), (.56, .6, .99)
    closed[fc.LAN], closed[fc.RAN] = (.48, .9, .99), (.52, .9, .99)
    opened = list(closed)
    opened[fc.LWR], opened[fc.RWR] = (.4, .1, .99), (.6, .1, .99)
    opened[fc.LAN], opened[fc.RAN] = (.38, .9, .99), (.62, .9, .99)
    assert sum(c.feed(x) for x in (closed, opened, closed, opened, closed)) == 2


def test_nutrition_logs_meals_and_totals_the_day(tmp_path, monkeypatch):
    nu = _load("nutrition")
    nu.start(_ctx(tmp_path))
    monkeypatch.setattr(nu, "estimate", lambda img, mime, text: {"items": [
        {"name": "eggs", "kcal": 155, "protein": 13, "carbs": 1, "fat": 11}, {"name": "toast", "kcal": 80, "protein": 3, "carbs": 15, "fat": 1}],
        "confidence": "medium", "note": ""})
    out = nu.run({"action": "log", "what": "two eggs and toast"})
    assert "235 kcal" in out and "Today: 235 of 2200" in out
    assert "kcal left" in nu.run({"action": "today"})
    assert "1800" in nu.run({"action": "goal", "kcal": 1800})
    assert "Removed eggs" in nu.run({"action": "undo"}) and "Nothing logged" in nu.run({"action": "today"})
    _paint(nu.paint_nutrition)


def test_treemap_fills_its_box_and_scan_sizes_folders(tmp_path):
    dm = _load("disk_map")
    boxes = dm.squarify([(50, "a"), (30, "b"), (15, "c"), (5, "d")], 0, 0, 200, 100)
    assert abs(sum(w * h for _x, _y, w, h, _ in boxes) - 20000) < 1e-6
    assert all(0 <= x and 0 <= y and x + w <= 200 + 1e-6 and y + h <= 100 + 1e-6 for x, y, w, h, _ in boxes)
    (tmp_path / "big").mkdir(); (tmp_path / "big" / "f.bin").write_bytes(b"x" * 400_000)
    (tmp_path / "small").mkdir(); (tmp_path / "small" / "g.txt").write_text("hi")
    tree, _big, complete = dm.scan(tmp_path, budget=10)
    assert complete and tree["kids"][0]["name"] == "big" and tree["kids"][0]["size"] >= 400_000
    dm.LAST["tree"] = tree
    _paint(dm.paint_disk)


def test_sm2_spaces_cards_out_and_resets_misses():
    fl = _load("flashcards")
    t0 = date(2026, 1, 1)
    card = {"q": "q", "a": "a"}
    days = [fl.sm2(card, 5, t0)["iv"], fl.sm2(card, 5, t0)["iv"], fl.sm2(card, 5, t0)["iv"]]
    assert days[0] == 1 and days[1] == 6 and days[2] > 6
    assert fl.sm2(card, 1, t0)["iv"] == 1 and card["reps"] == 0 and card["due"] == (t0 + timedelta(days=1)).isoformat()


def test_quiz_flow_grades_by_meaning_and_moves_on(tmp_path, monkeypatch):
    fl = _load("flashcards")
    fl.start(_ctx(tmp_path))
    import plugins._studio as S
    monkeypatch.setattr(S, "llm_json", lambda *a, **k: {"name": "Cells", "cards": [
        {"q": "Powerhouse of the cell?", "a": "Mitochondria"}, {"q": "Plant cell wall material?", "a": "Cellulose"}]})
    assert "2 cards" in fl.run({"action": "make", "topic": "cells"})
    ask = fl.run({"action": "quiz", "topic": "cells"})
    assert "Powerhouse of the cell?" in ask
    real_grade = fl.grade
    monkeypatch.setattr(fl, "grade", lambda q, a, said: (5, "Spot on."))
    out = fl.run({"action": "answer", "answer": "the mitochondria"})
    assert out.startswith("Correct.") and "Plant cell wall material?" in out
    deck = fl.load(fl._CTX, "cells")
    assert next(c for c in deck["cards"] if c["a"] == "Mitochondria")["due"] > date.today().isoformat()
    _paint(fl.paint_card)
    q, _fb = real_grade("Q", "Mitochondria", "uh, mitochondria", ask=lambda p: 1 / 0)   # model down: a keyword fallback
    assert q >= 4


def test_holo_desk_is_clear_by_default():
    import hub_holodesk as hd
    v = hd.HoloDeskView()
    v.resize(800, 500)
    assert v.clear
    v._on_frame(np.full((360, 640, 3), 200, np.uint8), [])
    img = v.grab().toImage()
    c = img.pixelColor(400, 120)                                         # the camera shows through, untinted
    assert abs(c.red() - c.green()) < 30 and abs(c.green() - c.blue()) < 30 and c.red() > 120
