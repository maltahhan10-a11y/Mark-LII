#!/bin/zsh
# Finish v7 from the saved 4B checkpoint: calibrate, benchmark v7_4b / v6 / gemini,
# deploy only on a win. Runs ONLY on AC power: every step is frozen (SIGSTOP) the
# moment the Mac goes on battery and thawed when it is plugged back in, so it never
# competes with the user for the GPU on battery.
cd /Users/mohammadaltahhan/Mark-LII
export HF_HUB_OFFLINE=1
LOG=brain/runs/v7_chain.log
say() { echo "[$(date +%H:%M)] $*" >> $LOG; }
on_ac() { pmset -g batt | grep -q "AC Power"; }

step() {   # run a command, freezing it whenever we are on battery
  "$@" &
  local pid=$!
  while kill -0 $pid 2>/dev/null; do
    if on_ac; then kill -CONT $pid 2>/dev/null; else kill -STOP $pid 2>/dev/null; fi
    sleep 15
  done
  wait $pid
}

say "v7 finish: waiting for AC power"
until on_ac; do sleep 60; done
say "v7 finish: calibrating 4b (checkpoint 2500)"
step venv/bin/python -u -m brain.calibrate_v7 brain/adapters_v7_4b mlx-community/Qwen3-4B-Instruct-2507-4bit 700 >> $LOG 2>&1
step venv/bin/python -u -m brain.bench v7_4b brain/adapters_v7_4b >> brain/runs/bench_v7.log 2>&1
step venv/bin/python -u -m brain.bench 4b_v6_rebench brain/adapters_4b_v6 >> brain/runs/bench_v7.log 2>&1
step venv/bin/python -u -m brain.bench gemini >> brain/runs/bench_v7.log 2>&1 || say "gemini bench failed (quota?)"

say "pick and deploy"
venv/bin/python - >> $LOG 2>&1 <<'PY'
import json, re
from pathlib import Path
rows = [json.loads(l) for l in Path('brain/runs/benchmarks.jsonl').read_text().splitlines() if l.strip()]
latest = {}
for r in rows: latest[r['version']] = r
keys = ('cmd_acc','core_acc','neg_acc','wrong_fires','p50_ms')
v6 = latest.get('4b_v6_rebench'); gem = latest.get('gemini_fast')
for name, r in (('v6', v6), ('gemini', gem), ('v7_1p7b', latest.get('v7_1p7b')), ('v7_4b', latest.get('v7_4b'))):
    print(name, {k: r.get(k) for k in keys} if r else None)
cands = [latest[k] for k in ('v7_1p7b', 'v7_4b') if k in latest and latest[k].get('neg_acc', 0) >= 90]
if not cands: print("NO CANDIDATE passed neg_acc>=90 -- keeping v6"); raise SystemExit
best = max(cands, key=lambda r: (r['cmd_acc'], -r['wrong_fires'], -r['p50_ms']))
if v6 and not (best['cmd_acc'] > v6['cmd_acc'] and best['wrong_fires'] <= v6['wrong_fires']):
    print("best v7", best['version'], "does not beat v6 -- keeping v6"); raise SystemExit
name = best['adapter']
p = Path('brain/local_brain.py'); s = p.read_text()
p.write_text(re.sub(r'ADAPTER = BASE_DIR / "brain" / "[A-Za-z0-9_]+"', f'ADAPTER = BASE_DIR / "brain" / "{name}"', s))
assert f'"brain" / "{name}"' in p.read_text(), "pointer failed"
print("DEPLOYED", name, "(takes effect next time JARVIS starts)")
PY
venv/bin/python -c "import brain.bench as b; print(b.table())" >> $LOG 2>&1
say "== V7 FINISH DONE"
