import pandas as pd
pd.set_option("display.width", 250)
for tag in ["a", "b"]:
    df = pd.read_csv(f"team/runs/batch_illiqu_{tag}_results.csv")
    cols = ["id","fresh_total","fresh_mdd","fresh_win_period","fresh_win_trade","fresh_win_month","fresh_top3_pnl_share","total_2025","win_period_2025","mdd_2025","total_2024","win_period_2024"]
    print("=== batch_illiqu_" + tag + " ===")
    print(df[cols].to_string(index=False, float_format=lambda x: f"{x:.4f}"))
    print()
