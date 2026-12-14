"""Deep dive part2: concentration ex-Top3 (fresh, realistic, phase0)."""
import sys, json, copy
sys.path.insert(0, "team")
sys.path.insert(0, "team/audit/out")
import pandas as pd
import harness as H
from illiq_factor_60 import register
register(H)
specs_a = json.load(open("team/specs/batch_illiqu_a.json"))
all_specs = {s["id"]: s for s in specs_a}
targets = ["bIq_base_N4_TP45", "bIq_down_N4_TPnone", "bIq_down_N6_TPnone"]
conc_rows = []
for sid in targets:
    sp = copy.deepcopy(all_specs[sid])
    cfg = H.normalize_spec(sp)
    cfg_f = H.with_overrides(cfg, window={"warmup_start": cfg["window"]["eval_start"]})
    sim = H.run_sim(cfg_f)
    tr = sim["trades"].copy()
    tr["exit_date"] = pd.to_datetime(tr["exit_date"])
    tr26 = tr[(tr["exit_date"] >= "2026-01-05") & (tr["exit_date"] <= "2026-11-04")].copy()
    g = tr26.groupby("code")["pnl"].sum().sort_values(ascending=False)
    top3 = list(g.head(3).index)
    tot_pnl = float(tr26["pnl"].sum())
    top3_pnl = float(g.head(3).sum())
    print(sid, "n_tr26", len(tr26), "tot_pnl", round(tot_pnl, 1), "top3", top3, [round(float(x), 1) for x in g.head(3).values], flush=True)
    base_row = H.run_spec(dict(sp, phase=0), variants=("fresh",))
    sp2 = copy.deepcopy(sp)
    sp2["selector"]["exclude_codes"] = top3
    r2 = H.run_spec(sp2, variants=("fresh",))
    bt = float(base_row.get("fresh_total"))
    at = float(r2.get("fresh_total"))
    retain = at / bt if bt else None
    conc_rows.append({"id": sid, "top3_codes": "|".join(top3), "top3_pnl": round(top3_pnl, 1), "tr26_pnl": round(tot_pnl, 1), "fresh_total_base": bt, "fresh_mdd_base": base_row.get("fresh_mdd"), "fresh_wp_base": base_row.get("fresh_win_period"), "fresh_total_exTop3": at, "fresh_mdd_exTop3": r2.get("fresh_mdd"), "fresh_wp_exTop3": r2.get("fresh_win_period"), "retain_ratio": retain})
    print("exTop3", sid, f"{bt:+.2%}", "->", f"{at:+.2%}", "retain", round(retain, 3), flush=True)
conc = pd.DataFrame(conc_rows)
conc.to_csv("team/runs/batch_illiqu_concentration.csv", index=False)
print("wrote concentration", conc.shape)
