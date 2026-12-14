"""F1 优化：择时层参数扫描（复用 base_rets，秒级）——逐年对比基线"""
import pandas as pd, numpy as np, sys, os, json
sys.path.insert(0,'/Users/joker/coding/ashare-trade'); os.chdir('/Users/joker/coding/ashare-trade')
import risk_control as R
from pathlib import Path

D='results/attrib_2020_2022/'
base=pd.read_pickle(D+'base_rets.pkl')
BASE_TIMED,_=R.apply_index_filter(base, ma=15, cut=0.2, index_code='000852')

def yearly(r):
    return {int(y): float((1+x).prod()-1) for y,x in r.groupby(r.index.year)}

def mdd(r):
    eq=(1+r).cumprod(); return float((eq/eq.cummax()-1).min())

def ann(r):
    eq=(1+r).cumprod(); return float(eq.iloc[-1]**(252/len(r))-1)

by=yearly(BASE_TIMED)
print('基线(MA15/cut0.2) 2020=%.2f%% 2022=%.2f%% 全期年化=%.2f%% MDD=%.2f%%' % (
    by[2020]*100, by[2022]*100, ann(BASE_TIMED)*100, mdd(BASE_TIMED)*100))
print()
rows=[]
for ma in [5,8,10,12,15,18,20,25,30,40,60]:
    for cut in [0.0,0.1,0.2,0.3,0.5]:
        try:
            t,_=R.apply_index_filter(base, ma=ma, cut=cut, index_code='000852')
        except Exception:
            continue
        yy=yearly(t)
        # 约束: 除2020/2022外所有年份 >= 基线
        others=[y for y in yy if y not in (2020,2022) and y in by]
        viol=[y for y in others if yy[y] < by[y]-1e-9]
        worst=min([(yy[y]-by[y]) for y in others]) if others else 0
        rows.append({'ma':ma,'cut':cut,
                     'y2020':yy.get(2020),'y2022':yy.get(2022),
                     'd2020':yy.get(2020)-by[2020],'d2022':yy.get(2022)-by[2022],
                     'n_viol':len(viol),'worst_drop':worst,
                     'ann':ann(t),'mdd':mdd(t)})
df=pd.DataFrame(rows)
df.to_csv('results/attrib_2020_2022/opt_timing_sweep.csv', index=False)
pd.set_option('display.width',240)
print('=== 同时提升 2020 和 2022 的参数（按违反年份数排序）===')
ok=df[(df.d2020>0)&(df.d2022>0)].sort_values(['n_viol','worst_drop'])
print(ok.assign(**{c:(ok[c]*100).round(2) for c in ['y2020','y2022','d2020','d2022','worst_drop','ann','mdd']}).to_string(index=False))
print()
print('=== 违反 0 年的（若存在）===')
z=df[df.n_viol==0].sort_values('worst_drop',ascending=False)
print(z.assign(**{c:(z[c]*100).round(2) for c in ['y2020','y2022','d2020','d2022','worst_drop','ann','mdd']}).to_string(index=False) if len(z) else '无')
