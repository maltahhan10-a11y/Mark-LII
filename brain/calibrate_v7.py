"""Write router_format.json for a v7 adapter and pick its confidence threshold.

The threshold is chosen on held-out data (brain/ft7/valid.jsonl): the lowest
confidence at which the calls the router would act on are >= 98.5% right.
Lower is faster (more answered locally); the floor keeps wrong fires rare.

    python -m brain.calibrate_v7 <adapter_dir> <base_model> [n_valid]
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

os.environ.setdefault("HF_HUB_OFFLINE", "1")


def main(adapter: str, base: str, n: int = 700) -> dict:
    from mlx_lm import load

    from brain.fastpath import FORMAT_FILE, SYSTEM, FastRouter, brace_ids, decode_call
    ad = Path(adapter)
    names = json.loads((Path(__file__).resolve().parent / "ft7" / "names.json").read_text())
    model, tok = load(base, adapter_path=str(ad))
    fmt = {"format": "compact-v7", "base": base, "system": SYSTEM, "names": names,
           "brace": brace_ids(tok), "threshold": 0.6}
    fr = FastRouter(model, tok, fmt)
    fr.route("warm up")
    rows = [json.loads(l) for l in (Path(__file__).resolve().parent / "ft7" / "valid.jsonl").open()][:n]
    scored, lat = [], []
    for r in rows:
        said, want = r["messages"][1]["content"], decode_call(r["messages"][2]["content"])
        t0 = time.perf_counter(); got = fr.route(said); lat.append((time.perf_counter() - t0) * 1000)
        if not got or not want:
            continue
        right = got["tool"] == want[0] and got["args"].get("action") == want[1].get("action")
        scored.append((got["confidence"], right, got["tool"] != "none", want[0] != "none"))
    acc = sum(r for _c, r, _a, _b in scored) / max(1, len(scored))
    best = 0.95
    for t in [x / 100 for x in range(30, 96)]:
        acted = [(c, r) for c, r, is_call, _w in scored if is_call and c >= t]
        if acted and sum(r for _c, r in acted) / len(acted) >= 0.985:
            best = t
            break
    fmt["threshold"] = best
    (ad / FORMAT_FILE).write_text(json.dumps(fmt), encoding="utf-8")
    lat.sort()
    out = {"adapter": ad.name, "valid_exact_acc": round(acc * 100, 1), "threshold": best,
           "p50_ms": round(lat[len(lat) // 2], 1), "p95_ms": round(lat[int(len(lat) * .95)], 1), "n": len(scored)}
    print(json.dumps(out))
    return out


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2], int(sys.argv[3]) if len(sys.argv) > 3 else 700)
