"""Phase 8a: hybrid retrieval index over the long-term memory store.

The JSON store stays the source of truth; MemoryIndex mirrors it into SQLite
and answers keyword / vector / hybrid queries. FTS5 is exercised when the
sqlite build has it, and the LIKE fallback is exercised by flipping the flag.
"""
import json

import pytest

from memory import memory_manager as mm
from memory import semantic_index


BASE_STORE = {
    "identity": {
        "name": {"value": "Muhammad", "updated": "2026-01-01"},
    },
    "relationships": {
        "ayse_sister": {"value": "Ayşe is my sister", "updated": "2026-01-02"},
        "kareem_brother": {"value": "Kareem is my brother", "updated": "2026-01-03"},
    },
    "preferences": {
        "favorite_color": {"value": "Blue is my favorite color", "updated": "2026-01-04"},
    },
    "projects": {},
    "notes": {},
    "sessions": [],
}


def _write(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


@pytest.fixture()
def store(tmp_path, monkeypatch):
    path = tmp_path / "long_term.json"
    _write(path, BASE_STORE)
    monkeypatch.setattr(mm, "MEMORY_PATH", path)
    return path


@pytest.fixture()
def index(tmp_path, store):
    idx = semantic_index.MemoryIndex(path=tmp_path / "index.db")
    yield idx
    idx.close()


def _keys(results):
    return [row["entry_key"] for row in results]


# 1 ─ sync mirrors the store and is idempotent ────────────────────────────────
def test_sync_indexes_all_entries_and_is_idempotent(index):
    assert index.sync() == 4
    assert index.sync() == 4                      # same count, no duplicates
    assert index.stats()["entries"] == 4
    # A duplicate FTS row would surface as a duplicate hit through the join.
    assert _keys(index.search("sister", mode="keyword")) == ["relationships/ayse_sister"]


# 2 ─ changed values re-index, deleted entries disappear ─────────────────────
def test_changed_value_reindexes_and_deleted_entry_disappears(index, store):
    index.sync()
    changed = json.loads(json.dumps(BASE_STORE))
    changed["relationships"]["ayse_sister"] = {
        "value": "Ayşe is my favourite sister", "updated": "2026-02-01"}
    del changed["relationships"]["kareem_brother"]
    _write(store, changed)

    assert index.sync() == 3
    assert index.get("relationships/ayse_sister")["value"] == "Ayşe is my favourite sister"
    assert _keys(index.search("favourite", mode="keyword")) == ["relationships/ayse_sister"]
    assert index.get("relationships/kareem_brother") is None
    assert index.search("Kareem", mode="keyword") == []


# 3 ─ keyword exact term, vector paraphrase, hybrid best-first ───────────────
def test_keyword_vector_and_hybrid_retrieval(index):
    index.sync()

    keyword = index.search("brother", mode="keyword")
    assert keyword and keyword[0]["entry_key"] == "relationships/kareem_brother"

    # No diacritics in the query: 3-grams still meet "Ayşe is my sister".
    vector = index.search("sister Ayse", mode="vector")
    assert vector and vector[0]["entry_key"] == "relationships/ayse_sister"

    hybrid = index.search("sister Ayse", mode="hybrid")
    assert hybrid and hybrid[0]["entry_key"] == "relationships/ayse_sister"


def test_vector_uses_the_entry_key_as_a_label(index):
    """A fact stored under a descriptive key is findable by that label even
    when the value itself never repeats it (research/memory-evals measured
    hit@1 0.45 -> 0.65 from this)."""
    index.sync()
    vector = index.search("favorite color", mode="vector")
    assert vector and vector[0]["entry_key"] == "preferences/favorite_color"


# 4 ─ limit, empty query, no match ────────────────────────────────────────────
def test_limit_empty_query_and_no_match(index):
    index.sync()
    assert len(index.search("is my", limit=2, mode="keyword")) == 2
    assert index.search("is my", limit=1, mode="keyword")
    assert len(index.search("is my", limit=1, mode="keyword")) == 1

    assert index.search("") == []
    assert index.search("   ", mode="vector") == []
    assert index.search("zebra", mode="hybrid") == []


# 5 ─ forget touches the index only ──────────────────────────────────────────
def test_forget_removes_from_index_only(index, store):
    index.sync()
    assert index.forget("relationships/ayse_sister") is True
    assert index.get("relationships/ayse_sister") is None
    assert index.forget("relationships/ayse_sister") is False
    # The JSON store still has it -- it is the source of truth.
    on_disk = json.loads(store.read_text(encoding="utf-8"))
    assert "ayse_sister" in on_disk["relationships"]


# 6 ─ builds without FTS5 fall back to LIKE ──────────────────────────────────
def test_fts5_missing_falls_back_to_like(tmp_path, store, monkeypatch):
    monkeypatch.setattr(semantic_index, "_FTS5_AVAILABLE", False)
    idx = semantic_index.MemoryIndex(path=tmp_path / "fallback.db")
    try:
        assert idx._fts5 is False
        assert idx.sync() == 4
        hits = idx.search("brother", mode="keyword")
        assert _keys(hits) == ["relationships/kareem_brother"]
        assert idx.search("sister Ayse", mode="hybrid")[0]["entry_key"] == \
            "relationships/ayse_sister"
    finally:
        idx.close()


# 7 ─ stats counts by category ───────────────────────────────────────────────
def test_stats_counts_by_category(index):
    index.sync()
    stats = index.stats()
    assert stats["entries"] == 4
    assert stats["by_category"] == {
        "identity": 1, "preferences": 1, "relationships": 2}
    assert isinstance(stats["last_sync"], float)


# 8 ─ provenance defaults and updates ────────────────────────────────────────
def test_provenance_defaults_and_updates(index):
    index.sync()
    row = index.get("identity/name")
    assert row["source"] == "user" and row["confidence"] == 1.0

    assert index.set_provenance("identity/name", "import", 0.6) is True
    row = index.get("identity/name")
    assert row["source"] == "import" and row["confidence"] == 0.6
    assert index.search("Muhammad", mode="keyword")[0]["source"] == "import"
    assert index.set_provenance("identity/missing", "user") is False
