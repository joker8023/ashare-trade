"""F1 优化：结构性改动批量测试（板块上限/N/止损/规模带/换仓周期），逐年对比基线"""
import sys, os, json
import numpy as np, pandas as pd
sys.path.insert(0,'/Users/joker/coding/ashare-trade'); os.chdir('/Users/joker/coding/ashare-trade')
import risk_control as R
from research.f1_opt_engine import load_all, st_mask, board_of, yearly, mdd, ann

DATA = load_all()
P, C, ADV20, SEASONED, FAC = DATA

def run2(n=4, rebal=60, size=(0.02,0.15), cost=0.005, min_adv=5e6,
         board_cap=None, stop=None, trail=None):
    dates = C.index
    cap = C * P['shares']
    rets, prev = [], set()
    for i in range(300, len(dates)-rebal-2, rebal):
        t, t1 = dates[i], dates[i+1]
        t2 = dates[min(i+1+rebal, len(dates)-1)]
        valid = SEASONED.loc[t] & (ADV20.loc[t] > min_adv) & C.loc[t].notna() & FAC.loc[t].notna()
        cp = cap.loc[t]
        lo, hi = cp.quantile(size[0]), cp.quantile(size[1])
        valid &= ((cp >= lo) & (cp <= hi)).fillna(False)
        pool = valid[valid].index
        if len(pool) < n: continue
        ranked = FAC.loc[t, pool].nlargest(min(len(pool), max(n*8, 40)))
        picks, cnt = [], {}
        for code in ranked.index:
            b = board_of(code)
            if board_cap is not None and cnt.get(b,0) >= board_cap: continue
            picks.append(code); cnt[b] = cnt.get(b,0)+1
            if len(picks) == n: break
        if len(picks) < n: continue
        seg = C.loc[t1:t2, picks].ffill()
        if len(seg) < 2: continue
        norm = seg.div(seg.iloc[0])
        # 止损: 触及后该股转为现金(收益0)，不再参与
        if stop is not None or trail is not None:
            dead = pd.DataFrame(False, index=norm.index, columns=norm.columns)
            run_max = norm.cummax()
            for j, col in enumerate(norm.columns):
                trig = pd.Series(False, index=norm.index)
                if stop is not None:
                    trig |= (norm[col] <= 1-stop)
                if trail is not None:
                    trig |= (norm[col] <= run_max[col]*(1-trail))
                trig = trig.fillna(False)
                if trig.any():
                    first = trig.idxmax()
                    dead.loc[first:, col] = True
            w = (~dead).astype(float)
            # 当日仍按原权重计算，次日起停牌股收益归零
            w = w.shift(1).fillna(1.0)
            daily = norm.pct_change(fill_method=None)
            pr = (daily*w).sum(axis=1) / w.sum(axis=1).replace(0, np.nan)
            pr = pr.dropna()
        else:
            pr = norm.mean(axis=1).pct_change(fill_method=None).dropna()
        if len(pr)==0: continue
        cur = set(picks); to = 1.0 if not prev else len(cur-prev)/max(len(cur),1)
        pr.iloc[0] -= to*2*cost
        prev = cur; rets.append(pr)
    r = pd.concat(rets).sort_index(); return r[~r.index.duplicated(keep='first')]

def timed(r, ma=15, cut=0.2):
    t,_ = R.apply_index_filter(r, ma=ma, cut=cut, index_code='000852'); return t

BASE = timed(run2())
BY = yearly(BASE)
print('基线: 2020=%.2f%% 2022=%.2f%% ann=%.2f%% mdd=%.2f%%' % (BY[2020]*100, BY[2022]*100, ann(BASE)*100, mdd(BASE)*100))

variants = [
    ('board_cap=1', dict(board_cap=1)),
    ('board_cap=2', dict(board_cap=2)),
    ('n=5', dict(n=5)), ('n=6', dict(n=6)), ('n=8', dict(n=8)),
    ('stop=10%', dict(stop=0.10)), ('stop=15%', dict(stop=0.15)),
    ('stop=20%', dict(stop=0.20)), ('stop=25%', dict(stop=0.25)), ('stop=30%', dict(stop=0.30)),
    ('trail=15%', dict(trail=0.15)), ('trail=20%', dict(trail=0.20)), ('trail=25%', dict(trail=0.25)),
    ('size=0.02-0.10', dict(size=(0.02,0.10))), ('size=0.02-0.20', dict(size=(0.02,0.20))),
    ('size=0.05-0.15', dict(size=(0.05,0.15))),
    ('rebal=40', dict(rebal=40)), ('rebal=80', dict(rebal=80)),
    ('n=6+boardcap2', dict(n=6, board_cap=2)),
    ('n=4+stop20+boardcap1', dict(stop=0.20, board_cap=1)),
]
rows=[]
for name, kw in variants:
    try:
        r = run2(**kw); t = timed(r); yy = yearly(t)
        others = [y for y in yy if y not in (2020,2022) and y in BY]
        viol = [y for y in others if yy[y] < BY[y]-1e-9]
        rows.append({'variant':name,'y2020':yy[2020],'y2022':yy[2022],
                     'd2020':yy[2020]-BY[2020],'d2022':yy[2022]-BY[2022],
                     'n_viol':len(viol),'worst_drop':min(yy[y]-BY[y] for y in others),
                     'ann':ann(t),'mdd':mdd(t)})
        print(f'{name:24s} 2020={yy[2020]*100:7.2f}% 2022={yy[2022]*100:7.2f}% '
              f'd20={rows[-1]["d2020"]*100:+6.2f} d22={rows[-1]["d2022"]*100:+6.2f} '
              f'viol={len(viol):2d} worst={rows[-1]["worst_drop"]*100:+7.2f} ann={rows[-1]["ann"]*100:6.2f}%', flush=True)
    except Exception as e:
        print(name, 'ERR', str(e)[:80], flush=True)
df = pd.DataFrame(rows)
df.to_csv('results/attrib_2020_2022/opt_variants.csv', index=False)
print()
print('=== 同时提升 2020/2022 的变体 ===')
ok = df[(df.d2020>0)&(df.d2022>0)].sort_values(['n_viol','worst_drop'])
pd.set_option('display.width', 240)
print(ok.assign(**{c:(ok[c]*100).round(2) for c in ['y2020','y2022','d2020','d2022','worst_drop','ann','mdd']}).to_string(index=False) if len(ok) else '无')
