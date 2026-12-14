"""自适应择时精细搜索：波动窗口 × 分位阈值 × 快线 MA，目标全达年份不降"""
import sys, os, itertools
import numpy as np, pandas as pd
sys.path.insert(0,'/Users/joker/coding/ashare-trade'); os.chdir('/Users/joker/coding/ashare-trade')
import risk_control as R
from research.f1_opt_engine import yearly, mdd, ann

base=pd.read_pickle('results/attrib_2020_2022/base_rets.pkl')
idx=R._index_series('000852')
def sc(ma,cut=0.2):
    sig=(idx>idx.rolling(ma).mean()).shift(1)
    on=sig.reindex(base.index.union(idx.index)).ffill().reindex(base.index)
    return on.map({True:1.0,False:cut}).astype(float).fillna(1.0)
i=idx.reindex(base.index.union(idx.index)).ffill()
BASE_G=base*sc(15); BY=yearly(BASE_G)
S={m:sc(m) for m in [8,10,12,15]}

rows=[]
for win in [30,40,60,90,120,180]:
    vol=(i.pct_change().rolling(win).std()*np.sqrt(252)).shift(1).reindex(base.index).ffill()
    for q in [0.4,0.45,0.5,0.55,0.6,0.65,0.7]:
        thr=vol.expanding(min_periods=250).quantile(q)
        hi=(vol>thr).values
        for fast in [8,10,12]:
            Sx=pd.Series(np.where(hi, S[fast].values, S[15].values), index=base.index)
            g=base*Sx; y=yearly(g)
            viol=[k for k in y if y[k]<BY[k]-1e-9]
            rows.append({'win':win,'q':q,'fast':fast,'y2020':y[2020],'y2022':y[2022],
                         'd2020':y[2020]-BY[2020],'d2022':y[2022]-BY[2022],
                         'n_viol':len(viol),'viol':','.join(map(str,viol)),
                         'ann':ann(g),'mdd':mdd(g),'turn':float(Sx.diff().abs().fillna(0).sum())})
df=pd.DataFrame(rows)
df.to_csv('results/attrib_2020_2022/opt_adaptive.csv',index=False)
pd.set_option('display.width',250)
print('组合数',len(df))
print()
print('=== 全达年份不降 + 2020/2022 双升 ===')
z=df[(df.n_viol==0)&(df.d2020>0)&(df.d2022>0)].sort_values('ann',ascending=False)
print(z.assign(**{c:(z[c]*100).round(2) for c in ['y2020','y2022','d2020','d2022','ann','mdd']}).to_string(index=False) if len(z) else '无')
print()
print('=== 违反<=1 年 + 双升（按违反年数、年化排序）===')
z2=df[(df.n_viol<=1)&(df.d2020>0)&(df.d2022>0)].sort_values(['n_viol','ann'],ascending=[True,False])
print(z2.head(20).assign(**{c:(z2.head(20)[c]*100).round(2) for c in ['y2020','y2022','d2020','d2022','ann','mdd']}).to_string(index=False))
