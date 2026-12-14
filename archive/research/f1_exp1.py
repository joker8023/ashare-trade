"""Experiment 1: baseline vs cohorts / N / MA / hysteresis / vol target."""
import sys, os
import numpy as np, pandas as pd
sys.path.insert(0, '.')
from research.f1_lab import Data, run, run_cohorts, overlay, stats, slice_stats, evaluate

D = Data()
print('data', D.c.shape, D.dates.min().date(), D.dates.max().date(), flush=True)

PERIODS = {
    'full': ('2011-04-07', '2026-12-04'),
    'pre20': ('2011-04-07', '2019-12-31'),
    'train': ('2020-01-01', '2023-06-30'),
    'test': ('2023-07-01', '2024-12-31'),
    'oos': ('2025-01-01', '2026-12-04'),
    '2020_26': ('2020-01-01', '2026-12-04'),
}


def metrics(r, scale, tc=0.001):
    gross, net, turn = evaluate(r, scale, timing_cost=tc)
    out = {}
    for name, (s, e) in PERIODS.items():
        g = slice_stats(gross, s, e)
        n = slice_stats(net, s, e)
        out[f'{name}_ann'] = g['ann']
        out[f'{name}_mdd'] = g['mdd']
        out[f'{name}_net_ann'] = n['ann']
        out[f'{name}_net_mdd'] = n['mdd']
    out['turn'] = float(turn.sum() / (len(r) / 252))
    return out


rows = []
def add(name, r, scale):
    m = metrics(r, scale)
    m['name'] = name
    rows.append(m)
    print(f"{name:34s} full {m['full_ann']*100:6.1f}%/{m['full_mdd']*100:6.1f}% "
          f"pre {m['pre20_ann']*100:6.1f}%/{m['pre20_mdd']*100:6.1f}% "
          f"train {m['train_ann']*100:6.1f}%/{m['train_mdd']*100:6.1f}% "
          f"test {m['test_ann']*100:6.1f}%/{m['test_mdd']*100:6.1f}% "
          f"oos {m['oos_ann']*100:6.1f}%/{m['oos_mdd']*100:6.1f}% "
          f"| netETF {m['full_net_ann']*100:6.1f}%/{m['full_net_mdd']*100:6.1f}%", flush=True)

# baseline
r = run(D, n=4, rebal=60, cap_mode='daily')
add('base N4 R60 MA15', r, overlay(r, D.idx, 'ma', ma=15, cut=0.2))
r = run(D, n=4, rebal=60, cap_mode='static')
add('base N4 R60 MA15 static', r, overlay(r, D.idx, 'ma', ma=15, cut=0.2))

# cohorts
for offs in [(0, 30), (0, 20, 40), (0, 15, 30, 45)]:
    r = run_cohorts(D, offsets=offs, n=4, rebal=60, cap_mode='daily')
    add(f'cohort {len(offs)}xN4 {offs}', r, overlay(r, D.idx, 'ma', ma=15, cut=0.2))

# N
for n in [5, 6, 8, 10]:
    r = run(D, n=n, rebal=60, cap_mode='daily')
    add(f'N{n} R60 MA15', r, overlay(r, D.idx, 'ma', ma=15, cut=0.2))

# MA variants on N4 and N6
for n in [4, 6, 8]:
    for ma in [20, 30, 60]:
        r = run(D, n=n, rebal=60, cap_mode='daily')
        add(f'N{n} MA{ma} cut.2', r, overlay(r, D.idx, 'ma', ma=ma, cut=0.2))

# hysteresis
for h in [0.01, 0.02, 0.03]:
    r = run(D, n=4, rebal=60, cap_mode='daily')
    add(f'N4 MA15 hyst{h}', r, overlay(r, D.idx, 'ma', ma=15, cut=0.2, hyst=h))

# vol target
for vt in [0.20, 0.25, 0.30]:
    r = run(D, n=4, rebal=60, cap_mode='daily')
    add(f'N4 MA15 + VT{vt}', r, overlay(r, D.idx, 'ma', ma=15, cut=0.2, vol_target=vt))

# dd brake
for trig, rec, cut in [(-0.12, -0.06, 0.5), (-0.15, -0.08, 0.5), (-0.18, -0.10, 0.5)]:
    r = run(D, n=4, rebal=60, cap_mode='daily')
    add(f'N4 MA15 + DD{trig}', r, overlay(r, D.idx, 'ma', ma=15, cut=0.2, dd=(trig, rec, cut)))

# static
for exp in [0.8, 0.7, 0.6]:
    r = run(D, n=4, rebal=60, cap_mode='daily')
    add(f'N4 static{exp}', r, overlay(r, D.idx, 'static', cut=exp))

df = pd.DataFrame(rows)
df.to_csv('results/f1_exp1.csv', index=False)
print('\nsaved results/f1_exp1.csv', len(df))
