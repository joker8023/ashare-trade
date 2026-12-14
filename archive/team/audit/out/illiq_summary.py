import pandas as pd
pd.set_option("display.width", 250)
a = pd.read_csv("team/runs/batch_illiqu_a_results.csv")
b = pd.read_csv("team/runs/batch_illiqu_b_results.csv")
df = pd.concat([a, b], ignore_index=True)
ph = pd.read_csv("team/runs/batch_illiqu_phases.csv")

def passes(g):
    n = 0
    for _, r in g.iterrows():
        if r["fresh_total"] >= 0.60 and r["fresh_mdd"] >= -0.15 and r["fresh_win_period"] >= 0.80:
            n += 1
    return n
pp = ph.groupby("id").apply(passes, include_groups=False).to_dict()
conc = pd.read_csv("team/runs/batch_illiqu_concentration.csv").set_index("id").to_dict("index")
rows = []
for _, r in df.iterrows():
    sid = r["id"]
    c = conc.get(sid, {})
    rows.append({"id": sid, "factor": r["selector"], "N": r["n"], "R": r["R"], "exit": r["exit"],
        "fresh_total": round(float(r["fresh_total"]), 4), "fresh_mdd": round(float(r["fresh_mdd"]), 4),
        "fresh_wp": round(float(r["fresh_win_period"]), 4), "fresh_wt": round(float(r["fresh_win_trade"]), 4),
        "fresh_wm": round(float(r["fresh_win_month"]), 4), "fresh_top3": round(float(r["fresh_top3_pnl_share"]), 4),
        "total_2025": round(float(r["total_2025"]), 4), "wp_2025": round(float(r["win_period_2025"]), 4),
        "phase_pass_fresh": pp.get(sid, None), "exTop3_total": round(float(c.get("fresh_total_exTop3", float("nan"))), 4) if c else None,
        "retain": round(float(c.get("retain_ratio", float("nan"))), 3) if c else None})
# baseline first, then by fresh_total desc
order = {"bIq_base_N4_TP45": 0}
out = pd.DataFrame(rows).sort_values(["fresh_total"], ascending=False)
base = out[out["id"] == "bIq_base_N4_TP45"]
out = pd.concat([base, out[out["id"] != "bIq_base_N4_TP45"]], ignore_index=True)
out.to_csv("team/runs/batch_illiqu_summary.csv", index=False)
print(out.to_string(index=False))
