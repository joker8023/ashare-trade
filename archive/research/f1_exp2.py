"""Experiment 2: cohort x N x MA, vol target, DD, board cap, R, size."""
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
    out['turn'] = float(turn.sum() / (len(r) / 252))
    return out

rows = []
def add(name, r, scale):
    m = metrics(r, scale); m['name'] = name; rows.append(m)
    print(f"{name:40s} full {m['full_ann']*100:6.1f}%/{m['full_mdd']*100:6.1f}% "
          f"pre {m['pre20_ann']*100:6.1f}%/{m['pre20_mdd']*100:6.1f}% "
          f"train {m['train_ann']*100:6.1f}%/{m['train_mdd']*100:6.1f}% "
          f"test {m['test_ann']*100:6.1f}%/{m['test_mdd']*100:6.1f}% "
          f"oos {m['oos_ann']*100:6.1f}%/{m['oos_mdd']*100:6.1f}% "
          f"| nETF {m['full_net_ann']*100:6.1f}%/{m['full_net_mdd']*100:6.1f}%", flush=True)

# cohort x N
for offs in [(0, 30), (0, 20, 40)]:
    for n in [5, 6]:
        for ma in [15, 20, 30]:
            r = run_cohorts(D, offsets=offs, n=n, rebal=60, cap_mode='daily')
            add(f'coh{len(offs)}xN{n} MA{ma}', r, overlay(r, D.idx, 'ma', ma=ma, cut=0.2))

# N6/MA30 + overlays
for ma in [20, 30]:
    for vt in [None, 0.30, 0.25]:
        for dd in [None, (-0.15, -0.08, 0.5), (-0.12, -0.06, 0.5)]:
            r = run(D, n=6, rebal=60, cap_mode='daily')
            tag = f'N6 MA{ma}' + (f' VT{vt}' if vt else '') + (f' DD{dd[0]}' if dd else '')
            add(tag, r, overlay(r, D.idx, 'ma', ma=ma, cut=0.2, vol_target=vt, dd=dd))

# N6/MA30 with cut, hyst, board, R, size
for cut in [0.3, 0.5]:
    r = run(D, n=6, rebal=60, cap_mode='daily')
    add(f'N6 MA30 cut{cut}', r, overlay(r, D.idx, 'ma', ma=30, cut=cut))
for h in [0.01, 0.02]:
    r = run(D, n=6, rebal=60, cap_mode='daily')
    add(f'N6 MA30 hyst{h}', r, overlay(r, D.idx, 'ma', ma=30, cut=0.2, hyst=h))
for bc in [1, 2]:
    r = run(D, n=6, rebal=60, cap_mode='daily', board_cap=bc)
    add(f'N6 MA30 boardcap{bc}', r, overlay(r, D.idx, 'ma', ma=30, cut=0.2))
for rb in [40, 80]:
    r = run(D, n=6, rebal=rb, cap_mode='daily')
    add(f'N6 R{rb} MA30', r, overlay(r, D.idx, 'ma', ma=30, cut=0.2))
for sz in [(0.02, 0.10), (0.02, 0.20), (0.05, 0.20)]:
    r = run(D, n=6, rebal=60, size=sz, cap_mode='daily')
    add(f'N6 MA30 size{sz}', r, overlay(r, D.idx, 'ma', ma=30, cut=0.2))

# N6/MA30 weight invvol
r = run(D, n=6, rebal=60, cap_mode='daily', weight='invvol')
add('N6 MA30 invvol', r, overlay(r, D.idx, 'ma', ma=30, cut=0.2))

df = pd.DataFrame(rows)
df.to_csv('results/f1_exp2.csv', index=False)
print('\nsaved results/f1_exp2.csv', len(df))
