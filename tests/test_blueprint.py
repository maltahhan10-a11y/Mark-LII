"""core/blueprint: the spec is checked, the sheet is exact, the SVG is well formed."""
import re
import xml.dom.minidom

import pytest

from core import blueprint as B

PART = {"title": "Bracket", "solids": [{"type": "box", "x": 0, "y": 0, "z": 0, "w": 80, "d": 40, "h": 10},
                                         {"type": "cylinder", "x": 40, "y": 20, "z": 10, "r": 8, "h": 15}],
        "holes": [{"x": 10, "y": 10, "dia": 5}, {"x": 70, "y": 10, "dia": 5}, {"x": 10, "y": 30, "dia": 5}, {"x": 70, "y": 30, "dia": 5},
                  {"x": 40, "y": 20, "dia": 6, "depth": 20}]}
ROOM = {"kind": "plan", "title": "Study", "walls": [[0, 0, 4000, 0], [4000, 0, 4000, 3500], [4000, 3500, 0, 3500], [0, 3500, 0, 0]],
        "items": [{"x": 200, "y": 200, "w": 1500, "d": 700, "label": "Desk"}, {"x": 3000, "y": 100, "w": 900, "d": 2000, "label": "Bed"}]}


def texts(svg):
    return re.findall(r">([^<>]+)</text>", svg)


@pytest.mark.parametrize("bad, msg", [
    ({}, "at least one solid"),
    ({"solids": [{"type": "sphere"}]}, "box or cylinder"),
    ({"solids": [{"type": "box", "w": -5, "d": 1, "h": 1}]}, "at least"),
    ({"solids": [{"type": "box", "w": "wide", "d": 1, "h": 1}]}, "must be a number"),
    ({"solids": [{"type": "box", "w": 1e12, "d": 1, "h": 1}]}, "out of range"),
    ({"solids": [{"type": "box", "w": 10, "d": 10, "h": 10}], "holes": [{"x": 50, "y": 5, "dia": 2}]}, "inside any box"),
    ({"solids": [{"type": "box", "w": 10, "d": 10, "h": 10}], "holes": [{"x": 5, "y": 5, "dia": 2, "from": "left"}]}, "own faces"),
    ({"kind": "plan"}, "walls or items"),
])
def test_bad_specs_say_what_to_fix(bad, msg):
    with pytest.raises(B.SpecError, match=msg):
        B.validate(bad)


def test_part_sheet_shows_the_real_dimensions_and_hole_callouts():
    svg, spec = B.draw(PART)
    t = texts(svg)
    assert {"80", "40", "25", "10", "70"} <= set(t) and "4x D5" in t and "D6 x20" in t
    assert "BRACKET" in t and "SCALE 1:1" in t
    assert spec["kind"] == "part" and B.bounds(spec) == (0, 80, 0, 40, 0, 25)
    xml.dom.minidom.parseString(svg)                                                 # well formed
    assert svg.count("stroke-dasharray") >= 8                                        # hidden edges and centre lines are drawn


def test_a_change_of_one_number_changes_the_drawing():
    wide = {**PART, "solids": [{**PART["solids"][0], "w": 120}, PART["solids"][1]]}
    assert ">120<" in B.draw(wide)[0] and ">120<" not in B.draw(PART)[0]
    deep = {**PART, "holes": [{**h, "dia": 9} if h["dia"] == 5 else h for h in PART["holes"]]}
    assert "4x D9" in B.draw(deep)[0]


def test_scale_picks_the_largest_that_fits_and_names_it():
    assert B.pick_scale(10, 10, 100, 100) == 10 and B.pick_scale(80, 40, 250, 150) == 2
    assert B.pick_scale(1000, 600, 200, 150) == .2 and B.pick_scale(1e6, 1e6, 100, 100) == B.SCALES[-1]
    assert B.scale_label(2) == "2:1" and B.scale_label(1) == "1:1" and B.scale_label(.1) == "1:10"
    big = {"solids": [{"type": "box", "w": 3000, "d": 2000, "h": 100}]}
    assert "SCALE 1:50" in texts(B.draw(big)[0])


def test_holes_on_other_axes_are_drawn_in_the_views_they_cut():
    side = {"solids": [{"type": "box", "w": 60, "d": 30, "h": 30}], "holes": [{"x": 30, "y": 0, "z": 15, "dia": 8, "axis": "y"},
                                                                                {"x": 0, "y": 15, "z": 15, "dia": 4, "axis": "x", "depth": 10}]}
    svg, spec = B.draw(side)
    assert B.hole_span(spec, spec["holes"][0]) == (0, 30) and B.hole_span(spec, spec["holes"][1]) == (0, 10)
    assert "D8" in texts(svg) and "D4 x10" in texts(svg)
    xml.dom.minidom.parseString(svg)


def test_flat_plan_draws_walls_items_and_overall_dimensions():
    svg, spec = B.draw(ROOM)
    t = texts(svg)
    assert spec["kind"] == "plan" and "Desk" in t and "Bed" in t and "4000" in t and "3500" in t
    xml.dom.minidom.parseString(svg)


def test_paper_theme_and_png_render():
    pytest.importorskip("PyQt6.QtSvg")
    from PyQt6.QtGui import QGuiApplication, QImage
    app = QGuiApplication.instance() or QGuiApplication([])
    for theme in ("blueprint", "paper"):
        svg = B.draw(PART, theme)[0]
        assert ('fill="#ffffff"' in svg) == (theme == "paper")
    import tempfile, pathlib
    out = pathlib.Path(tempfile.mkdtemp()) / "x.png"
    B.to_png(svg, out, 900)
    img = QImage(str(out))
    assert img.width() == 900 and img.height() == round(900 * B.SHEET_H / B.SHEET_W)
    dark = sum(1 for x in range(0, 900, 30) for y in range(0, img.height(), 30) if img.pixelColor(x, y).lightness() < 128)
    assert dark < (900 // 30) * (img.height() // 30)                                 # a white sheet with ink on it, not a black box
    del app
