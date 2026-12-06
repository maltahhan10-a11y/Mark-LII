"""Figures for Sketchlab: safe maths evaluation and geometry, no model."""
import math

import numpy as np
import pytest

import sketch_figures as sf

X = np.array([0.0, 1.0, 2.0, 3.0])


@pytest.mark.parametrize("expr,want", [
    ("x^2 - 5x + 6", [6, 2, 0, 0]), ("y = 2x + 1", [1, 3, 5, 7]), ("f(x) = (x+1)(x-1)", [-1, 0, 3, 8]),
    ("2sin(x)", list(2 * np.sin(X))), ("sqrt(x) + pi", list(np.sqrt(X) + math.pi)), ("x(x+1)", [0, 2, 6, 12]),
])
def test_safe_eval_handles_how_people_write_maths(expr, want):
    assert np.allclose(sf.safe_eval(expr, X), want)


@pytest.mark.parametrize("bad", ["__import__('os').system('x')", "x.__class__", "open('f')", "y + 1", "[1,2]"])
def test_safe_eval_refuses_anything_but_maths(bad):
    with pytest.raises((ValueError, SyntaxError)):
        sf.safe_eval(bad, X)


def test_plot_draws_axes_curve_and_marks_points():
    fig = sf.build({"type": "plot", "functions": [{"expr": "x^2-5x+6", "label": "f"}], "x": [-1, 6],
                    "points": [{"x": 2, "y": 0, "label": "root"}, {"x": 3, "y": 0}]})
    colours = {p["c"] for p in fig["paths"]}
    assert sf.PALETTE[0] in colours and sf.AXIS in colours
    assert any(l["text"] == "root" for l in fig["labels"])
    assert all(0 <= x <= fig["w"] and 0 <= y <= fig["h"] for p in fig["paths"] for x, y in p["pts"])


def test_asymptotes_are_split_not_joined():
    fig = sf.build({"type": "plot", "functions": ["tan(x)"], "x": [-4, 4], "y": [-5, 5]})
    curves = [p for p in fig["paths"] if p["c"] == sf.PALETTE[0]]
    assert len(curves) >= 3                       # three branches of tan on [-4, 4]


def test_vectors_have_arrowheads_and_labels():
    fig = sf.build({"type": "vectors", "vectors": [{"to": [3, 4], "label": "a"}, {"from": [3, 4], "to": [5, 1], "label": "b"}]})
    heads = [p for p in fig["paths"] if len(p["pts"]) == 3]
    assert len(heads) == 2 and {l["text"] for l in fig["labels"]} >= {"a", "b"}


def test_blueprint_shapes_fit_the_figure():
    fig = sf.build({"type": "blueprint", "width": 12, "height": 8, "shapes": [
        {"kind": "rect", "x": 0, "y": 0, "w": 12, "h": 8}, {"kind": "wall", "x1": 6, "y1": 0, "x2": 6, "y2": 8},
        {"kind": "arc", "cx": 6, "cy": 4, "r": 1, "start": 0, "end": 90},
        {"kind": "dimension", "x1": 0, "y1": 8, "x2": 12, "y2": 8, "text": "12 m"},
        {"kind": "label", "x": 3, "y": 4, "text": "Kitchen"}, {"kind": "nonsense"}]})
    assert all(20 <= x <= fig["w"] - 20 and 20 <= y <= fig["h"] - 20 for p in fig["paths"] for x, y in p["pts"])
    assert {l["text"] for l in fig["labels"]} >= {"12 m", "Kitchen"}


def test_unknown_or_empty_blocks_give_nothing():
    assert sf.build({"type": "hologram"}) is None
