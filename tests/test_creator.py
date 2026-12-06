"""Documents are created where the reply says, in the format asked for, and
found again by a rough name."""
import shutil
import tempfile
from pathlib import Path

import pytest

from actions import creator as cr
from actions import file_controller as fc


@pytest.fixture
def folder():
    tmp = Path(tempfile.mkdtemp(dir=Path.home() / "Documents"))
    yield tmp
    shutil.rmtree(tmp, ignore_errors=True)


BODY = "# Intro\nTidal power uses the tide.\n\n- cheap\n- steady"


@pytest.mark.parametrize("kind", ["docx", "md", "txt", "xlsx", "pptx"])
def test_create_reports_where_it_saved(folder, kind):
    content = "name,age\nAda,36" if kind == "xlsx" else ("# Why\n- fast" if kind == "pptx" else BODY)
    out = cr.create_document(kind, "Tidal Test", content, folder=str(folder), open_after=False)
    assert "saved at ~/Documents/" in out and out.endswith(f"Tidal Test.{kind}.")
    assert (folder / f"Tidal Test.{kind}").exists()


def test_docx_edit_keeps_headings(folder):
    cr.create_document("docx", "Tidal Test", BODY, folder=str(folder), open_after=False)
    out = cr.edit_document(path=str(folder), name="Tidal Test.docx", find="cheap", replace="inexpensive")
    assert "replaced" in out
    lines = fc._read_text_any(folder / "Tidal Test.docx").splitlines()
    assert "# Intro" in lines and "- inexpensive" in lines


def test_second_file_does_not_overwrite(folder):
    cr.create_document("txt", "Same", "one", folder=str(folder), open_after=False)
    out = cr.create_document("txt", "Same", "two", folder=str(folder), open_after=False)
    assert "Same 2.txt" in out and (folder / "Same.txt").read_text().strip().endswith("one")


def test_organize_defaults_to_downloads_when_no_path(monkeypatch):
    seen = {}
    monkeypatch.setattr(fc, "organize", lambda where, by: seen.setdefault("where", where) or "ok")
    fc.file_controller({"action": "organize"})
    assert seen["where"] == "downloads"


def test_path_words_resolve():
    home = Path.home()
    assert fc._resolve_path("my downloads folder") == home / "Downloads"
    assert fc._resolve_path("the Documents directory") == home / "Documents"
    assert fc._resolve_path("Pictures folder") == home / "Pictures"
    assert fc._resolve_path("~/Desktop") == home / "Desktop"


def test_open_finds_by_rough_name(folder, monkeypatch):
    (folder / "IB_Physics_Report_final.docx").write_text("x")
    opened = {}
    monkeypatch.setattr(fc, "_open_with_system", lambda t, reveal=False: opened.setdefault("t", t) or True)
    out = fc.open_item("", "physics report")
    assert opened["t"].name == "IB_Physics_Report_final.docx"
    assert "Opened the file" in out and str(folder) in out
