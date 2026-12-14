"""F1 优化用快速回测引擎（因子矩阵缓存，支持 ST 过滤 / 板块上限 / 相位偏移）"""
import sys, os, json
import numpy as np, pandas as pd
from pathlib import Path
sys.path.insert(0,'/Users/joker/coding/ashare-trade'); os.chdir('/Users/joker/coding/ashare-trade')
import engine as E, risk_control as R

CACHE = Path('results/_cache')
FAC = CACHE/'fac_amihud60_v2.pkl'

def load_all():
    p = E.piv()
    c = p['close']; amount = p['amount']; shares = p['shares']
    adv20 = amount.rolling(20, min_periods=10).mean()
    seasoned = c.shift(250).notna()
    if FAC.exists():
        fac = pd.read_pickle(FAC)
    else:
        fac = E.FACTORS['amihud_60'](p); fac.to_pickle(FAC)
    return p, c, adv20, seasoned, fac

def st_mask(c, window=250):
    """历史 ST 近似识别：过去 window 日 |日收益| 最大值 <= 5.5% -> 视为 ST/限制 5% 的票"""
    r = c.pct_change(fill_method=None).abs()
    mx = r.rolling(window, min_periods=120).max()
    return (mx <= 0.055)

def board_of(code):
    if code.startswith('688'): return 'STAR'
    if code.startswith('30'): return 'GEM'
    return 'MAIN'

def run(n=4, rebal=60, size=(0.02,0.15), cost=0.005, min_adv=5e6, offset=0,
        use_st_filter=False, board_cap=None, data=None):
    p, c, adv20, seasoned, fac = data
    if use_st_filter:
        st = st_mask(c)
    dates = c.index
    cap = c * shares_dummy if False else c * p['shares']
    start = 300 + offset
    rets, prev = [], set()
    for i in range(start, len(dates)-rebal-2, rebal):
        t, t1 = dates[i], dates[i+1]
        t2 = dates[min(i+1+rebal, len(dates)-1)]
        valid = seasoned.loc[t] & (adv20.loc[t] > min_adv) & c.loc[t].notna() & fac.loc[t].notna()
        if use_st_filter:
            valid &= (~st.loc[t]).fillna(False)
        if size is not None:
            cp = cap.loc[t]
            lo, hi = cp.quantile(size[0]), cp.quantile(size[1])
            valid &= ((cp >= lo) & (cp <= hi)).fillna(False)
        pool = valid[valid].index
        if len(pool) < n: continue
        ranked = fac.loc[t, pool].nlargest(min(len(pool), max(n*8, 40)))
        picks = []
        cnt = {}
        for code in ranked.index:
            b = board_of(code)
            if board_cap is not None and cnt.get(b,0) >= board_cap: continue
            picks.append(code); cnt[b] = cnt.get(b,0)+1
            if len(picks) == n: break
        if len(picks) < n: continue
        seg = c.loc[t1:t2, picks].ffill()
        if len(seg) < 2: continue
        pr = seg.div(seg.iloc[0]).mean(axis=1).pct_change(fill_method=None).dropna()
        cur = set(picks); to = 1.0 if not prev else len(cur-prev)/max(len(cur),1)
        if len(pr): pr.iloc[0] -= to*2*cost
        prev = cur; rets.append(pr)
    r = pd.concat(rets).sort_index(); return r[~r.index.duplicated(keep='first')]

def timed(r, ma=15, cut=0.2):
    t,_ = R.apply_index_filter(r, ma=ma, cut=cut, index_code='000852')
    return t

def yearly(r):
    return {int(y): float((1+x).prod()-1) for y,x in r.groupby(r.index.year)}
def mdd(r):
    eq=(1+r).cumprod(); return float((eq/eq.cummax()-1).min())
def ann(r):
    eq=(1+r).cumprod(); return float(eq.iloc[-1]**(252/len(r))-1)

if __name__ == '__main__':
    data = load_all()
    print('loaded', data[1].shape)
    # 基线核对
    r = run(data=data); t = timed(r)
    print('基线核对 2020=%.2f%% 2022=%.2f%% 全期年化=%.2f%%' % (yearly(t)[2020]*100, yearly(t)[2022]*100, ann(t)*100))
    # 检查 2020 那两只票的 ST 特征
    p,c,adv20,seasoned,fac = data
    st = st_mask(c)
    for code in ['002021','000571','600714','002766']:
        if code not in c.columns: print(code,'missing'); continue
        d = pd.Timestamp('2019-11-19')
        r_ = c[code].pct_change(fill_method=None).abs()
        mx250 = r_.rolling(250, min_periods=120).max().loc[d]
        print(f'{code}: 2019-11-19 过去250日最大|涨跌|={mx250:.2%}  ST判定={bool(st.loc[d,code])}')
