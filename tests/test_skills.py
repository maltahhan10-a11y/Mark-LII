"""Agent Skills loader: progressive metadata/body split, resources, matching,
validation and symlink containment. Temp dirs only -- no network, no model."""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import pytest

from core.skills import SkillError, SkillLibrary, _parse_yaml_min


def _skill(root, dirname, *, name=None, description="Does a thing.", body="Body text.",
           extra="", files=()):
    """Write <root>/<dirname>/SKILL.md (+ optional resource files) and return the dir."""
    d = Path(root) / dirname
    d.mkdir(parents=True, exist_ok=True)
    front = f"name: {dirname if name is None else name}\n"
    if description is not None:
        front += f"description: {description}\n"
    front += extra
    (d / "SKILL.md").write_text(f"---\n{front}---\n\n{body}\n", encoding="utf-8")
    for rel in files:
        p = d / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("resource\n", encoding="utf-8")
    return d


def test_index_is_metadata_only_and_never_leaks_the_body(tmp_path):
    _skill(tmp_path, "alpha", description="First skill.", body="SECRET_BODY_MARKER alpha instructions")
    _skill(tmp_path, "beta", description="Second skill.",
           extra="version: 1.2.0\nlicense: MIT\nallowed-tools: [read_file, write_file]\n")
    lib = SkillLibrary([tmp_path])
    rows = lib.index()
    assert [r["name"] for r in rows] == ["alpha", "beta"]
    assert rows[0] == {"name": "alpha", "description": "First skill.", "version": "",
                       "license": "", "allowed_tools": [], "path": str(tmp_path / "alpha")}
    blob = json.dumps(rows)
    assert "SECRET_BODY_MARKER" not in blob and "instructions" not in blob
    assert rows[1]["allowed_tools"] == ["read_file", "write_file"]
    assert rows[1]["version"] == "1.2.0" and rows[1]["license"] == "MIT"


def test_load_returns_body_and_resources_but_not_skill_md(tmp_path):
    _skill(tmp_path, "docs", body="# Docs\n\nRead references/notes.md first.",
           files=("references/notes.md", "scripts/run.sh"))
    skill = SkillLibrary([tmp_path]).load("docs")
    assert skill["name"] == "docs" and "Read references/notes.md first." in skill["instructions"]
    assert skill["resources"] == ["references/notes.md", "scripts/run.sh"]
    assert "SKILL.md" not in skill["resources"]


def test_progressive_format_truncates_and_keeps_closing_tag(tmp_path):
    _skill(tmp_path, "long", description="A long skill.", body="word " * 500)
    lib = SkillLibrary([tmp_path])
    out = lib.format_for_prompt("long", max_chars=200)
    assert len(out) <= 200
    assert out.startswith('<skill name="long">')
    assert out.rstrip().endswith("</skill>")
    assert "…" in out
    full = lib.format_for_prompt("long", max_chars=10000)
    assert "word word" in full and full.endswith("</skill>")


def test_discover_and_match_ranks_the_relevant_skill_first(tmp_path):
    _skill(tmp_path, "pdf-extraction", description="Extract text and tables from PDF files.")
    _skill(tmp_path, "deployment", description="Deploy the service to production servers.")
    _skill(tmp_path, "spreadsheet", description="Work with CSV and Excel sheets.")
    lib = SkillLibrary([tmp_path])
    hits = lib.discover_and_match("extract text from a pdf")
    assert hits and hits[0]["name"] == "pdf-extraction"
    assert all("score" in h for h in hits)
    assert lib.discover_and_match("zzz nothing") == []


def test_invalid_skills_are_reported_and_unsafe_names_rejected(tmp_path):
    _skill(tmp_path, "no-desc", description=None)
    _skill(tmp_path, "BadName", name="BadName")
    _skill(tmp_path, "dot.name", name="dot.name")
    _skill(tmp_path, "mismatch", name="other-name")
    _skill(tmp_path, "evil", name="../evil")
    lib = SkillLibrary([tmp_path])
    problems = "\n".join(lib.validate())
    for fragment in ("no-desc", "description", "BadName", "dot.name", "mismatch",
                     "other-name", "../evil"):
        assert fragment in problems, (fragment, problems)
    assert lib.index() == []
    with pytest.raises(SkillError):
        lib.load("../evil")
    with pytest.raises(KeyError):
        lib.load("missing")


def test_duplicate_names_across_roots_are_reported(tmp_path):
    _skill(tmp_path / "a", "shared", description="From root A.")
    _skill(tmp_path / "b", "shared", description="From root B.")
    lib = SkillLibrary([tmp_path / "a", tmp_path / "b"])
    assert any("duplicate skill name 'shared'" in p for p in lib.validate())
    rows = lib.index()
    assert [r["name"] for r in rows] == ["shared"]          # listed once
    assert rows[0]["description"] == "From root A."          # first root wins


def test_symlink_escaping_the_skill_dir_is_not_a_resource(tmp_path):
    outside = tmp_path / "outside.txt"
    outside.write_text("secret", encoding="utf-8")
    skill_dir = _skill(tmp_path / "root", "linked", files=("references/inside.md",))
    (skill_dir / "references" / "escape.md").symlink_to(outside)
    (skill_dir / "escape.txt").symlink_to(outside)

    evil = tmp_path / "elsewhere" / "sneaky"
    _skill(tmp_path / "elsewhere", "sneaky")
    (tmp_path / "root" / "sneaky").symlink_to(evil, target_is_directory=True)

    lib = SkillLibrary([tmp_path / "root"])
    assert lib.load("linked")["resources"] == ["references/inside.md"]
    assert "sneaky" not in [r["name"] for r in lib.index()]
    assert any("resolves outside" in p for p in lib.validate())


def test_stdlib_yaml_fallback_parses_the_supported_subset():
    data = _parse_yaml_min("name: my-skill\ndescription: 'Quoted: value'  # comment\n"
                           "allowed-tools:\n  - read_file\n  - write_file\nversion: 1.2.0\n")
    assert data["name"] == "my-skill"
    assert data["description"] == "Quoted: value"
    assert data["allowed-tools"] == ["read_file", "write_file"]
    assert data["version"] == "1.2.0"
    assert _parse_yaml_min("allowed-tools: [a, b]\n")["allowed-tools"] == ["a", "b"]
