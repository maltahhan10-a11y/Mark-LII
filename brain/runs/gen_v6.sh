#!/bin/zsh
cd /Users/mohammadaltahhan/Mark-LII
export HF_HUB_OFFLINE=1
venv/bin/python -u -c "
import brain.local_gen as g
print('== contrast'); print(g.generate_contrast(per=100))
print('== hard negatives'); print(g.generate(2500, hard=True))
print('== DONE')
" > brain/runs/gen_v6.log 2>&1
