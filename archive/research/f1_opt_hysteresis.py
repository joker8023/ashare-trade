"""非对称滞回择时：快线跌破降仓、慢线站上才回补（减少鞭打）"""
import sys, os, itertools
import numpy as np, pandas as pd
sys.path.insert(0,'/Users/joker/coding/ashare-trade'); os.chdir('/Users/joker/coding/ashare-trade')
import risk_control as R
from research.f1_opt_engine import yearly, mdd, ann

base=pd.read_pickle('results/attrib_2020_2022/base_rets.pkl')
idx=R._index_series('000852')
ma_cache={}
def ma_of(m):
    if m not in ma_cache:
        ma_cache[m]=idx.rolling(m).mean()
    return ma_cache[m]

def hysteresis(fast, slow, cut, base_scale=None):
    """快线跌破 -> 降仓; 慢线站上 -> 回满. 用 t-1 数据决策 t 日仓位"""
    i = idx.reindex(base.index.union(idx.index)).ffill()
    f = ma_of(fast).reindex(i.index).ffill()
    s = ma_of(slow).reindex(i.index).ffill()
    below = (i < f).shift(1).fillna(False)
    above = (i > s).shift(1).fillna(True)
    state = np.ones(len(i)); cur = 1.0
    for k in range(len(i)):
        if cur >= 1.0 and below.iloc[k]: cur = cut
        elif cur < 1.0 and above.iloc[k]: cur = 1.0
        state[k] = cur
    return pd.Series(state, index=i.index).reindex(base.index).fillna(1.0)

BASE_G = base*R.apply_index_filter(base, ma=15, cut=0.2, index_code='000852')[1]
BY=yearly(BASE_G); KEEP=[2021,2023,2024,2025,2026]
print('基线 2020=%.2f 2022=%.2f ann=%.2f mdd=%.2f' % (BY[2020]*100,BY[2022]*100,ann(BASE_G)*100,mdd(BASE_G)*100))
print()
rows=[]
for fast in [5,8,10,12,15]:
    for slow in [15,20,25,30,40,60]:
        if slow<=fast: continue
        for cut in [0.0,0.2]:
            S=hysteresis(fast,slow,cut)
            g=base*S; y=yearly(g); turn=S.diff().abs().fillna(0)
            viol_keep=[k for k in KEEP if y[k]<BY[k]-1e-9]
            viol_old=[k for k in y if k<2020 and y[k]<BY[k]-1e-9]
            rows.append({'fast':fast,'slow':slow,'cut':cut,'y2020':y[2020],'y2022':y[2022],
                         'd2020':y[2020]-BY[2020],'d2022':y[2022]-BY[2022],
                         'viol_keep':len(viol_keep),'viol_old':len(viol_old),
                         'viol_keep_y':','.join(map(str,viol_keep)),
                         'turn':float(turn.sum()),'ann':ann(g),'mdd':mdd(g)})
df=pd.DataFrame(rows)
df.to_csv('results/attrib_2020_2022/opt_hysteresis.csv', index=False)
pd.set_option('display.width',250)
print('=== 双升 且 2020-2026 表内无违反 ===')
z=df[(df.d2020>0)&(df.d2022>0)&(df.viol_keep==0)].sort_values('viol_old')
if len(z):
    print(z.assign(**{c:(z[c]*100).round(2) for c in ['y2020','y2022','d2020','d2022','ann','mdd']}).to_string(index=False))
else:
    print('无')
print()
print('=== 双升 且 全部年份无违反（若存在）===')
z2=df[(df.d2020>0)&(df.d2022>0)&(df.viol_keep==0)&(df.viol_old==0)]
print(z2.assign(**{c:(z2[c]*100).round(2) for c in ['y2020','y2022','d2020','d2022','ann','mdd']}).to_string(index=False) if len(z2) else '无')
