"""Hybrid retrieval index over the long-term memory store.

ADDITIVE layer: ``memory/long_term.json`` (owned by memory_manager.py) stays
the source of truth. This module keeps a SQLite mirror so recall can be
ranked instead of scanned:

  * keyword -- SQLite FTS5 with bm25 ranking when the build has FTS5,
               plain LIKE scoring otherwise (both paths are supported);
  * vector  -- character 3-gram cosine similarity computed in Python over the
               stored values. No model, no network, no new dependency, fully
               deterministic, and cheap at personal scale;
  * hybrid  -- reciprocal rank fusion of the two (the default).

Each entry carries provenance/confidence (``source='user'``, ``confidence=1.0``
for facts that predate this module) so future writers can record where a fact
came from. Nothing here is injected into a prompt; callers query it.

One SQLite connection guarded by one lock, like core/task_engine.py, so the
index is safe to share between the UI and background workers.
"""

from __future__ import annotations

import json
import math
import re
import sqlite3
import threading
import time
import unicodedata
from collections import Counter
from pathlib import Path

from . import memory_manager

_DEFAULT_INDEX_PATH = Path(__file__).resolve().parent / "memory_index.db"
_NGRAM = 3
_RRF_K = 60
_TOKEN_RE = re.compile(r"\w+", re.UNICODE)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS entries(
  entry_key TEXT PRIMARY KEY,
  category TEXT NOT NULL,
  key TEXT NOT NULL,
  value TEXT NOT NULL,
  updated TEXT DEFAULT '',
  source TEXT DEFAULT 'user',
  confidence REAL DEFAULT 1.0,
  indexed_at REAL
);
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT);
CREATE INDEX IF NOT EXISTS idx_entries_category ON entries(category);
"""

_FTS_SCHEMA = """
CREATE VIRTUAL TABLE IF NOT EXISTS entries_fts USING fts5(
  entry_key UNINDEXED, category, key, value
);
"""


def _fts5_available() -> bool:
    """True when this sqlite build can create an FTS5 table."""
    try:
        conn = sqlite3.connect(":memory:")
        try:
            conn.execute("CREATE VIRTUAL TABLE _probe USING fts5(x)")
            return True
        finally:
            conn.close()
    except sqlite3.Error:
        return False


# Module level so tests (and builds without FTS5) can flip it before
# constructing an index; each instance snapshots it in __init__.
_FTS5_AVAILABLE = _fts5_available()


def _tokens(text: str) -> list[str]:
    return _TOKEN_RE.findall((text or "").casefold())


def _fold(text: str) -> str:
    """Casefold and strip diacritics: 'Ayşe' and 'Ayse' should meet."""
    text = unicodedata.normalize("NFKD", (text or "").casefold())
    return "".join(ch for ch in text if not unicodedata.combining(ch))


def _ngrams(text: str) -> Counter:
    folded = " ".join(_fold(text).split())
    if not folded:
        return Counter()
    padded = f" {folded} "
    return Counter(padded[i:i + _NGRAM] for i in range(len(padded) - _NGRAM + 1))


def _cosine(a: Counter, b: Counter) -> float:
    if not a or not b:
        return 0.0
    dot = sum(count * b.get(gram, 0) for gram, count in a.items())
    norm_a = math.sqrt(sum(c * c for c in a.values()))
    norm_b = math.sqrt(sum(c * c for c in b.values()))
    if not norm_a or not norm_b:
        return 0.0
    return dot / (norm_a * norm_b)


class MemoryIndex:
    """SQLite-backed keyword + vector index over memory_manager's JSON store.

    ``path``        -- index database (default memory/memory_index.db)
    ``memory_path`` -- JSON store to mirror; defaults to memory_manager.MEMORY_PATH
                       (resolved on every sync, so monkeypatching works)
    """

    def __init__(self, path: Path | None = None, memory_path: Path | None = None):
        self.path = Path(path) if path is not None else _DEFAULT_INDEX_PATH
        self._memory_path = Path(memory_path) if memory_path is not None else None
        self._fts5 = _FTS5_AVAILABLE
        self._lock = threading.Lock()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(self.path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.executescript(_SCHEMA)
            if self._fts5:
                try:
                    self._conn.execute(_FTS_SCHEMA)
                except sqlite3.OperationalError:
                    # FTS5 was advertised but the build refuses it -- LIKE is fine.
                    self._fts5 = False
            self._conn.commit()

    # ── store access ──────────────────────────────────────────────────────
    @property
    def memory_path(self) -> Path:
        return self._memory_path or memory_manager.MEMORY_PATH

    def _load_memory(self) -> dict:
        """Read the JSON store without ever writing it.

        The default path goes through memory_manager.load_memory() so this
        module inherits its locking and error handling. An explicitly passed
        path is read directly because load_memory() only knows the module
        constant.
        """
        target = self.memory_path
        if target == memory_manager.MEMORY_PATH:
            return memory_manager.load_memory()
        if not Path(target).exists():
            return {}
        try:
            data = json.loads(Path(target).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    # ── index maintenance ────────────────────────────────────────────────
    def sync(self) -> int:
        """Mirror the JSON store into the index; returns the number of entries
        indexed. Idempotent: unchanged entries are left untouched, changed ones
        are re-indexed, entries deleted from the store are dropped."""
        memory = self._load_memory()
        current: dict[str, tuple[str, str, str, str]] = {}
        for category, items in memory.items():
            if not isinstance(items, dict):
                continue                      # skips 'sessions', which is a list
            for key, entry in items.items():
                value = memory_manager._entry_value(entry)
                if not value:
                    continue
                updated = str(entry.get("updated", "") or "") if isinstance(entry, dict) else ""
                current[f"{category}/{key}"] = (str(category), str(key), value, updated)

        now = time.time()
        with self._lock, self._conn:
            existing = {
                row["entry_key"]: (row["value"], row["updated"])
                for row in self._conn.execute(
                    "SELECT entry_key, value, updated FROM entries")
            }
            changed = [k for k, (_c, _k, v, u) in current.items()
                       if existing.get(k) != (v, u)]
            removed = [k for k in existing if k not in current]

            for entry_key in changed:
                category, key, value, updated = current[entry_key]
                self._conn.execute(
                    """INSERT INTO entries(entry_key, category, key, value,
                                           updated, source, confidence, indexed_at)
                       VALUES(?, ?, ?, ?, ?, 'user', 1.0, ?)
                       ON CONFLICT(entry_key) DO UPDATE SET
                         category=excluded.category, key=excluded.key,
                         value=excluded.value, updated=excluded.updated,
                         indexed_at=excluded.indexed_at""",
                    (entry_key, category, key, value, updated, now))
                if self._fts5:
                    self._conn.execute(
                        "DELETE FROM entries_fts WHERE entry_key = ?", (entry_key,))
                    self._conn.execute(
                        "INSERT INTO entries_fts(entry_key, category, key, value) "
                        "VALUES(?, ?, ?, ?)",
                        (entry_key, category, key, value))

            for entry_key in removed:
                self._conn.execute(
                    "DELETE FROM entries WHERE entry_key = ?", (entry_key,))
                if self._fts5:
                    self._conn.execute(
                        "DELETE FROM entries_fts WHERE entry_key = ?", (entry_key,))

            self._conn.execute(
                "INSERT INTO meta(key, value) VALUES('last_sync', ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (str(now),))
        return len(current)

    # ── retrieval ────────────────────────────────────────────────────────
    def search(self, query: str, limit: int = 8, mode: str = "hybrid") -> list[dict]:
        """Rank stored entries against ``query``.

        Modes: ``keyword`` (FTS5/bm25 or LIKE), ``vector`` (3-gram cosine),
        ``hybrid`` (reciprocal rank fusion, default). Empty queries and
        limit <= 0 return [].
        """
        if limit <= 0 or not (query or "").strip():
            return []
        if mode == "keyword":
            ranked = self._keyword_ranked(query, limit)
        elif mode == "vector":
            ranked = self._vector_ranked(query, limit)
        elif mode == "hybrid":
            ranked = self._hybrid_ranked(query, limit)
        else:
            raise ValueError(f"unknown search mode: {mode!r}")

        results = []
        for entry_key, score in ranked[:limit]:
            row = self.get(entry_key)
            if row is None:
                continue
            row["score"] = round(score, 6)
            results.append(row)
        return results

    def _keyword_ranked(self, query: str, limit: int) -> list[tuple[str, float]]:
        tokens = _tokens(query)
        if not tokens:
            return []
        if self._fts5:
            match = " OR ".join(f'"{t}"' for t in tokens)
            sql = ("SELECT entries_fts.entry_key AS k, bm25(entries_fts) AS r "
                   "FROM entries_fts JOIN entries "
                   "ON entries.entry_key = entries_fts.entry_key "
                   "WHERE entries_fts MATCH ? ORDER BY r LIMIT ?")
            with self._lock:
                try:
                    rows = self._conn.execute(sql, (match, limit)).fetchall()
                except sqlite3.OperationalError:
                    rows = []
            return [(row["k"], -float(row["r"] or 0.0)) for row in rows]

        # No FTS5: score LIKE matches in Python. Personal-scale, so scanning
        # every entry is cheap and keeps the fallback dependency-free.
        with self._lock:
            rows = self._conn.execute(
                "SELECT entry_key, category, key, value FROM entries").fetchall()
        scored = []
        for row in rows:
            value, key, category = (
                _fold(row["value"]), _fold(row["key"]), _fold(row["category"]))
            score = 0.0
            for token in tokens:
                token = _fold(token)
                if token in value:
                    score += 3.0
                if token in key:
                    score += 2.0
                if token in category:
                    score += 1.0
            if score > 0:
                scored.append((row["entry_key"], score))
        scored.sort(key=lambda item: (-item[1], item[0]))
        return scored[:limit]

    def _vector_ranked(self, query: str, limit: int) -> list[tuple[str, float]]:
        query_grams = _ngrams(query)
        if not query_grams:
            return []
        with self._lock:
            rows = self._conn.execute(
                "SELECT entry_key, key, value FROM entries").fetchall()
        scored = []
        for row in rows:
            # The key is part of the document: "home_city: Riyadh" should match
            # a query about the city, and key names are cheap semantic labels.
            # Measured on research/memory-evals (22 synthetic queries): hit@1
            # 0.45 -> 0.65 when the key is included.
            document = f'{row["key"]} {row["value"]}'
            similarity = _cosine(query_grams, _ngrams(document))
            if similarity > 0:
                scored.append((row["entry_key"], similarity))
        scored.sort(key=lambda item: (-item[1], item[0]))
        return scored[:limit]

    def _hybrid_ranked(self, query: str, limit: int) -> list[tuple[str, float]]:
        depth = max(limit * 4, 16)
        keyword = self._keyword_ranked(query, depth)
        vector = self._vector_ranked(query, depth)
        if not keyword and not vector:
            return []
        fused: dict[str, float] = {}
        for ranked in (keyword, vector):
            for rank, (entry_key, _score) in enumerate(ranked):
                fused[entry_key] = fused.get(entry_key, 0.0) + 1.0 / (_RRF_K + rank + 1)
        best_vector = dict(vector)
        ordered = sorted(
            fused.items(),
            key=lambda item: (-item[1], -best_vector.get(item[0], 0.0), item[0]))
        return ordered[:limit]

    # ── entries ─────────────────────────────────────────────────────────
    def get(self, entry_key: str) -> dict | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM entries WHERE entry_key = ?", (entry_key,)).fetchone()
        return dict(row) if row else None

    def forget(self, entry_key: str) -> bool:
        """Drop one entry from the INDEX only.

        long_term.json remains the source of truth: delete there too (for
        example memory_manager.forget(key, category)), otherwise the next
        sync() re-adds the entry.
        """
        with self._lock, self._conn:
            cursor = self._conn.execute(
                "DELETE FROM entries WHERE entry_key = ?", (entry_key,))
            if self._fts5:
                self._conn.execute(
                    "DELETE FROM entries_fts WHERE entry_key = ?", (entry_key,))
            return cursor.rowcount > 0

    def set_provenance(self, entry_key: str, source: str,
                       confidence: float = 1.0) -> bool:
        """Record where a fact came from (e.g. 'user', 'session', 'import')."""
        confidence = max(0.0, min(1.0, float(confidence)))
        with self._lock, self._conn:
            cursor = self._conn.execute(
                "UPDATE entries SET source = ?, confidence = ? WHERE entry_key = ?",
                (str(source), confidence, entry_key))
            return cursor.rowcount > 0

    def stats(self) -> dict:
        with self._lock:
            total = self._conn.execute("SELECT COUNT(*) FROM entries").fetchone()[0]
            by_category = {
                row[0]: row[1] for row in self._conn.execute(
                    "SELECT category, COUNT(*) FROM entries "
                    "GROUP BY category ORDER BY category")
            }
            row = self._conn.execute(
                "SELECT value FROM meta WHERE key = 'last_sync'").fetchone()
        return {
            "entries": total,
            "by_category": by_category,
            "last_sync": float(row[0]) if row else None,
        }

    def close(self) -> None:
        with self._lock:
            self._conn.close()
