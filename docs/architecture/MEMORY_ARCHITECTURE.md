# Memory architecture

## Source of truth (unchanged)
`memory/long_term.json` via `memory/memory_manager.py`: categories identity/preferences/projects/relationships/wishes/notes (entries `{value, updated}`) + `sessions[]`. Prompt budget: identity in full + ≤900 chars recency core + ≤420-char key index; `recall_memory` fetches the rest. 200K-char runaway guard on disk.

## Hybrid retrieval (Phase 8a, additive)
`memory/semantic_index.py` mirrors the JSON into SQLite (`memory/memory_index.db`, gitignored):
- keyword: FTS5 + bm25 (LIKE fallback if a SQLite build lacks FTS5);
- vector: diacritic-folded character 3-gram cosine over `key + value` (the key is a cheap semantic label; including it measured hit@1 0.45 → 0.65 on `research/memory-evals/`), deterministic, no model, no network;
- hybrid: reciprocal-rank fusion (default);
- provenance: `source`/`confidence` per entry (`set_provenance`), defaults user/1.0.

`memory_manager.search_memory()` keeps its lexical scan and merges index hits it missed (deduped, lowest priority). Index failure degrades silently; the cached index invalidates on every memory save, so recall never serves a forgotten fact.

## Layers (target, brief)
identity (prompt core) · episodic (sessions/journal) · semantic (long_term facts) · project (projects category + journal) · procedural (skills, Phase 9). Vector embeddings / knowledge graph remain future work: measured 2026-12-06 (`research/memory-evals/`) embeddings beat the shipped key-aware hybrid by ~3 of 20 queries — inside noise — at +16 ms/query and a model dependency, so they stay optional. A multilingual model is required before any Arabic retrieval claim: every retriever, including nomic v1.5, scored 0 on the Arabic queries.

## Risks / limits
Personal scale only (whole-store scan on sync); the vector space is lexical n-grams, not semantics from a model; no temporal reasoning beyond `updated` dates yet. Ranking has no similarity floor, so an unknown fact still returns the nearest entry — abstention needs an explicit threshold (see `MEMORY_RESEARCH.md` §3.5).
