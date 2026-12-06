"""The unattended run: data, tokenizer, training, evaluation, report.

Written to be started and left. A laptop closes, Wi-Fi drops, a quota runs
out at 3 a.m.; none of those should cost the whole night. So every phase is
resumable, every phase writes its state to disk before moving on, and the
run keeps a log that says what happened rather than what was attempted.

The phases, in order, because each needs the last:

  1. data       -- more phrasings per tool, then the negatives. Repeated
                   passes are cheap: the archive deduplicates, so a second
                   pass only keeps what the first did not think of.
  2. tokenizer  -- refitted once the corpus is final, because a vocabulary
                   fitted to a tenth of the data wastes most of its slots.
  3. train      -- with early stopping on held-out loss. At 150M parameters
                   against a corpus this size the model *will* overfit; the
                   question is only whether we stop before it does.
  4. evaluate   -- routing accuracy and latency on data never trained on,
                   which is the only number that means anything.

Run:  caffeinate -i venv/bin/python -m brain.overnight
"""
from __future__ import annotations

import json
import time
import traceback
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
RUN_DIR = BASE_DIR / "brain" / "runs"
LOG = RUN_DIR / "overnight.log"
PROGRESS = RUN_DIR / "progress.json"
REPORT = RUN_DIR / "report.md"

TARGET_PAIRS = 18_000      # enough variety to be worth 150M parameters
DATA_PASSES = 6            # phrasing passes over all 261 tool/action targets


def log(msg: str) -> None:
    line = f"[{time.strftime('%H:%M:%S')}] {msg}"
    print(line, flush=True)
    RUN_DIR.mkdir(parents=True, exist_ok=True)
    with LOG.open("a", encoding="utf-8") as fh:
        fh.write(line + "\n")


def _progress() -> dict:
    try:
        return json.loads(PROGRESS.read_text())
    except Exception:
        return {}


def _mark(phase: str, **info) -> None:
    p = _progress()
    p[phase] = {"done": True, "at": time.time(), **info}
    RUN_DIR.mkdir(parents=True, exist_ok=True)
    PROGRESS.write_text(json.dumps(p, indent=2))


# ── phases ──────────────────────────────────────────────────────────────────

def phase_data() -> dict:
    from brain.data import PAIRS, generate, generate_negatives, load

    have = len(load())
    log(f"phase 1/4 data — starting from {have:,} pairs, target {TARGET_PAIRS:,}")

    for p in range(DATA_PASSES):
        if len(load()) >= TARGET_PAIRS:
            log(f"  target reached, stopping early")
            break
        try:
            r = generate(log=lambda m: None)
            log(f"  phrasing pass {p + 1}/{DATA_PASSES}: +{r['added']} "
                f"({r['failed']} failed) -> {len(load()):,} total")
            if r["added"] == 0 and r["failed"] > r["jobs"] * 0.5:
                log("  teacher is refusing every call — stopping data phase")
                break
        except Exception as exc:
            log(f"  phrasing pass {p + 1} aborted: {str(exc)[:120]}")
            break

    try:
        r = generate_negatives(rounds=4, log=lambda m: None)
        log(f"  negatives: +{r['added']} ({r['failed']} failed)")
    except Exception as exc:
        log(f"  negatives aborted: {str(exc)[:120]}")

    rows = load()
    neg = sum(1 for r in rows if r["tool"] == "none")
    log(f"phase 1 done — {len(rows):,} pairs ({neg:,} negatives, "
        f"{neg / max(len(rows), 1) * 100:.0f}%)")
    _mark("data", pairs=len(rows), negatives=neg)
    return {"pairs": len(rows), "negatives": neg}


def phase_tokenizer() -> dict:
    from brain import tokenizer as tk

    log("phase 2/4 tokenizer — refitting on the full corpus")
    r = tk.train(vocab_size=16_000)
    log(f"phase 2 done — vocab {r['vocab']:,} from {r['lines']:,} lines")
    _mark("tokenizer", **{k: v for k, v in r.items() if k != "path"})
    return r


