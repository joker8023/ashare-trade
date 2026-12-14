"""Experiment 3: refine 3-cohort N6 variants; cost/turnover sensitivity."""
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
def add(name, r, scale):
    if len(r) == 0:
        print(name, 'EMPTY'); return
    m = metrics(r, scale); m['name'] = name; rows.append(m)
    print(f"{name:42s} full {m['full_ann']*100:6.1f}%/{m['full_mdd']*100:6.1f}% "
          f"pre {m['pre20_ann']*100:6.1f}%/{m['pre20_mdd']*100:6.1f}% "
          f"train {m['train_ann']*100:6.1f}%/{m['train_mdd']*100:6.1f}% "
          f"test {m['test_ann']*100:6.1f}%/{m['test_mdd']*100:6.1f}% "
          f"oos {m['oos_ann']*100:6.1f}%/{m['oos_mdd']*100:6.1f}% "
          f"| nETF {m['full_net_ann']*100:6.1f}%/{m['full_net_mdd']*100:6.1f}% "
          f"turn {m['turn']:.1f}", flush=True)

# reference
for name, offs, n, ma in [
    ('coh2xN6 MA15', (0,30), 6, 15),
    ('coh3xN6 MA15', (0,20,40), 6, 15),
    ('coh3xN6 MA20', (0,20,40), 6, 20),
    ('coh4xN6 MA15', (0,15,30,45), 6, 15),
    ('coh3xN5 MA15', (0,20,40), 5, 15),
    ('coh3xN7 MA15', (0,20,40), 7, 15),
]:
    r = run_cohorts(D, offsets=offs, n=n, rebal=60, cap_mode='daily')
    add(name, r, overlay(r, D.idx, 'ma', ma=ma, cut=0.2))

# best structural variants
base_r = run_cohorts(D, offsets=(0,20,40), n=6, rebal=60, cap_mode='daily')
for rb in [40, 80]:
    r = run_cohorts(D, offsets=(0,20,40), n=6, rebal=rb, cap_mode='daily')
    add(f'coh3xN6 R{rb} MA15', r, overlay(r, D.idx, 'ma', ma=15, cut=0.2))
for bc in [2]:
    r = run_cohorts(D, offsets=(0,20,40), n=6, rebal=60, cap_mode='daily', board_cap=bc)
    add(f'coh3xN6 board{bc} MA15', r, overlay(r, D.idx, 'ma', ma=15, cut=0.2))
for sz in [(0.02,0.10), (0.02,0.20), (0.05,0.20)]:
    r = run_cohorts(D, offsets=(0,20,40), n=6, rebal=60, cap_mode='daily', size=sz)
    add(f'coh3xN6 size{sz} MA15', r, overlay(r, D.idx, 'ma', ma=15, cut=0.2))
r = run_cohorts(D, offsets=(0,20,40), n=6, rebal=60, cap_mode='daily', weight='invvol')
add('coh3xN6 invvol MA15', r, overlay(r, D.idx, 'ma', ma=15, cut=0.2))
for cut in [0.3, 0.5]:
    add(f'coh3xN6 MA15 cut{cut}', base_r, overlay(base_r, D.idx, 'ma', ma=15, cut=cut))
for dd in [(-0.15,-0.08,0.5), (-0.12,-0.06,0.5)]:
    add(f'coh3xN6 MA15 DD{dd[0]}', base_r, overlay(base_r, D.idx, 'ma', ma=15, cut=0.2, dd=dd))
for vt in [0.30, 0.25]:
    add(f'coh3xN6 MA15 VT{vt}', base_r, overlay(base_r, D.idx, 'ma', ma=15, cut=0.2, vol_target=vt))

# cost sensitivity on best: stock cost and timing cost
for sc in [0.003, 0.005, 0.008]:
    r = run_cohorts(D, offsets=(0,20,40), n=6, rebal=60, cap_mode='daily', cost=sc)
    # metrics with timing 0.1%; stock cost already in r
    add(f'coh3xN6 MA15 stockcost{sc}', r, overlay(r, D.idx, 'ma', ma=15, cut=0.2))
for tc in [0.0, 0.001, 0.005]:
    m = metrics(base_r, overlay(base_r, D.idx, 'ma', ma=15, cut=0.2), tc=tc)
    print(f'cost timing={tc}: full net {m["full_net_ann"]*100:.2f}%/{m["full_net_mdd"]*100:.2f}%', flush=True)

df = pd.DataFrame(rows)
df.to_csv('results/f1_exp3.csv', index=False)
print('\nsaved results/f1_exp3.csv', len(df))
