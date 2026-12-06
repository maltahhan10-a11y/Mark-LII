"""Sketchlab storage and helpers -- no web view, no model."""
import json

import pytest
from PIL import Image

import sketch_store as ss
from actions.sketchlab import clean_steps


@pytest.fixture
def store(tmp_path):
    return ss.Store(tmp_path / "Sketchlab")


def test_new_page_save_load_roundtrip(store):
    p = store.new_page("Notes", "Calculus")
    p["strokes"].append({"c": "#fff", "w": 4, "hl": False, "pts": [[1, 2], [3, 4]]})
    store.save("Notes", p)
    back = store.load("Notes", p["id"])
    assert back["title"] == "Calculus" and back["strokes"][0]["pts"] == [[1, 2], [3, 4]]


def test_tree_lists_folders_with_archive_last(store):
    store.new_page("Physics", "Waves")
    names = [f["name"] for f in store.tree()["folders"]]
    assert names[-1] == ss.ARCHIVE and "Physics" in names and "Notes" in names


def test_archive_is_a_move_and_can_be_undone(store):
    p = store.new_page("Notes", "Old")
    store.archive("Notes", p["id"])
    assert store.load("Notes", p["id"]) is None and store.load(ss.ARCHIVE, p["id"])["title"] == "Old"
    store.move(ss.ARCHIVE, p["id"], "Notes")
    assert store.load("Notes", p["id"]) is not None


def test_names_from_the_page_cannot_escape_the_root(store, tmp_path):
    name = store.new_folder("../../etc")
    assert (store.root / name).resolve().parent == store.root.resolve()
    (store.root.parent / "secret.json").write_text("{}")
    assert store.load("Notes", "../../secret") is None          # traversal is stripped, not followed
    with pytest.raises(ValueError):
        store.load("Notes", "../..")


def test_rename(store):
    p = store.new_page("Notes", "a")
    store.rename("Notes", p["id"], "Algebra 2")
    assert store.load("Notes", p["id"])["title"] == "Algebra 2"


def test_crop_grid_crops_with_margin_and_ignores_nonsense():
    img = Image.new("RGB", (1000, 500))
    c = ss.crop_grid(img, [100, 100, 500, 500], margin=0.0)
    assert c.size == (400, 200)
    assert ss.crop_grid(img, [900, 900, 100, 100]).size == (1000, 500)     # inverted box: keep all
    assert ss.crop_grid(img, "garbage").size == (1000, 500)


def test_data_url_is_jpeg():
    assert ss.to_data_url(Image.new("RGB", (4, 4))).startswith("data:image/jpeg;base64,")


def test_clean_steps_accepts_strings_and_dicts_and_caps():
    raw = ["plain step", {"text": "with $x^2$", "math": "$x=2$"}, {"nothing": 1}, 5] + ["s"] * 20
    out = clean_steps(raw)
    assert out[0] == {"text": "plain step", "math": ""}
    assert out[1]["math"] == "x=2" and len(out) == 10


# ── where JARVIS looks, and what it draws ───────────────────────────────────
from actions import sketchlab as sk


class _P:
    def __init__(self, visible, section):
        self.hub_visible, self.hub_section = visible, section


def test_source_choice():
    on_page = _P(True, "sketch")
    assert sk._choose("solve this", "auto", on_page) == "page"
    assert sk._choose("explain the problem on my screen", "auto", on_page) == "screen"
    assert sk._choose("check what I drew", "auto", _P(False, "overview")) == "page"
    assert sk._choose("explain this", "auto", _P(True, "globe")) == "screen"
    assert sk._choose("anything", "none", on_page) == "none"


def test_blocks_turn_figures_into_ink_and_drop_junk():
    out = sk.clean_blocks([
        {"type": "text", "text": "Factor it"}, {"type": "math", "latex": "$(x-2)(x-3)=0$"},
        {"type": "plot", "functions": [{"expr": "x^2-5x+6"}], "x": [0, 5]},
        {"type": "blueprint", "width": 10, "height": 6, "shapes": [{"kind": "rect", "x": 0, "y": 0, "w": 10, "h": 6}]},
        {"type": "answer", "latex": "x=2,3"}, {"type": "video"}, "junk", {"type": "text", "text": "  "}])
    kinds = [b["type"] for b in out]
    assert kinds == ["text", "math", "figure", "figure", "answer"]
    assert out[1]["latex"] == "(x-2)(x-3)=0" and out[2]["paths"]
