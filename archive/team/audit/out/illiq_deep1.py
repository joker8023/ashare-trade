"""Deep dive part1: phase sweep fresh realistic."""
import sys, json, copy
sys.path.insert(0, "team")
sys.path.insert(0, "team/audit/out")
import pandas as pd
import harness as H
from illiq_factor_60 import register
register(H)
print("harness", H.harness_md5()[:8])
specs_a = json.load(open("team/specs/batch_illiqu_a.json"))
specs_b = json.load(open("team/specs/batch_illiqu_b.json"))
all_specs = {s["id"]: s for s in specs_a + specs_b}
PHASES = [-10, -5, 0, 5, 10]
phase_rows = []
for sid, sp in all_specs.items():
    for ph in PHASES:
        q = copy.deepcopy(sp)
        q["phase"] = ph
        r = H.run_spec(q, variants=("fresh",))
        phase_rows.append({"id": sid, "selector": r["selector"], "n": r["n"], "R": r["R"], "exit": r["exit"], "phase": ph, "fresh_total": r.get("fresh_total"), "fresh_mdd": r.get("fresh_mdd"), "fresh_win_period": r.get("fresh_win_period"), "fresh_win_trade": r.get("fresh_win_trade"), "fresh_win_month": r.get("fresh_win_month"), "fresh_top3": r.get("fresh_top3_pnl_share")})
        print("phase", sid, ph, round(float(r.get("fresh_total"))*100, 2), round(float(r.get("fresh_mdd"))*100, 2), r.get("fresh_win_period"), flush=True)
ph = pd.DataFrame(phase_rows)
ph.to_csv("team/runs/batch_illiqu_phases.csv", index=False)
print("wrote phases", ph.shape)
