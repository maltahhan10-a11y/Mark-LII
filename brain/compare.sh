#!/bin/bash
# Train 4B and 8B on identical data, sequentially; the evaluation decides.
cd "$(dirname "$0")/.."
L=brain/runs/compare.log
for M in "Qwen3-4B-Instruct-2507-4bit:adapters_4b_v2" "Qwen3-8B-4bit:adapters_8b_v2"; do
  MODEL=${M%%:*}; OUT=${M##*:}
  echo "[$(date +%H:%M)] training $MODEL" >> $L
  rm -rf brain/$OUT
  caffeinate -i venv/bin/python -u -m mlx_lm lora --model mlx-community/$MODEL --train --data brain/ft \
    --iters 500 --batch-size 1 --num-layers 8 --max-seq-length 768 --learning-rate 1e-4 \
    --steps-per-eval 100 --val-batches 20 --adapter-path brain/$OUT > brain/runs/lora_$OUT.log 2>&1
  echo "[$(date +%H:%M)] $MODEL: $(grep 'Val loss' brain/runs/lora_$OUT.log | tail -3 | tr '\n' ' ')" >> $L
done
echo "[$(date +%H:%M)] both done" >> $L
