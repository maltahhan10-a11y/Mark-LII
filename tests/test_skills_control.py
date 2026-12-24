"""The skill-library plugin: real loader, tmp skill roots, no network."""
import importlib.util
from pathlib import Path

import pytest

from core import skills as sk

PLUGIN_PATH = Path(__file__).resolve().parent.parent / "plugins" / "skills_control.py"


@pytest.fixture()
def plugin(tmp_path, monkeypatch):
    root = tmp_path / "skills"
    d = root / "web-research"
    (d / "references").mkdir(parents=True)
    (d / "SKILL.md").write_text(
        "---\nname: web-research\ndescription: Verify sources before citing them\n"
        "version: 1.0\n---\n# Web research\nAlways open the primary source first.\n",
        encoding="utf-8")
    (d / "references" / "notes.md").write_text("ref")
    monkeypatch.setattr(sk, "SKILLS_DIR", root)
    monkeypatch.setattr(sk, "_default", sk.SkillLibrary([root]))
    spec = importlib.util.spec_from_file_location("skills_plugin_test", PLUGIN_PATH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_metadata_valid(plugin):
    assert plugin.PLUGIN["name"] == "skill_library"
    assert plugin.PLUGIN["parameters"]["type"] == "OBJECT"


def test_list_and_match(plugin):
    out = plugin.run({"action": "list"})
    assert "web-research" in out and "Verify sources" in out
    hit = plugin.run({"action": "match", "query": "check my sources before citing"})
    assert "web-research" in hit


def test_load_is_progressive_and_returns_instructions(plugin):
    out = plugin.run({"action": "load", "name": "web-research"})
    assert "Always open the primary source first" in out
    assert out.startswith('<skill name="web-research">') and out.endswith("</skill>")
    # resources are discoverable through the loader (listed, never executed)
    loaded = sk.SkillLibrary([sk._default.roots[0]]).load("web-research")
    assert "references/notes.md" in loaded["resources"]
    # metadata-only until load: the index never carries the body
    assert "Always open" not in plugin.run({"action": "list"})


def test_unknown_skill_and_missing_query(plugin):
    assert "No such skill" in plugin.run({"action": "load", "name": "nope"})
    assert "match" in plugin.run({"action": "match"}).lower()


def test_check_reports_healthy(plugin):
    assert "healthy" in plugin.run({"action": "check"})


def test_unknown_action(plugin):
    assert "Unknown action" in plugin.run({"action": "delete-everything"})
