"""Deep dive part3: R7 probe (fresh, realistic)."""
import sys, json, copy
sys.path.insert(0, "team")
sys.path.insert(0, "team/audit/out")
import pandas as pd
import harness as H
from illiq_factor_60 import register
register(H)
specs_a = json.load(open("team/specs/batch_illiqu_a.json"))
base = {s["id"]: s for s in specs_a}
r7_specs = []
for sid, R in [("bIq_base_N4_TP45", 7), ("bIq_down_N4_TPnone", 7), ("bIq_down_N6_TPnone", 7)]:
    sp = copy.deepcopy(base[sid])
    sp["rebalance_days"] = R
    for ph in [-10, 0, 10]:
        q = copy.deepcopy(sp)
        q["id"] = sid.replace("bIq_", "bIqR7_") + f"_ph{ph:+d}"
        q["phase"] = ph
        r7_specs.append(q)
r7_rows = []
for q in r7_specs:
    r = H.run_spec(q, variants=("fresh",))
    r7_rows.append({"id": q["id"], "selector": r["selector"], "n": r["n"], "R": r["R"], "exit": r["exit"], "phase": q["phase"], "fresh_total": r.get("fresh_total"), "fresh_mdd": r.get("fresh_mdd"), "fresh_win_period": r.get("fresh_win_period"), "fresh_win_trade": r.get("fresh_win_trade"), "fresh_win_month": r.get("fresh_win_month"), "fresh_top3": r.get("fresh_top3_pnl_share"), "total_2025": r.get("total_2025"), "win_period_2025": r.get("win_period_2025")})
    print("R7", q["id"], f"{r.get(chr(102)+chr(114)+chr(101)+chr(115)+chr(104)+chr(95)+chr(116)+chr(111)+chr(116)+chr(97)+chr(108)):+.2%}" if False else "", round(float(r.get("fresh_total"))*100, 2), round(float(r.get("fresh_mdd"))*100, 2), r.get("fresh_win_period"), flush=True)
r7 = pd.DataFrame(r7_rows)
r7.to_csv("team/runs/batch_illiqu_r7.csv", index=False)
print("wrote r7", r7.shape)
