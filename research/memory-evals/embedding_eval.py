"""Retrieval eval: FTS5 / char-3-gram / nomic embeddings on a small fixture.

Answers the Phase 8 open question: "does a real embedding model beat the
deterministic FTS5 + 3-gram baseline enough to justify the dependency?"

Not a benchmark. 22 answerable + 2 no-answer synthetic queries, one machine,
one run; treat differences smaller than a few queries as noise.

Usage (LM Studio must serve the embedding model on :1234):
    ./venv/bin/python research/memory-evals/embedding_eval.py
"""

from __future__ import annotations

import json
import statistics
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from memory.semantic_index import MemoryIndex, _cosine, _ngrams, _fold  # noqa: E402

HERE = Path(__file__).resolve().parent
FIXTURE = HERE / "fixture_memory.json"
QUERIES = HERE / "queries.json"
OUT = HERE / "embedding-eval-2026-12-06.json"
EMBED_URL = "http://127.0.0.1:1234/v1/embeddings"
EMBED_MODEL = "text-embedding-nomic-embed-text-v1.5"
TOPK = 10


# ── data ────────────────────────────────────────────────────────────────
def load_entries() -> dict[str, dict]:
    data = json.loads(FIXTURE.read_text(encoding="utf-8"))
    entries = {}
    for category, items in data.items():
        if not isinstance(items, dict):
            continue
        for key, entry in items.items():
            entries[f"{category}/{key}"] = {
                "category": category,
                "key": key,
                "value": entry["value"],
            }
    return entries


def embed(texts: list[str]) -> list[list[float]]:
    payload = json.dumps({"model": EMBED_MODEL, "input": texts}).encode()
    req = urllib.request.Request(
        EMBED_URL, data=payload, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=120) as resp:
        body = json.loads(resp.read())
    return [item["embedding"] for item in body["data"]]


def cosine_dense(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b))  # both L2-normalised


# ── rankers ─────────────────────────────────────────────────────────────
def rank_ngram(query: str, entries: dict[str, dict], *, with_key: bool) -> list[str]:
    q = _ngrams(_fold(query))
    scored = []
    for entry_key, entry in entries.items():
        text = f"{entry['key']} {entry['value']}" if with_key else entry["value"]
        score = _cosine(q, _ngrams(_fold(text)))
        if score > 0:
            scored.append((entry_key, score))
    scored.sort(key=lambda item: (-item[1], item[0]))
    return [k for k, _ in scored]


def rrf(*ranked_lists: list[str], depth: int = 40) -> list[str]:
    fused: dict[str, float] = {}
    for ranked in ranked_lists:
        for rank, key in enumerate(ranked[:depth]):
            fused[key] = fused.get(key, 0.0) + 1.0 / (60 + rank + 1)
    return [k for k, _ in sorted(fused.items(), key=lambda i: (-i[1], i[0]))]


def rank_embed(query_vec, entry_keys, entry_vecs) -> list[str]:
    scored = [(key, cosine_dense(query_vec, entry_vecs[key])) for key in entry_keys]
    scored.sort(key=lambda item: (-item[1], item[0]))
    return [k for k, _ in scored]


# ── metrics ─────────────────────────────────────────────────────────────
def score(rankings: dict[str, list[str]], queries: list[dict]) -> dict:
    hits1 = hits3 = mrr = 0.0
    answerable = [q for q in queries if q["expect"]]
    per_bucket: dict[str, list[float]] = {}
    for query in answerable:
        ranked = rankings[query["q"]]
        expected = set(query["expect"])
        rank = next((i + 1 for i, key in enumerate(ranked) if key in expected), None)
        hits1 += 1 if rank == 1 else 0
        hits3 += 1 if rank and rank <= 3 else 0
        mrr += 1.0 / rank if rank else 0.0
        per_bucket.setdefault(query["bucket"], []).append(1.0 if rank == 1 else 0.0)
    n = len(answerable)
    return {
        "hit@1": round(hits1 / n, 3),
        "hit@3": round(hits3 / n, 3),
        "mrr@10": round(mrr / n, 3),
        "per_bucket_hit@1": {b: round(sum(v) / len(v), 3) for b, v in per_bucket.items()},
    }


