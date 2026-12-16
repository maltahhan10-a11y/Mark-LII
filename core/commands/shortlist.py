"""Which 5 to 10 skills a sentence could mean.

Word and letter overlap with each skill's phrases, nudged by what usually
follows the last command in the user's own log. No model, about a millisecond.
"""
from __future__ import annotations

import functools
import math
import re
from collections import Counter

from core.commands import registry

_SMALL = frozenset("a an the my me i to of on in at for is it its it's this that and please can you could would jarvis hey do did does".split())
WANT = 8


def words(text: str) -> list[str]:
    return re.findall(r"[^\W_]+(?:'[^\W_]+)?", str(text or "").lower())


def _bits(text: str) -> Counter:
    """Words (small ones count less) and four-letter pieces, so "quieter" still meets "quiet"."""
    out: Counter = Counter()
    for w in words(text):
        out["w:" + w] += 0.25 if w in _SMALL else 1.0
        if w not in _SMALL and len(w) > 3:
            padded = f"<{w}>"
            for i in range(len(padded) - 3):
                out["g:" + padded[i:i + 4]] += 0.35
    return out


@functools.lru_cache(1)
def _table():
    rows, seen = [], Counter()
    for s in registry.skills().values():
        for phrase in (*s.examples, s.about, s.name.replace("_", " ")):
            b = _bits(phrase)
            rows.append((s.name, b))
            seen.update(b.keys())
    n = len(rows)
    idf = {k: math.log(1 + n / c) for k, c in seen.items()}
    out = []
    for name, b in rows:
        v = {k: c * idf[k] for k, c in b.items()}
        out.append((name, v, math.sqrt(sum(x * x for x in v.values())) or 1.0))
    return out, idf


def scores(text: str, usual_next: dict[str, float] | None = None) -> list[tuple[str, float]]:
    table, idf = _table()
    q = {k: c * idf.get(k, 4.0) for k, c in _bits(text).items()}
    size = math.sqrt(sum(x * x for x in q.values())) or 1.0
    best: dict[str, float] = {}
    for name, v, norm in table:
        dot = sum(x * v[k] for k, x in q.items() if k in v)
        sc = dot / (size * norm)
        if sc > best.get(name, 0.0):
            best[name] = sc
    for name, p in (usual_next or {}).items():
        best[name] = best.get(name, 0.0) + 0.12 * p
    return sorted(best.items(), key=lambda r: -r[1])


def pick(text: str, usual_next: dict[str, float] | None = None, want: int = WANT) -> list[registry.Skill]:
    names = [n for n, s in scores(text, usual_next)[:want] if s > 0]
    if "big_task" not in names:
        names.append("big_task")
    return [registry.skills()[n] for n in names]
