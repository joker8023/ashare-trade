"""3C7-H vs 原版 F1：1/3/6m、1/2/3y、2020~2026 收益/MDD（截至 2026-12-04）"""
import sys, json
import pandas as pd, numpy as np
sys.path.insert(0,'.')
from research.f1_lab import Data, run, run_cohorts, overlay, ma_scale, evaluate

D=Data()
# 原版（文档口径）：单 cohort N4 + static shares
orig_static=run(D,n=4,rebal=60,cap_mode='static')
orig_static_s=overlay(orig_static,D.idx,'ma',ma=15,cut=0.2)
# 原版（daily mktcap 修正口径）：单 cohort N4
orig_daily=run(D,n=4,rebal=60,cap_mode='daily')
orig_daily_s=overlay(orig_daily,D.idx,'ma',ma=15,cut=0.2)
# 3C7-H：3 cohort x N7 + MA15 0.5% 滞回
h=run_cohorts(D,offsets=(0,20,40),n=7,rebal=60,cap_mode='daily')
h_s=ma_scale(h,D.idx,ma=15,cut=0.2,hyst=0.005)

WINDOWS=[('1m',21),('3m',63),('6m',126),('1y',252),('2y',504),('3y',756)]
YEARS=[2020,2021,2022,2023,2024,2025,2026]

def wstats(r):
    r=r.dropna()
    if len(r)<2: return dict(ret=np.nan,ann=np.nan,mdd=np.nan,sharpe=np.nan,n=len(r))
    eq=(1+r).cumprod(); n=len(r)
    ann=eq.iloc[-1]**(252/n)-1 if eq.iloc[-1]>0 else np.nan
    mdd=(eq/eq.cummax()-1).min()
    vol=r.std()*np.sqrt(252)
    return dict(ret=float(eq.iloc[-1]-1),ann=float(ann),mdd=float(mdd),
                sharpe=float(r.mean()*252/vol) if vol>0 else np.nan,n=int(n))

def trailing(r):
    out=[]
    for lab,n in WINDOWS:
        x=r.iloc[-n:] if len(r)>=n else r
        s=wstats(x); s['window']=lab; s['start']=str(x.index[0].date()); s['end']=str(x.index[-1].date()); out.append(s)
    return out

def yearly(r):
    out=[]
    for y in YEARS:
        x=r[r.index.year==y]; s=wstats(x); s['window']=str(y); s['start']=str(x.index[0].date()) if len(x) else ''; s['end']=str(x.index[-1].date()) if len(x) else ''; out.append(s)
    return out

series={
 'orig_static':(orig_static,orig_static_s),
 'orig_daily':(orig_daily,orig_daily_s),
 '3c7h':(h,h_s),
}
res={}
for name,(r,s) in series.items():
    g,n,t=evaluate(r,s,0.001)
    res[name]={'trailing_gross':trailing(g),'trailing_net_etf':trailing(n),
               'yearly_gross':yearly(g),'yearly_net_etf':yearly(n),
               'turnover_pa':float(t.sum()/(len(r)/252))}
json.dump(res,open('results/f1_3c7h_periods_20261204.json','w'),ensure_ascii=False,indent=2)

# Markdown
def fmt(v,pct=True):
    if v is None or (isinstance(v,float) and np.isnan(v)): return '—'
    return f'{v*100:+.2f}%' if pct else f'{v:.2f}'
lines=[]
lines.append('# 3C7-H vs 原版 F1：滚动区间 / 历年收益与最大回撤\n')
lines.append('> 数据 2026-12-04；毛口径（股票成本已扣，择时成本未扣）；净 ETF 另表。\n')
lines.append('## 1. 滚动区间（毛）\n')
lines.append('| 窗口 | 原版 static 收益/MDD | 原版 daily 收益/MDD | 3C7-H 收益/MDD |')
lines.append('|---|---:|---:|---:|')
for i,(lab,n) in enumerate(WINDOWS):
    a=res['orig_static']['trailing_gross'][i]; b=res['orig_daily']['trailing_gross'][i]; c=res['3c7h']['trailing_gross'][i]
    lines.append(f'| {lab} | {fmt(a["ret"])} / {fmt(a["mdd"])} | {fmt(b["ret"])} / {fmt(b["mdd"])} | **{fmt(c["ret"])} / {fmt(c["mdd"])}** |')
lines.append('\n## 2. 2020~2026 历年（毛）\n')
lines.append('| 年份 | 原版 static 收益/MDD | 原版 daily 收益/MDD | 3C7-H 收益/MDD |')
lines.append('|---|---:|---:|---:|')
for i,y in enumerate(YEARS):
    a=res['orig_static']['yearly_gross'][i]; b=res['orig_daily']['yearly_gross'][i]; c=res['3c7h']['yearly_gross'][i]
    lines.append(f'| {y} | {fmt(a["ret"])} / {fmt(a["mdd"])} | {fmt(b["ret"])} / {fmt(b["mdd"])} | **{fmt(c["ret"])} / {fmt(c["mdd"])}** |')
lines.append('\n## 3. 滚动区间（净 ETF 0.1%/单位换手）\n')
lines.append('| 窗口 | 原版 static 收益/MDD | 原版 daily 收益/MDD | 3C7-H 收益/MDD |')
lines.append('|---|---:|---:|---:|')
for i,(lab,n) in enumerate(WINDOWS):
    a=res['orig_static']['trailing_net_etf'][i]; b=res['orig_daily']['trailing_net_etf'][i]; c=res['3c7h']['trailing_net_etf'][i]
    lines.append(f'| {lab} | {fmt(a["ret"])} / {fmt(a["mdd"])} | {fmt(b["ret"])} / {fmt(b["mdd"])} | **{fmt(c["ret"])} / {fmt(c["mdd"])}** |')
lines.append('\n## 4. 2020~2026 历年（净 ETF）\n')
lines.append('| 年份 | 原版 static 收益/MDD | 原版 daily 收益/MDD | 3C7-H 收益/MDD |')
lines.append('|---|---:|---:|---:|')
for i,y in enumerate(YEARS):
    a=res['orig_static']['yearly_net_etf'][i]; b=res['orig_daily']['yearly_net_etf'][i]; c=res['3c7h']['yearly_net_etf'][i]
    lines.append(f'| {y} | {fmt(a["ret"])} / {fmt(a["mdd"])} | {fmt(b["ret"])} / {fmt(b["mdd"])} | **{fmt(c["ret"])} / {fmt(c["mdd"])}** |')
open('results/f1_3c7h_periods_20261204.md','w').write('\n'.join(lines))
print('\n'.join(lines))
