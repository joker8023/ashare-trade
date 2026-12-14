"""自适应择时 × 选股层变体：能否补回 2019"""
import sys, os, io, contextlib
sys.path.insert(0,'/Users/joker/coding/ashare-trade'); os.chdir('/Users/joker/coding/ashare-trade')
_buf = io.StringIO()
with contextlib.redirect_stdout(_buf):
    from research.f1_opt_detail import run3
import numpy as np, pandas as pd
import risk_control as R
from research.f1_opt_engine import yearly, mdd, ann

idx = R._index_series('000852')

def adaptive(base, win=120, q=0.60, N=5, fast=12, slow=15, cut=0.2):
    i = idx.reindex(base.index.union(idx.index)).ffill()
    vol = (i.pct_change().rolling(win).std()*np.sqrt(252)).shift(1).reindex(base.index).ffill()
    thr = vol.expanding(min_periods=250).quantile(q)
    reg = (vol > thr).astype(float).rolling(N).min().fillna(0).astype(bool)
    def s(ma):
        x = (i > i.rolling(ma).mean()).shift(1).reindex(base.index)
        return x.map({True: 1.0, False: cut}).astype(float).fillna(1.0)
    return pd.Series(np.where(reg.values, s(fast).values, s(slow).values), index=base.index)

b_orig = run3()
BY_ORIG = yearly(b_orig * adaptive(b_orig))
rows = []
for n in [4, 5, 6]:
    for stop in [None, 0.25, 0.30]:
        for bc in [None, 2]:
            try:
                r = run3(n=n, stop=stop, board_cap=bc)
                g = r * adaptive(r)
                y = yearly(g)
            except Exception:
                continue
            if 2019 not in y or 2020 not in y or 2022 not in y:
                continue
            v = [k for k in y if y[k] < BY_ORIG[k] - 1e-9]
            rows.append({'n': n, 'stop': stop, 'bc': bc, 'y2019': y[2019], 'y2020': y[2020], 'y2022': y[2022],
                         'd2020': y[2020]-BY_ORIG[2020], 'd2022': y[2022]-BY_ORIG[2022],
                         'n_viol': len(v), 'viol': ','.join(map(str, v)),
                         'ann': ann(g), 'mdd': mdd(g)})
df = pd.DataFrame(rows)
pd.set_option('display.width', 250)
print('组合数', len(df))
print()
print('=== 全达年份不降 + 双升 ===')
z = df[(df.n_viol == 0) & (df.d2020 > 0) & (df.d2022 > 0)].sort_values('ann', ascending=False)
if len(z):
    print(z.assign(**{c: (z[c]*100).round(2) for c in ['y2019','y2020','y2022','d2020','d2022','ann','mdd']}).to_string(index=False))
else:
    print('无')
print()
print('=== 违反最少 (双升) ===')
z2 = df[(df.d2020 > 0) & (df.d2022 > 0)].sort_values(['n_viol','ann'], ascending=[True, False]).head(10)
print(z2.assign(**{c: (z2[c]*100).round(2) for c in ['y2019','y2020','y2022','d2020','d2022','ann','mdd']}).to_string(index=False))
