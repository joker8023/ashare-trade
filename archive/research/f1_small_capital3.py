"""小资金贪心填仓：按手数分配 + 剩余资金继续加手，压低现金空转"""
import sys, os
import numpy as np, pandas as pd
from pathlib import Path
BASE=Path('/Users/joker/coding/ashare-trade'); os.chdir(BASE); sys.path.insert(0, str(BASE))
from research.f1_opt_engine import load_all

P,C,ADV20,SEASONED,FAC = load_all()
def picks_of(n=4, max_price=None):
    dates=C.index; cap=C*P['shares']; out={}
    for i in range(300, len(dates)-62, 60):
        t=dates[i]
        valid = SEASONED.loc[t] & (ADV20.loc[t]>5e6) & C.loc[t].notna() & FAC.loc[t].notna()
        cp_=cap.loc[t]; lo,hi=cp_.quantile(0.02),cp_.quantile(0.15)
        valid &= ((cp_>=lo)&(cp_<=hi)).fillna(False)
        if max_price is not None: valid &= (C.loc[t]<=max_price).fillna(False)
        pool=valid[valid].index
        if len(pool)<n: continue
        out[t]=list(FAC.loc[t,pool].nlargest(n).index)
    return out

def alloc(px, capital, lot=100, mode='equal'):
    n=len(px); sh=np.zeros(n); ok=~np.isnan(px)
    if ok.sum()==0: return sh
    if mode=='equal':
        target=capital/ok.sum()
        for j in range(n):
            if ok[j]: sh[j]=int(np.floor(target/px[j]/lot))*lot
        return sh
    # greedy: 先各买 1 手，再按目标权重缺口贪心加手
    for j in range(n):
        if ok[j] and px[j]*lot<=capital: sh[j]=lot
    target=capital/ok.sum()
    for _ in range(500):
        total=float(np.nansum(sh*px))
        best=-1; bestgap=-1
        for j in range(n):
            if not ok[j]: continue
            if total + lot*px[j] > capital + 1e-9: continue
            gap=target - sh[j]*px[j]
            if gap>bestgap: bestgap=gap; best=j
        if best<0: break
        sh[best]+=lot
    return sh

def sim(pk, capital, mode='equal'):
    rows=[]
    for t,codes in pk.items():
        i=C.index.get_loc(t); t1=C.index[i+1]; t2=C.index[min(i+61,len(C.index)-1)]
        px=np.array([C.loc[t1,c] if c in C.columns else np.nan for c in codes], float)
        sh=alloc(px, capital, mode=mode); mv=sh*px; inv=mv.sum()
        if inv<=0: continue
        end=np.array([sh[j]*(C.loc[t2,codes[j]] if (t2 in C.index and codes[j] in C.columns) else px[j]) if sh[j]>0 else 0.0 for j in range(len(codes))])
        rows.append({'rebal':t,'ret':(end.sum()+capital-inv-capital)/capital,'cash':(capital-inv)/capital,'nf':int((sh>0).sum())})
    return pd.DataFrame(rows)

def ann_of(df):
    return {int(y): float(np.prod(1+g['ret'])-1) for y,g in df.groupby(df['rebal'].dt.year)}

print('%-34s %7s %6s %9s %9s %9s %9s' % ('方案','空转%','满只','2020','2022','2025','2026'))
for name,cap,mx,mode in [
    ('理想等权(无本金约束)',10**9,None,'equal'),
    ('N=4 1万 等权',10000,None,'equal'),
    ('N=4 1万 等权+首手<=25',10000,25.0,'equal'),
    ('N=4 1万 贪心填仓',10000,None,'greedy'),
    ('N=4 1万 贪心+首手<=25',10000,25.0,'greedy'),
    ('N=4 2万 贪心+首手<=25',20000,25.0,'greedy'),
    ('N=4 1万 贪心+首手<=20',10000,20.0,'greedy'),
]:
    pk = picks_of(4, mx)
    df=sim(pk,cap,mode); a=ann_of(df)
    print('%-34s %6.1f%% %5.2f %8.2f%% %8.2f%% %8.2f%% %8.2f%%' % (
        name, df['cash'].mean()*100, df['nf'].mean(), a.get(2020,0)*100, a.get(2022,0)*100,
        a.get(2025,0)*100, a.get(2026,0)*100))
