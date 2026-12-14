"""Experiment 4: cohort robustness (offset, N, cap mode) + net cost tiers."""
import sys
import numpy as np, pandas as pd
sys.path.insert(0, '.')
from research.f1_lab import Data, run, run_cohorts, overlay, stats, slice_stats, evaluate

D = Data()
PERIODS = {
    'full': ('2011-04-07', '2026-12-04'),
    'pre20': ('2011-04-07', '2019-12-31'),
    'train': ('2020-01-01', '2023-06-30'),
    'test': ('2023-07-01', '2024-12-31'),
    'oos': ('2025-01-01', '2026-12-04'),
}

def metrics(r, scale, tc=0.001):
    gross, net, turn = evaluate(r, scale, timing_cost=tc)
    out = {}
    for name, (s, e) in PERIODS.items():
        g = slice_stats(gross, s, e); n = slice_stats(net, s, e)
        out[f'{name}_ann'] = g['ann']; out[f'{name}_mdd'] = g['mdd']
        out[f'{name}_net_ann'] = n['ann']; out[f'{name}_net_mdd'] = n['mdd']
    out['turn'] = float(turn.sum() / (len(r) / 252)) if len(r) else np.nan
    return out

rows = []
def add(name, r, scale, tc=0.001):
    if len(r) == 0:
        print(name, 'EMPTY'); return
    m = metrics(r, scale, tc); m['name'] = name; rows.append(m)
    print(f"{name:44s} full {m['full_ann']*100:6.1f}%/{m['full_mdd']*100:6.1f}% "
          f"pre {m['pre20_ann']*100:6.1f}%/{m['pre20_mdd']*100:6.1f}% "
          f"train {m['train_ann']*100:6.1f}%/{m['train_mdd']*100:6.1f}% "
          f"test {m['test_ann']*100:6.1f}%/{m['test_mdd']*100:6.1f}% "
          f"oos {m['oos_ann']*100:6.1f}%/{m['oos_mdd']*100:6.1f}% "
          f"| nETF {m['full_net_ann']*100:6.1f}%/{m['full_net_mdd']*100:6.1f}%", flush=True)

# offset robustness
for n in [6, 7, 8]:
    for offs in [(0,15,30), (0,20,40), (0,25,50)]:
        r = run_cohorts(D, offsets=offs, n=n, rebal=60, cap_mode='daily')
        add(f'coh3xN{n} offs{offs} MA15', r, overlay(r, D.idx, 'ma', ma=15, cut=0.2))

# 4 cohorts
for n in [6, 7]:
    r = run_cohorts(D, offsets=(0,15,30,45), n=n, rebal=60, cap_mode='daily')
    add(f'coh4xN{n} offs0,15,30,45 MA15', r, overlay(r, D.idx, 'ma', ma=15, cut=0.2))

# static cap mode (old documented口径) robustness
for n in [6, 7]:
    r = run_cohorts(D, offsets=(0,20,40), n=n, rebal=60, cap_mode='static')
    add(f'coh3xN{n} static MA15', r, overlay(r, D.idx, 'ma', ma=15, cut=0.2))

# net cost tiers for the best candidates
for n in [6, 7]:
    r = run_cohorts(D, offsets=(0,20,40), n=n, rebal=60, cap_mode='daily')
    s = overlay(r, D.idx, 'ma', ma=15, cut=0.2)
    for tc, lab in [(0.005,'cash'), (0.001,'ETF'), (0.0002,'fut')]:
        m = metrics(r, s, tc)
        print(f'NET {lab:4s} coh3xN{n}: full {m["full_net_ann"]*100:7.2f}%/{m["full_net_mdd"]*100:7.2f}% '
              f'pre {m["pre20_net_ann"]*100:7.2f}%/{m["pre20_net_mdd"]*100:7.2f}% '
              f'train {m["train_net_ann"]*100:7.2f}%/{m["train_net_mdd"]*100:7.2f}% '
              f'test {m["test_net_ann"]*100:7.2f}%/{m["test_net_mdd"]*100:7.2f}% '
              f'oos {m["oos_net_ann"]*100:7.2f}%/{m["oos_net_mdd"]*100:7.2f}%', flush=True)

df = pd.DataFrame(rows)
df.to_csv('results/f1_exp4.csv', index=False)
print('\nsaved results/f1_exp4.csv', len(df))
