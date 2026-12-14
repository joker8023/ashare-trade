"""逐年明细对比：止损/板块上限/N 变体 vs 基线"""
import sys, os
import numpy as np, pandas as pd
sys.path.insert(0,'/Users/joker/coding/ashare-trade'); os.chdir('/Users/joker/coding/ashare-trade')
import risk_control as R
from research.f1_opt_engine import load_all, board_of, yearly, mdd, ann

P, C, ADV20, SEASONED, FAC = load_all()

def run3(n=4, rebal=60, size=(0.02,0.15), cost=0.005, min_adv=5e6,
         board_cap=None, stop=None, cash_on_stop=True):
    dates = C.index; cap = C * P['shares']
    rets, prev = [], set()
    for i in range(300, len(dates)-rebal-2, rebal):
        t, t1 = dates[i], dates[i+1]
        t2 = dates[min(i+1+rebal, len(dates)-1)]
        valid = SEASONED.loc[t] & (ADV20.loc[t] > min_adv) & C.loc[t].notna() & FAC.loc[t].notna()
        cp = cap.loc[t]; lo, hi = cp.quantile(size[0]), cp.quantile(size[1])
        valid &= ((cp >= lo) & (cp <= hi)).fillna(False)
        pool = valid[valid].index
        if len(pool) < n: continue
        ranked = FAC.loc[t, pool].nlargest(min(len(pool), max(n*8,40)))
        picks, cnt = [], {}
        for code in ranked.index:
            b = board_of(code)
            if board_cap is not None and cnt.get(b,0) >= board_cap: continue
            picks.append(code); cnt[b]=cnt.get(b,0)+1
            if len(picks)==n: break
        if len(picks) < n: continue
        seg = C.loc[t1:t2, picks].ffill()
        if len(seg) < 2: continue
        norm = seg.div(seg.iloc[0])
        daily = norm.pct_change(fill_method=None)
        if stop is not None:
            dead = pd.DataFrame(False, index=norm.index, columns=norm.columns)
            for col in norm.columns:
                trig = (norm[col] <= 1-stop).fillna(False)
                if trig.any():
                    dead.loc[trig.idxmax():, col] = True
            w = (~dead).astype(float).shift(1).fillna(1.0)
            denom = float(n) if cash_on_stop else w.sum(axis=1).replace(0,np.nan)
            pr = (daily*w).sum(axis=1)/denom
            # 卖出成本: 触发日按该股权重 0.5% 单向
            exit_cost = 0.0
            for col in norm.columns:
                trig = (norm[col] <= 1-stop).fillna(False)
                if trig.any() and trig.idxmax() in pr.index:
                    exit_cost += (1.0/n)*cost
            pr = pr.dropna()
            if len(pr): pr.iloc[0] -= exit_cost
        else:
            pr = norm.mean(axis=1).pct_change(fill_method=None).dropna()
        if len(pr)==0: continue
        cur=set(picks); to=1.0 if not prev else len(cur-prev)/max(len(cur),1)
        pr.iloc[0] -= to*2*cost
        prev=cur; rets.append(pr)
    r=pd.concat(rets).sort_index(); return r[~r.index.duplicated(keep='first')]

def timed(r, ma=15, cut=0.2):
    t,_=R.apply_index_filter(r, ma=ma, cut=cut, index_code='000852'); return t

BASE = timed(run3()); BY = yearly(BASE)
cands = {
 'stop20': dict(stop=0.20), 'stop25': dict(stop=0.25), 'stop30': dict(stop=0.30),
 'n6': dict(n=6), 'boardcap2': dict(board_cap=2),
 'stop30+boardcap2': dict(stop=0.30, board_cap=2),
}
out = {'基线': BY}
for k,kw in cands.items():
    out[k] = yearly(timed(run3(**kw)))
df = pd.DataFrame(out).T*100
df['全期年化'] = [ann(BASE)] + [ann(timed(run3(**kw))) for kw in cands.values()]
df['全期年化'] = df['全期年化']*100
df['MDD'] = [mdd(BASE)] + [mdd(timed(run3(**kw))) for kw in cands.values()]
df['MDD'] = df['MDD']*100
pd.set_option('display.width', 260)
print(df.round(2).to_string())
print()
print('=== 2020-2026 区间内，相对基线的变化 (pp) ===')
for k in out:
    if k=='基线': continue
    d = {y: round(out[k][y]*100 - BY[y]*100, 2) for y in range(2020,2027)}
    print(f'{k:18s}', d)
