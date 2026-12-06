#!/bin/zsh
# v7: compact format, no catalogue, two bases, calibrated, benchmarked, deployed only on a win.
set -e
cd /Users/mohammadaltahhan/Mark-LII
export HF_HUB_OFFLINE=1
LOG=brain/runs/v7_chain.log
say() { echo "[$(date +%H:%M)] $*" >> $LOG; }

say "waiting for AC power (Low Power Mode throttles the GPU on battery)"
until pmset -g batt | grep -q "AC Power"; do sleep 60; done
say "on AC power -- starting"

train() {   # name base layers lr iters
  rm -rf brain/adapters_v7_$1
  say "training $1 on $2 ($3 layers, lr $4, $5 iters)"
  caffeinate -i venv/bin/python -u -m mlx_lm lora --model $2 --train --data brain/ft7 \
    --iters $5 --batch-size 16 --num-layers $3 --max-seq-length 128 --learning-rate $4 \
    --mask-prompt --steps-per-eval 500 --val-batches 20 --save-every 500 \
    --adapter-path brain/adapters_v7_$1 >> brain/runs/lora_v7_$1.log 2>&1
  [ -f brain/adapters_v7_$1/adapters.safetensors ] || { say "$1 produced no adapter"; exit 1; }
  grep "Val loss" brain/runs/lora_v7_$1.log | tail -1 >> $LOG
  venv/bin/python -u -m brain.calibrate_v7 brain/adapters_v7_$1 $2 700 >> $LOG 2>&1
  venv/bin/python -u -m brain.bench v7_$1 brain/adapters_v7_$1 >> brain/runs/bench_v7.log 2>&1
  say "benched $1"
}

train 1p7b mlx-community/Qwen3-1.7B-4bit 28 2e-4 2900
train 4b mlx-community/Qwen3-4B-Instruct-2507-4bit 16 1e-4 2900

say "benchmark v6 on the widened harness"
venv/bin/python -u -m brain.bench 4b_v6_rebench brain/adapters_4b_v6 >> brain/runs/bench_v7.log 2>&1
say "benchmark gemini (same commands, real declarations)"
venv/bin/python -u -m brain.bench gemini >> brain/runs/bench_v7.log 2>&1 || say "gemini bench failed (quota?)"

say "pick and deploy"
venv/bin/python - >> $LOG 2>&1 <<'PY'
import json, re
from pathlib import Path
rows = [json.loads(l) for l in Path('brain/runs/benchmarks.jsonl').read_text().splitlines() if l.strip()]
latest = {}
for r in rows: latest[r['version']] = r
v6 = latest.get('4b_v6_rebench'); gem = latest.get('gemini_fast')
cands = [latest[k] for k in ('v7_1p7b', 'v7_4b') if k in latest and latest[k].get('neg_acc', 0) >= 90]
print("v6:", {k: v6.get(k) for k in ('cmd_acc','core_acc','neg_acc','wrong_fires','p50_ms')} if v6 else None)
print("gemini:", {k: gem.get(k) for k in ('cmd_acc','core_acc','neg_acc','wrong_fires','p50_ms')} if gem else None)
for c in cands: print(c['version'], {k: c.get(k) for k in ('cmd_acc','core_acc','neg_acc','wrong_fires','p50_ms')})
if not cands: print("NO CANDIDATE passed neg_acc>=90 -- keeping v6"); raise SystemExit
best = max(cands, key=lambda r: (r['cmd_acc'], -r['wrong_fires'], -r['p50_ms']))
if v6 and not (best['cmd_acc'] > v6['cmd_acc'] and best['wrong_fires'] <= v6['wrong_fires']):
    print("best v7", best['version'], "does not beat v6 -- keeping v6"); raise SystemExit
name = best['adapter']
p = Path('brain/local_brain.py'); s = p.read_text()
s2 = re.sub(r'ADAPTER = BASE_DIR / "brain" / "[A-Za-z0-9_]+"', f'ADAPTER = BASE_DIR / "brain" / "{name}"', s)
p.write_text(s2)
assert f'"brain" / "{name}"' in p.read_text(), "pointer failed"
print("DEPLOYED", name)
PY
venv/bin/python -c "import brain.bench as b; print(b.table())" >> $LOG 2>&1
say "== V7 CHAIN DONE"
