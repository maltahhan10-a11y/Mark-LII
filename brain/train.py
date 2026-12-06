"""Training: supervised fine-tuning on (what was said -> what to call).

The model is not learning English from scratch -- it could not, on this
hardware, in any reasonable time. It is learning one mapping, from a teacher
that already knows it, and the loss reflects that: tokens belonging to the
user's words are masked out, so the gradient only ever comes from the tool
call the model is meant to produce. Every unit of capacity goes to the part
that has to be right.

A run is expected to be interrupted -- this is a laptop, it closes. So the
loop checkpoints on a wall-clock interval rather than an epoch boundary,
and `resume` picks up the optimiser state as well as the weights.
"""
from __future__ import annotations

import json
import math
import time
from pathlib import Path

import mlx.core as mx
import mlx.nn as nn
import mlx.optimizers as optim
from mlx.utils import tree_flatten, tree_unflatten

from brain.model import Brain, Config

BASE_DIR = Path(__file__).resolve().parent.parent
RUN_DIR = BASE_DIR / "brain" / "runs"
CKPT = RUN_DIR / "brain.safetensors"
STATE = RUN_DIR / "state.json"


def encode_pairs(tok, rows, ctx: int) -> list[tuple[list[int], int]]:
    """(token ids, index where the answer starts) for each example."""
    ids = {s: tok.token_to_id(s) for s in ("<user>", "<call>", "<end>")}
    out = []
    for r in rows:
        said = tok.encode(r["say"]).ids
        call = tok.encode(json.dumps({"tool": r["tool"], "args": r["args"]},
                                     ensure_ascii=False)).ids
        seq = [ids["<user>"]] + said + [ids["<call>"]] + call + [ids["<end>"]]
        if len(seq) <= ctx:
            out.append((seq, len(said) + 2))     # +2: the two marker tokens
    return out


def batches(data, batch_size: int, ctx: int, pad: int, rng):
    order = list(range(len(data)))
    rng.shuffle(order)
    for i in range(0, len(order) - batch_size + 1, batch_size):
        chunk = [data[j] for j in order[i:i + batch_size]]
        width = max(len(s) for s, _ in chunk)
        x = [[pad] * width for _ in chunk]
        loss_mask = [[0.0] * width for _ in chunk]
        for b, (seq, start) in enumerate(chunk):
            x[b][:len(seq)] = seq
            # Only the answer earns gradient; the question is context.
            for t in range(start, len(seq)):
                loss_mask[b][t] = 1.0
        yield mx.array(x), mx.array(loss_mask)


def loss_fn(model, x, mask):
    logits, _ = model(x[:, :-1])
    targets, m = x[:, 1:], mask[:, 1:]
    ce = nn.losses.cross_entropy(
        logits.reshape(-1, logits.shape[-1]), targets.reshape(-1), reduction="none")
    m = m.reshape(-1)
    return (ce * m).sum() / mx.maximum(m.sum(), 1)


def train(epochs: int = 3, batch_size: int = 8, lr: float = 3e-4,
          ckpt_every: float = 300.0, resume: bool = True, log=print) -> dict:
    from brain import tokenizer as tk
    from brain.data import load as load_pairs

    RUN_DIR.mkdir(parents=True, exist_ok=True)
    tok = tk.load()
    cfg = Config(vocab_size=tok.get_vocab_size(), dim=768, n_layers=22,
                 n_heads=12, n_kv_heads=4)
    model = Brain(cfg)
    mx.eval(model.parameters())
    n = sum(v.size for _, v in tree_flatten(model.parameters()))

    rows = load_pairs()
    data = encode_pairs(tok, rows, cfg.ctx)
    if len(data) < batch_size:
        return {"ok": False, "error": f"only {len(data)} usable examples"}
    split = max(1, len(data) // 20)
    val, train_set = data[:split], data[split:]

    opt = optim.AdamW(learning_rate=lr, weight_decay=0.01)
    start_epoch = 0
    if resume and CKPT.exists() and STATE.exists():
        model.update(tree_unflatten(list(mx.load(str(CKPT)).items())))
        start_epoch = json.loads(STATE.read_text()).get("epoch", 0)
        log(f"resumed from epoch {start_epoch}")

    pad = tok.token_to_id("<pad>")
    step_fn = nn.value_and_grad(model, loss_fn)
    rng = __import__("random").Random(7)
    log(f"{n/1e6:.1f}M params | {len(train_set):,} train / {len(val):,} val examples")

    last_ckpt = time.time()
    hist = []
    for epoch in range(start_epoch, epochs):
        t0, seen, total = time.time(), 0, 0.0
        for x, m in batches(train_set, batch_size, cfg.ctx, pad, rng):
            loss, grads = step_fn(model, x, m)
            opt.update(model, grads)
            mx.eval(model.parameters(), opt.state)
            total += float(loss); seen += 1
            if time.time() - last_ckpt > ckpt_every:
                save(model, epoch); last_ckpt = time.time()
                log(f"  ...checkpoint (epoch {epoch}, step {seen}, loss {total/seen:.3f})")
        tr = total / max(seen, 1)

        vt, vn = 0.0, 0
        for x, m in batches(val, batch_size, cfg.ctx, pad, rng):
            vt += float(loss_fn(model, x, m)); vn += 1
        va = vt / max(vn, 1)
        hist.append({"epoch": epoch, "train": round(tr, 4), "val": round(va, 4),
                     "mins": round((time.time() - t0) / 60, 1)})
        log(f"epoch {epoch}: train {tr:.3f}  val {va:.3f}  "
            f"({hist[-1]['mins']} min)")
        save(model, epoch + 1)
    return {"ok": True, "params": n, "history": hist, "ckpt": str(CKPT)}


def save(model, epoch: int) -> None:
    RUN_DIR.mkdir(parents=True, exist_ok=True)
    mx.save_safetensors(str(CKPT), dict(tree_flatten(model.parameters())))
    STATE.write_text(json.dumps({"epoch": epoch, "at": time.time()}))


if __name__ == "__main__":
    import sys
    print(train(epochs=int(sys.argv[1]) if len(sys.argv) > 1 else 3))
