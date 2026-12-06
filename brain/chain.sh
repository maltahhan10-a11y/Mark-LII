#!/bin/bash
# Wait for local generation, then rebuild the set and train. Unattended.
cd "$(dirname "$0")/.."
LOG=brain/runs/chain.log
echo "[$(date +%H:%M)] waiting for local generation to finish" >> $LOG
while pgrep -f generate_positives >/dev/null; do sleep 60; done
echo "[$(date +%H:%M)] generation done; corpus $(wc -l < brain/corpus/tool_pairs.jsonl) lines" >> $LOG
venv/bin/python -m brain.finetune_data >> $LOG 2>&1
echo "[$(date +%H:%M)] training 8B on the full set" >> $LOG
rm -rf brain/adapters_8b_full
caffeinate -i venv/bin/python -u -m mlx_lm lora \
  --model mlx-community/Qwen3-8B-4bit --train --data brain/ft \
  --iters 500 --batch-size 1 --num-layers 8 --max-seq-length 768 \
  --learning-rate 1e-4 --steps-per-eval 100 --val-batches 20 \
  --adapter-path brain/adapters_8b_full > brain/runs/lora8b_full.log 2>&1
echo "[$(date +%H:%M)] training done" >> $LOG
grep "Val loss" brain/runs/lora8b_full.log >> $LOG
