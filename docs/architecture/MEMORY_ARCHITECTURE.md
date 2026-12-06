# Memory architecture

## Source of truth (unchanged)
`memory/long_term.json` via `memory/memory_manager.py`: categories identity/preferences/projects/relationships/wishes/notes (entries `{value, updated}`) + `sessions[]`. Prompt budget: identity in full + ≤900 chars recency core + ≤420-char key index; `recall_memory` fetches the rest. 200K-char runaway guard on disk.

## Hybrid retrieval (Phase 8a, additive)
`memory/semantic_index.py` mirrors the JSON into SQLite (`memory/memory_index.db`, gitignored):
- keyword: FTS5 + bm25 (LIKE fallback if a SQLite build lacks FTS5);
- vector: diacritic-folded character 3-gram cosine (deterministic, no model, no network);
- hybrid: reciprocal-rank fusion (default);
- provenance: `source`/`confidence` per entry (`set_provenance`), defaults user/1.0.

`memory_manager.search_memory()` keeps its lexical scan and merges index hits it missed (deduped, lowest priority). Index failure degrades silently; the cached index invalidates on every memory save, so recall never serves a forgotten fact.

## Layers (target, brief)
identity (prompt core) · episodic (sessions/journal) · semantic (long_term facts) · project (projects category + journal) · procedural (skills, Phase 9). Vector embeddings / knowledge graph remain future work, evaluated only if the n-gram + FTS5 baseline measurably fails.

## Risks / limits
Personal scale only (whole-store scan on sync); the vector space is lexical n-grams, not semantics from a model; no temporal reasoning beyond `updated` dates yet.
