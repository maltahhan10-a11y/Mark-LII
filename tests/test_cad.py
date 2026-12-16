"""build123d: scripts are screened, built in their own sandboxed process, and can be re-run with new numbers."""
import os
from pathlib import Path

import pytest

from core import cad

CODE = """from build123d import *
width = 60  # overall width
depth = 40
height = 10  # thickness
hole = 5.5
half = width / 2
with BuildPart() as p:
    Box(width, depth, height, align=(Align.CENTER, Align.CENTER, Align.MIN))
    with GridLocations(40, 20, 2, 2):
        Hole(hole / 2)
part = p.part
"""
needs = pytest.mark.skipif(not cad.available(), reason="build123d is not installed")


@pytest.mark.parametrize("bad", [
    "import os\npart = 1", "from subprocess import run", "from build123d import *\nopen('/etc/passwd')",
    "from build123d import *\n().__class__.__bases__", "from build123d import *\nexport_stl(Box(1,1,1), '/tmp/x.stl')",
    "from build123d import *\ngetattr(Box, 'x')", "from build123d import *\nx = '__import__'", "from . import x", "part = (",
    "from build123d import *\nimport_step('/tmp/a.step')", "__builtins__"])
def test_anything_but_geometry_is_refused(bad):
    assert cad.refuse(bad)


def test_geometry_is_allowed_and_its_numbers_are_found():
    assert cad.refuse(CODE) == ""
    ps = cad.params(CODE)
    assert [(p["name"], p["value"]) for p in ps] == [("width", 60), ("depth", 40), ("height", 10), ("hole", 5.5)]
    assert ps[0]["note"] == "overall width"
    new = cad.with_params(CODE, {"width": "80", "hole": 3, "nope": 1, "depth": "abc"})
    assert "width = 80" in new and "hole = 3 " not in new and "hole = 3\n" in new and "depth = 40" in new
    assert cad.refuse(new) == ""


@needs
def test_a_part_is_built_saved_and_resized(tmp_path):
    r = cad.build(CODE, "Test plate / ../x", tmp_path, views=True)
    assert r["size"] == [60, 40, 10] and r["solids"] == 1 and r["faces"] == 10
    assert abs(r["volume"] - (60 * 40 * 10 - 4 * 3.14159 * 2.75 ** 2 * 10)) < 2
    names = {Path(f).suffix for f in r["files"]}
    assert names == {".step", ".stl", ".py"} and all(Path(f).parent == tmp_path and Path(f).stat().st_size > 100 for f in r["files"])
    assert set(r["views"]) == {"front", "top", "right", "iso"} and len(r["views"]["top"]["seen"]) >= 8
    assert r["views"]["front"]["hidden"], "the holes are hidden lines from the front"
    fig = cad.figure(r)
    assert fig["paths"] and {"60", "40", "10"} <= {l["text"] for l in fig["labels"]}
    assert "60 × 40 × 10 mm" in cad.summary(r)
    assert cad.build(cad.with_params(CODE, {"width": 100}), "x")["size"][0] == 100


@needs
def test_a_bad_script_is_explained_and_the_next_one_still_works():
    with pytest.raises(cad.CadError, match="line 2"):
        cad.build("from build123d import *\npart = Box(1, 2)[99]", "x")
    with pytest.raises(cad.CadError, match="did not leave a solid"):
        cad.build("from build123d import *\nx = 3", "x")
    assert cad.build(CODE, "x")["ok"]


@needs
def test_the_process_cannot_write_outside_its_folder_or_see_keys(tmp_path, monkeypatch):
    if not Path("/usr/bin/sandbox-exec").exists():
        pytest.skip("macOS sandbox only")
    monkeypatch.setattr(cad, "refuse", lambda code: "")                                  # as if the screen had missed it
    out = tmp_path / "escaped.txt"
    with pytest.raises(cad.CadError, match="PermissionError|not permitted"):
        cad.build(f"open({str(out)!r}, 'w').write('x')", "x")
    assert not out.exists()
    with pytest.raises(cad.CadError, match="(?i)error"):
        cad.build("import socket; socket.create_connection(('1.1.1.1', 53), 3)", "x")
    monkeypatch.setenv("GEMINI_TEST_SECRET", "abc")
    cad.worker().stop()
    with pytest.raises(cad.CadError, match="KeyError"):
        cad.build("import os; os.environ['GEMINI_TEST_SECRET']", "x")


@needs
def test_failed_attempts_go_back_to_the_model_with_the_reason():
    asked = []

    def llm(prompt, task, max_tokens=None):
        asked.append(prompt)
        return {"title": "Plate", "code": "from build123d import *\npart = Box(1, 2" if len(asked) == 1 else CODE}
    r = cad.make("a plate", llm)
    assert r["title"] == "Plate" and len(asked) == 2 and "not valid Python" in asked[1]
    cad.make("make it wider", llm, before=CODE)
    assert "Change the script below like this: make it wider" in asked[2] and "width = 60" in asked[2]


def teardown_module():
    cad.worker().stop()