def main() -> int:
    entries = load_entries()
    queries = json.loads(QUERIES.read_text(encoding="utf-8"))["queries"]
    entry_keys = list(entries)

    # production index over a throwaway db
    index = MemoryIndex(path=HERE / ".tmp_index.db", memory_path=FIXTURE)
    index.sync()

    # embeddings
    doc_keyed = [f"search_document: {e['category']}: {e['key']}: {e['value']}" for e in entries.values()]
    doc_value = [f"search_document: {e['value']}" for e in entries.values()]
    t0 = time.perf_counter()
    vec_keyed = dict(zip(entry_keys, embed(doc_keyed)))
    vec_value = dict(zip(entry_keys, embed(doc_value)))
    index_ms = (time.perf_counter() - t0) * 1000
    dims = len(next(iter(vec_keyed.values())))

    methods = {
        "keyword (FTS5/bm25)": None,
        "vector 3-gram value-only (old)": None,
        "vector 3-gram key+value (now prod)": None,
        "hybrid (production)": None,
        "hybrid (embed key+value)": None,
        "embed (nomic, value)": None,
        "embed (nomic, key+value)": None,
    }
    rankings: dict[str, dict[str, list[str]]] = {m: {} for m in methods}
    latencies: dict[str, list[float]] = {m: [] for m in methods}
    embed_http_ms: list[float] = []

    for query in queries:
        q = query["q"]
        t = time.perf_counter()
        kw = [r["entry_key"] for r in index.search(q, limit=TOPK, mode="keyword")]
        latencies["keyword (FTS5/bm25)"].append(time.perf_counter() - t)

        t = time.perf_counter()
        vec = [r["entry_key"] for r in index.search(q, limit=TOPK, mode="vector")]
        latencies["vector 3-gram key+value (now prod)"].append(time.perf_counter() - t)

        t = time.perf_counter()
        vec_old = rank_ngram(q, entries, with_key=False)[:TOPK]
        latencies["vector 3-gram value-only (old)"].append(time.perf_counter() - t)

        t = time.perf_counter()
        hyb = [r["entry_key"] for r in index.search(q, limit=TOPK, mode="hybrid")]
        latencies["hybrid (production)"].append(time.perf_counter() - t)

        t = time.perf_counter()
        qv = embed([f"search_query: {q}"])[0]
        embed_http_ms.append((time.perf_counter() - t) * 1000)

        t = time.perf_counter()
        emb_value = rank_embed(qv, entry_keys, vec_value)[:TOPK]
        latencies["embed (nomic, value)"].append(time.perf_counter() - t)

        t = time.perf_counter()
        emb_kv = rank_embed(qv, entry_keys, vec_keyed)[:TOPK]
        latencies["embed (nomic, key+value)"].append(time.perf_counter() - t)

        t = time.perf_counter()
        hyb_emb = rrf(kw, emb_kv)[:TOPK]
        latencies["hybrid (embed key+value)"].append(time.perf_counter() - t)

        for name, ranked in (
            ("keyword (FTS5/bm25)", kw),
            ("vector 3-gram value-only (old)", vec_old),
            ("vector 3-gram key+value (now prod)", vec),
            ("hybrid (production)", hyb),
            ("embed (nomic, value)", emb_value),
            ("embed (nomic, key+value)", emb_kv),
            ("hybrid (embed key+value)", hyb_emb),
        ):
            rankings[name][q] = ranked

    report = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "embedding_model": EMBED_MODEL,
        "embedding_dims": dims,
        "embedding_index_ms": round(index_ms, 1),
        "entries": len(entries),
        "queries": len(queries),
        "answerable": sum(1 for q in queries if q["expect"]),
        "methods": {},
    }

    print(f"{'method':30s} {'hit@1':>6s} {'hit@3':>6s} {'mrr':>6s} {'p50 ms':>8s}  per-bucket hit@1")
    for name in methods:
        metrics = score(rankings[name], queries)
        p50 = statistics.median(latencies[name]) * 1000
        report["methods"][name] = {**metrics, "p50_ms": round(p50, 2)}
        buckets = " ".join(f"{b}={v:.2f}" for b, v in metrics["per_bucket_hit@1"].items())
        print(f"{name:30s} {metrics['hit@1']:6.3f} {metrics['hit@3']:6.3f} "
              f"{metrics['mrr@10']:6.3f} {p50:8.2f}  {buckets}")

    report["embed_query_http_ms_p50"] = round(statistics.median(embed_http_ms), 2)
    print(f"\nembedding HTTP round trip per query: p50 {report['embed_query_http_ms_p50']:.1f} ms")

    # no-answer behaviour: does anything get returned at all?
    no_answer = [q for q in queries if not q["expect"]]
    report["no_answer_returns_anything"] = {
        name: any(rankings[name][q["q"]] for q in no_answer) for name in methods
    }
    print("\nno-answer queries return a non-empty list?",
          report["no_answer_returns_anything"])

    report["per_query_top3"] = {
        name: {q["q"]: rankings[name][q["q"]][:3] for q in queries}
        for name in ("keyword (FTS5/bm25)", "vector 3-gram key+value (now prod)",
                     "embed (nomic, key+value)")
    }

    OUT.write_text(json.dumps(report, indent=2), encoding="utf-8")
    index.close()
    (HERE / ".tmp_index.db").unlink(missing_ok=True)
    print(f"\nwrote {OUT.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