def phase_train(max_hours: float = 8.0) -> dict:
    """Train with early stopping, inside a wall-clock budget."""
    import mlx.core as mx
    import mlx.nn as nn
    import mlx.optimizers as optim
    from mlx.utils import tree_flatten

    from brain import tokenizer as tk
    from brain.data import load as load_pairs
    from brain.model import Brain, Config
    from brain.train import batches, encode_pairs, loss_fn, save

    log(f"phase 3/4 train — budget {max_hours}h, early stopping on val loss")
    tok = tk.load()
    cfg = Config(vocab_size=tok.get_vocab_size(), dim=768, n_layers=22,
                 n_heads=12, n_kv_heads=4)
    model = Brain(cfg)
    mx.eval(model.parameters())
    n = sum(v.size for _, v in tree_flatten(model.parameters()))

    rows = load_pairs()
    data = encode_pairs(tok, rows, cfg.ctx)
    import random
    random.Random(11).shuffle(data)
    cut = max(1, len(data) // 10)
    val, train_set = data[:cut], data[cut:]
    log(f"  {n / 1e6:.1f}M params | {len(train_set):,} train / {len(val):,} val")

    opt = optim.AdamW(learning_rate=3e-4, weight_decay=0.05)
    step_fn = nn.value_and_grad(model, loss_fn)
    pad = tok.token_to_id("<pad>")
    rng = random.Random(7)

    best, patience, waited, hist = float("inf"), 3, 0, []
    deadline = time.time() + max_hours * 3600
    for epoch in range(40):
        if time.time() > deadline:
            log("  time budget reached")
            break
        t0, tot, seen = time.time(), 0.0, 0
        for x, m in batches(train_set, 8, cfg.ctx, pad, rng):
            loss, grads = step_fn(model, x, m)
            opt.update(model, grads)
            mx.eval(model.parameters(), opt.state)
            tot += float(loss); seen += 1
            if time.time() > deadline:
                break
        vt, vn = 0.0, 0
        for x, m in batches(val, 8, cfg.ctx, pad, rng):
            vt += float(loss_fn(model, x, m)); vn += 1
        tr, va = tot / max(seen, 1), vt / max(vn, 1)
        hist.append({"epoch": epoch, "train": round(tr, 4), "val": round(va, 4),
                     "mins": round((time.time() - t0) / 60, 1)})
        log(f"  epoch {epoch}: train {tr:.3f}  val {va:.3f}  ({hist[-1]['mins']} min)")

        if va < best - 1e-3:
            best, waited = va, 0
            save(model, epoch + 1)             # only ever keep the best
            log(f"    ...best so far, checkpointed")
        else:
            waited += 1
            if waited >= patience:
                log(f"  val loss stopped improving {patience} epochs ago — stopping")
                break
    _mark("train", params=n, best_val=round(best, 4), epochs=len(hist))
    return {"params": n, "best_val": best, "history": hist}


def phase_eval() -> dict:
    """Routing accuracy on examples the model never trained on."""
    import random

    from brain.data import load as load_pairs
    from brain.router import Router

    log("phase 4/4 evaluate")
    rows = load_pairs()
    random.Random(11).shuffle(rows)
    held = rows[:max(1, len(rows) // 10)]      # same split as training

    r = Router()
    if not r.load():
        log(f"  cannot evaluate: {r.error}")
        return {"ok": False, "error": r.error}

    right = wrong = declined = 0
    neg_right = neg_wrong = 0
    lat = []
    for row in held[:400]:
        t0 = time.perf_counter()
        out = r.route(row["say"])
        lat.append((time.perf_counter() - t0) * 1000)
        want_none = row["tool"] == "none"
        if out is None:
            if want_none: neg_right += 1
            else: declined += 1
        elif want_none:
            neg_wrong += 1                      # fired a tool on conversation
        elif out["tool"] == row["tool"]:
            right += 1
        else:
            wrong += 1

    n = right + wrong + declined
    acc = right / max(n, 1) * 100
    lat.sort()
    res = {"ok": True, "commands": n, "correct": right, "wrong": wrong,
           "declined": declined, "accuracy": round(acc, 1),
           "negatives": neg_right + neg_wrong, "negatives_held": neg_right,
           "false_fire": neg_wrong,
           "p50_ms": round(lat[len(lat) // 2], 1) if lat else 0,
           "p95_ms": round(lat[int(len(lat) * 0.95)], 1) if lat else 0}
    log(f"  commands: {right}/{n} correct ({acc:.1f}%), {wrong} wrong, {declined} deferred")
    log(f"  negatives: {neg_right}/{neg_right + neg_wrong} correctly refused, "
        f"{neg_wrong} false fires")
    log(f"  latency: p50 {res['p50_ms']} ms, p95 {res['p95_ms']} ms")
    _mark("eval", **res)
    return res


def write_report(results: dict) -> None:
    d, t, tr, ev = (results.get(k) or {} for k in ("data", "tokenizer", "train", "eval"))
    lines = [
        "# Local model — overnight run",
        f"\nFinished {time.strftime('%Y-%m-%d %H:%M')}.\n",
        "## Corpus",
        f"- {d.get('pairs', 0):,} examples, {d.get('negatives', 0):,} of them deliberately unroutable",
        f"- vocabulary {t.get('vocab', 0):,}",
        "\n## Model",
        f"- {tr.get('params', 0) / 1e6:.1f}M parameters",
        f"- best held-out loss {tr.get('best_val', float('nan')):.3f} after {tr.get('epochs', 0)} epochs",
        "\n## What it actually does",
    ]
    if ev.get("ok"):
        lines += [
            f"- **{ev['accuracy']}%** of commands routed to the right tool "
            f"({ev['correct']}/{ev['commands']})",
            f"- {ev['wrong']} wrong, {ev['declined']} handed to Gemini rather than guessed",
            f"- {ev['negatives_held']}/{ev['negatives']} conversational lines correctly refused"
            f" — {ev['false_fire']} false fires",
            f"- latency p50 **{ev['p50_ms']} ms**, p95 {ev['p95_ms']} ms "
            f"(a Gemini round trip is ~500 ms)",
        ]
    else:
        lines.append(f"- evaluation did not run: {ev.get('error')}")
    lines += ["\n## Log", f"`{LOG}`"]
    REPORT.write_text("\n".join(lines), encoding="utf-8")
    log(f"report written -> {REPORT}")


def main(max_hours: float = 8.0) -> None:
    RUN_DIR.mkdir(parents=True, exist_ok=True)
    log("=" * 58)
    log("overnight run starting")
    done = _progress()
    results = {}
    for name, fn in (("data", phase_data), ("tokenizer", phase_tokenizer),
                     ("train", lambda: phase_train(max_hours)), ("eval", phase_eval)):
        if done.get(name, {}).get("done") and name != "eval":
            log(f"phase {name}: already done, skipping (delete progress.json to redo)")
            results[name] = done[name]
            continue
        try:
            results[name] = fn()
        except Exception as exc:
            log(f"phase {name} FAILED: {exc}")
            log(traceback.format_exc()[:1200])
            if name in ("data", "tokenizer"):
                log("cannot continue without it — stopping")
                break
    write_report(results)
    log("overnight run complete")


if __name__ == "__main__":
    import sys
    main(float(sys.argv[1]) if len(sys.argv) > 1 else 8.0)
