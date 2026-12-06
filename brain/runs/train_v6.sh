#!/bin/zsh
# v6: clean corpus -> full set -> stage set -> LoRA resumed from v5 -> bench.
# Unattended. Every step logs; a failure stops the chain, it never trains on
# a half-built set.
set -e
cd /Users/mohammadaltahhan/Mark-LII
export HF_HUB_OFFLINE=1
LOG=brain/runs/v6_chain.log
say() { echo "[$(date +%H:%M)] $*" >> $LOG; }

# Data steps already ran (see v6_chain.log 13:02-13:04). Training runs the
# epoch as 12 fresh processes: attempt 1 leaked memory and slowed from
# 0.17 to 0.08 it/s by iter 500; a new process per chunk resets it, and
# chunk files (not --seed) guarantee every example is seen exactly once.
say "training v6 in 12 chunks, resumed from v5, 16 layers, grad checkpoint"
rm -rf brain/adapters_4b_v6; mkdir -p brain/adapters_4b_v6
PREV=brain/adapters_4b_v5/adapters.safetensors
for C in $(seq -f "%02g" 0 11); do
  ITERS=$(( ($(wc -l < brain/ft3/chunk$C/train.jsonl) + 1) / 2 ))
  say "chunk $C: $ITERS iters from $PREV"
  rm -rf brain/adapters_4b_v6/c$C
  caffeinate -i venv/bin/python -u -m mlx_lm lora \
    --model mlx-community/Qwen3-4B-Instruct-2507-4bit --train --data brain/ft3/chunk$C \
    --resume-adapter-file $PREV \
    --iters $ITERS --batch-size 2 --num-layers 16 --max-seq-length 768 \
    --learning-rate 5e-5 --grad-checkpoint --seed $((10#$C + 1)) \
    --steps-per-eval $ITERS --val-batches 25 --save-every $ITERS \
    --adapter-path brain/adapters_4b_v6/c$C >> brain/runs/lora_4b_v6.log 2>&1
  [ -f brain/adapters_4b_v6/c$C/adapters.safetensors ] || { say "chunk $C produced no adapter"; exit 1; }
  PREV=brain/adapters_4b_v6/c$C/adapters.safetensors
  cp $PREV brain/adapters_4b_v6/$(printf "%07d" $(( (10#$C + 1) * ITERS )))_adapters.safetensors
  cp brain/adapters_4b_v6/c$C/adapter_config.json brain/adapters_4b_v6/adapter_config.json
  grep "Val loss" brain/runs/lora_4b_v6.log | tail -1 >> $LOG
done
cp $PREV brain/adapters_4b_v6/adapters.safetensors
say "training done"

say "pin best chunk by val loss"
venv/bin/python - <<'PY' >> $LOG 2>&1
import re, shutil
from pathlib import Path
log=Path('brain/runs/lora_4b_v6.log').read_text()
# each chunk logs its own final "Iter <iters>: Val loss"; take them in order
finals=[float(v) for i,v in re.findall(r"Iter (\d+): Val loss ([\d.]+)", log) if int(i)>1]
chunks=sorted(Path('brain/adapters_4b_v6').glob('c??'))
print("per-chunk val:", [round(v,3) for v in finals])
best=min(range(len(finals)), key=lambda k: finals[k])
src=chunks[best]/'adapters.safetensors'
shutil.copy(src, 'brain/adapters_4b_v6/adapters.safetensors')
print("pinned", chunks[best].name, "val", finals[best])
PY

say "benchmark v6, v5, v2 on the widened harness"
: > brain/runs/benchmarks.jsonl
for V in v6 v5 v2; do
  venv/bin/python - "$V" <<'PY'
import re,sys
from pathlib import Path
p=Path('brain/local_brain.py'); s=p.read_text()
s=re.sub(r'ADAPTER = BASE_DIR / "brain" / "adapters_4b_v\d+"', f'ADAPTER = BASE_DIR / "brain" / "adapters_4b_{sys.argv[1]}"', s)
p.write_text(s)
PY
  grep -q "adapters_4b_$V\"" brain/local_brain.py || { say "pointer failed for $V"; exit 1; }
  venv/bin/python -u -m brain.bench 4b_$V >> brain/runs/bench_v6.log 2>&1
done
venv/bin/python -c "import brain.bench as b; print(b.table())" >> $LOG 2>&1
say "== CHAIN DONE"
