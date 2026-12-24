"""Phase 8a integration: search_memory keeps working and gains index hits."""
import json

import pytest

from memory import memory_manager as mm


@pytest.fixture()
def store(tmp_path, monkeypatch):
    path = tmp_path / "long_term.json"
    path.write_text(json.dumps({
        "identity": {"name": {"value": "Mo", "updated": "2026-01-01"}},
        "relationships": {"kareem_brother": {"value": "Kareem is my brother",
                                            "updated": "2026-01-02"}},
        "preferences": {"fav": {"value": "the colour cerulean", "updated": "2026-01-03"}},
    }), encoding="utf-8")
    monkeypatch.setattr(mm, "MEMORY_PATH", path)
    monkeypatch.setattr(mm, "_index", None)
    return path


class FakeIndex:
    def __init__(self, hits):
        self.hits = hits
        self.asked = []

    def search(self, query, limit=8):
        self.asked.append((query, limit))
        return list(self.hits)


def test_index_hits_merge_into_recall(store, monkeypatch):
    fake = FakeIndex([{"category": "preferences", "key": "fav",
                       "value": "the colour cerulean"},
                      {"category": "notes", "key": "sibling",
                       "value": "sister lives nearby"}])
    monkeypatch.setattr(mm, "_get_index", lambda: fake)
    out = mm.search_memory("brother")
    assert "Kareem is my brother" in out            # lexical hit preserved
    assert "sister lives nearby" in out            # vector-only hit added
    assert out.count("the colour cerulean") == 1   # deduped against lexical
    assert fake.asked == [("brother", 8)]


def test_graceful_without_index(store, monkeypatch):
    monkeypatch.setattr(mm, "_get_index", lambda: None)
    out = mm.search_memory("brother")
    assert "Kareem is my brother" in out
    assert "Nothing stored about 'zzz'" in mm.search_memory("zzz")


def test_index_failure_never_breaks_recall(store, monkeypatch):
    class Broken:
        def search(self, *a, **k):
            raise RuntimeError("db corrupt")

    monkeypatch.setattr(mm, "_get_index", lambda: Broken())
    assert "Kareem is my brother" in mm.search_memory("brother")


def test_save_memory_invalidates_index(store, monkeypatch):
    monkeypatch.setattr(mm, "_index", FakeIndex([]))
    mm.update_memory({"notes": {"new_fact": {"value": "x"}}})
    assert mm._index is None  # next recall re-syncs instead of serving stale data


def test_get_index_builds_and_syncs(tmp_path, store, monkeypatch):
    from memory.semantic_index import MemoryIndex
    monkeypatch.setattr(mm, "_index", None)
    monkeypatch.setattr(MemoryIndex, "__init__",
                        lambda self, path=None, memory_path=None: (
                            setattr(self, "path", tmp_path / "idx.db") or
                            setattr(self, "synced", 0)))

    def fake_sync(self):
        self.synced += 1
        return 3

    monkeypatch.setattr(MemoryIndex, "sync", fake_sync)
    idx = mm._get_index()
    assert idx is not None and idx.synced == 1
    assert mm._get_index() is idx             # cached, synced once
