import pandas as pd
pd.set_option("display.width", 250); pd.set_option("display.max_columns", 50)
df = pd.read_csv("team/runs/batch_illiqu_a_results.csv")
cols = ["id","selector","n","R","exit","fresh_total","fresh_mdd","fresh_win_period","fresh_n_trades","fresh_win_trade","fresh_win_month","fresh_top3_pnl_share","fresh_top1_pnl_share","fresh_exposure","fresh_cost_paid_pct","total","mdd","win_period","total_2025","win_period_2025","mdd_2025","total_same","total_real"]
cols = [c for c in cols if c in df.columns]
print(df[cols].to_string(index=False, float_format=lambda x: f"{x:.4f}"))
print()
for _, r in df.iterrows():
    print(r["id"], "fresh_periods:", r.get("fresh_periods"), "| fresh_monthly:", r.get("fresh_monthly"))
