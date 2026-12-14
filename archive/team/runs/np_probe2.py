import pandas as pd
pd.set_option('display.width', 250)
df = pd.read_csv('team/runs/batch_narrowpool_results.csv')
c = ['id', 'total', 'mdd', 'win_period', 'n_periods', 'fresh_win_month', 'fresh_calmar', 'cost_paid_pct', 'phase_pass_count', 'fresh_phase_pass', 'fresh_n_periods']
print(df[c].round(4).to_string(index=False))
print('--- baselines (wide pool 5-30%) ---')
b = pd.read_csv('team/runs/batch_008_results.csv')
ids = ['b008_G1_N4_TP45_exp100', 'b008_G3_N4R30TP45e100', 'b008_G3_BASELINE_N4R30TP45e09', 'b008_G1_N5_TP45_exp100']
bc = ['id', 'fresh_total', 'fresh_mdd', 'fresh_win_period', 'fresh_win_trade', 'fresh_cost_paid_pct', 'fresh_top3_pnl_share', 'total_2024', 'mdd_2024']
print(b[b['id'].isin(ids)][bc].round(4).to_string(index=False))
