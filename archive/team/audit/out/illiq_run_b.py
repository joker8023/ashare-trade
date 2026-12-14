"""Runner (b)探针：门控(a)未触发，仅3个OC sanity点。
复现： .venv/bin/python team/audit/out/illiq_make_specs_b.py && .venv/bin/python team/audit/out/illiq_run_b.py
"""
import sys, json
sys.path.insert(0, "team")
sys.path.insert(0, "team/audit/out")
import harness as H
from illiq_factor_60 import register
import run_batch as RB
print("register:", register(H))
specs = json.load(open("team/specs/batch_illiqu_b.json"))
res = RB.run_batch(specs, "illiqu_b", variants=("next", "same", "real", "fresh"), cost_mode="realistic", do_phase=False)
print("done", res["meta"])
