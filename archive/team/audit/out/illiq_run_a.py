"""Runner (a): ILLIQ- R30主网格。harness只读复用，注册外置因子后走统一run_batch。
复现命令： .venv/bin/python team/audit/out/illiq_run_a.py
输出： team/runs/batch_illiqu_a_results.csv / _summary.md / _monthly.csv
"""
import sys, json
sys.path.insert(0, "team")
sys.path.insert(0, "team/audit/out")
import harness as H
from illiq_factor_60 import register
import run_batch as RB

print("harness:", H.harness_md5()[:8])
print("register:", register(H))
specs = json.load(open("team/specs/batch_illiqu_a.json"))
print("specs:", len(specs))
res = RB.run_batch(specs, "illiqu_a", variants=("next", "same", "real", "fresh"), cost_mode="realistic", do_phase=False)
print("done", res["meta"])
