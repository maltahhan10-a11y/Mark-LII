#!/bin/bash
# When v5 training ends: pick the best checkpoint by val loss, point the
# router at it, run the fixed benchmark, and leave the table in the log.
cd "$(dirname "$0")/.."
L=brain/runs/after_v5.log
while pgrep -f "adapter-path brain/adapters_4b_v5" >/dev/null; do sleep 120; done
echo "[$(date +%H:%M)] v5 training finished" >> $L
BEST=$(grep "Val loss" brain/runs/lora_4b_v5.log | awk '{gsub(":","",$2); print $5, $2}' | tr -d ',' | sort -n | head -1 | awk '{print $2}')
if [ -n "$BEST" ] && [ -f "brain/adapters_4b_v5/$(printf '%07d' $BEST)_adapters.safetensors" ]; then
  cp "brain/adapters_4b_v5/$(printf '%07d' $BEST)_adapters.safetensors" brain/adapters_4b_v5/adapters.safetensors
  echo "[$(date +%H:%M)] best checkpoint: iter $BEST" >> $L
fi
sed -i '' 's|"adapters_4b_v4"|"adapters_4b_v5"|' brain/local_brain.py
HF_HUB_OFFLINE=1 venv/bin/python -u -m brain.bench 4b_v5 >> $L 2>&1
echo "[$(date +%H:%M)] benchmark done" >> $L
