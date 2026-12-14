"""
F1 2020/2022 归因分析 —— 共享产物预计算
=====================================
一次性算出所有子分析需要的东西，避免各子 agent 重复跑重计算、抢内存。
输出目录: results/attrib_2020_2022/
"""
import os, sys, json
from pathlib import Path
import numpy as np, pandas as pd

BASE = Path('/Users/joker/coding/ashare-trade')
sys.path.insert(0, str(BASE)); os.chdir(BASE)
import engine as E, risk_control as R

OUT = BASE / 'results' / 'attrib_2020_2022'
OUT.mkdir(parents=True, exist_ok=True)

FACTOR, N_HOLD, REBAL, SIZE, COST, MIN_ADV = 'amihud_60', 4, 60, (0.02, 0.15), 0.005, 5e6

# ---------- 1. 收益序列 ----------
cache = sorted((BASE/'results'/'_cache').glob('F1periods_amihud_60_4_60_0.02_0.15_0.005_m*.pkl'))[-1]
base = pd.read_pickle(cache)
timed, scale = R.apply_index_filter(base, ma=15, cut=0.2, index_code='000852')
base.to_pickle(OUT/'base_rets.pkl'); timed.to_pickle(OUT/'timed_rets.pkl'); scale.to_pickle(OUT/'scale.pkl')
print('base/timed 序列:', base.index[0].date(), '~', base.index[-1].date(), len(base))

# ---------- 2. 调仓期 + 持仓 + 因子/远期收益快照 ----------
p = E.piv(); c = p['close']; dates = c.index
adv20 = p['amount'].rolling(20, min_periods=10).mean()
seasoned = c.shift(250).notna()
fac = E.FACTORS[FACTOR](p)
cap = c * p['shares']
fwd = c.shift(-(REBAL+1)) / c.shift(-1) - 1

pick_rows, per_rows = [], []
fac_snap, fwd_snap, mask_snap = {}, {}, {}
for i in range(300, len(dates)-REBAL-2, REBAL):
    t, t1 = dates[i], dates[i+1]
    t2 = dates[min(i+1+REBAL, len(dates)-1)]
    valid = seasoned.loc[t] & (adv20.loc[t] > MIN_ADV) & c.loc[t].notna() & fac.loc[t].notna()
    lo, hi = cap.loc[t].quantile(SIZE[0]), cap.loc[t].quantile(SIZE[1])
    valid &= ((cap.loc[t] >= lo) & (cap.loc[t] <= hi)).fillna(False)
    pool = valid[valid].index
    if len(pool) < N_HOLD: continue
    picks = list(fac.loc[t, pool].nlargest(N_HOLD).index)
    seg = c.loc[t1:t2, picks].ffill()
    pr = seg.div(seg.iloc[0]).mean(axis=1).pct_change(fill_method=None).dropna()
    port_ret = float((1+pr).prod()-1) if len(pr) else np.nan
    # 个股买入持有收益
    bh = (c.loc[t2, picks] / c.loc[t1, picks] - 1).astype(float)
    for code in picks:
        pick_rows.append({'rebal': t, 'buy': t1, 'sell': t2, 'code': code,
                          'bh_ret': float(bh[code]) if pd.notna(bh[code]) else np.nan,
                          'fac': float(fac.loc[t, code]),
                          'mktcap_yi': float(cap.loc[t, code]/1e8) if pd.notna(cap.loc[t, code]) else np.nan})
    per_rows.append({'rebal': t, 'buy': t1, 'sell': t2, 'n_pool': len(pool),
                     'port_ret': port_ret, 'n_days': len(pr),
                     'year': t.year})
    fac_snap[t] = fac.loc[t, pool]; fwd_snap[t] = fwd.loc[t, pool]; mask_snap[t] = valid

picks = pd.DataFrame(pick_rows); picks.to_csv(OUT/'picks.csv', index=False)
periods = pd.DataFrame(per_rows); periods.to_csv(OUT/'periods.csv', index=False)
pd.to_pickle(fac_snap, OUT/'fac_rebal.pkl')
pd.to_pickle(fwd_snap, OUT/'fwd_ret.pkl')
pd.to_pickle(mask_snap, OUT/'uni_mask.pkl')
print('调仓期', len(periods), '持仓记录', len(picks))

# ---------- 3. 年度/月度汇总 ----------
def yearly(r):
    return r.groupby(r.index.year).apply(lambda x: (1+x).prod()-1)
def ystats(r):
    out = {}
    for y, x in r.groupby(r.index.year):
        eq = (1+x).cumprod()
        out[int(y)] = {'ret': float(eq.iloc[-1]-1), 'mdd': float((eq/eq.cummax()-1).min()),
                       'vol': float(x.std()*np.sqrt(252)), 'sharpe': float(x.mean()*252/(x.std()*np.sqrt(252))) if x.std()>0 else 0.0,
                       'n': int(len(x))}
    return out
monthly = timed.groupby([timed.index.year, timed.index.month]).apply(lambda x: (1+x).prod()-1)
summary = {'base_yearly': {int(k): float(v) for k, v in yearly(base).items()},
           'timed_yearly': {int(k): float(v) for k, v in yearly(timed).items()},
           'base_stats': ystats(base), 'timed_stats': ystats(timed),
           'monthly_timed': {f'{k[0]}-{k[1]:02d}': float(v) for k, v in monthly.items()},
           'cut_share_by_year': {int(y): float((scale[scale.index.year==y] < 1).mean()) for y in range(2011, 2027) if (scale.index.year==y).any()}}
(OUT/'summary.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2))
print('年度(timed):', {k: round(v*100,2) for k,v in summary['timed_yearly'].items()})
print('年度(base) :', {k: round(v*100,2) for k,v in summary['base_yearly'].items()})
print('降仓占比 2020/2022:', summary['cut_share_by_year'].get(2020), summary['cut_share_by_year'].get(2022))
print('\n产出目录:', OUT)
