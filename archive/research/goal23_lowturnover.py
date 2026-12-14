#!/usr/bin/env python3
"""Goal-23: diagnosis-driven fix — the gross strategy is ~48%/-19%; costs kill it.

Tests low-turnover variants:
  - stock buffer (keep holdings if still in top K)
  - timing hysteresis / weekly / monthly / smoothed breadth
Aims to preserve the gross return while cutting the timing/stock turnover cost.
"""
from __future__ import annotations
import sys, itertools
from pathlib import Path
import numpy as np, pandas as pd

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from research.f1_lab import Data, stats

def main():
    D=Data(); c=D.c; rc=D.p["raw_close"]; mktcap=D.mktcap; adv20=D.adv20; st=D.st
    dates=D.dates; cols=[str(x) for x in c.columns]
    c_arr=c.to_numpy(); rc_arr=rc.to_numpy(); cap_arr=mktcap.to_numpy(); adv_arr=adv20.to_numpy(); st_arr=st.to_numpy()
    oa=D.p["open"].to_numpy()
    seasoned=(~np.isnan(c_arr))&(~np.isnan(c.shift(250).to_numpy()))
    is_bj=np.array([str(x)[0] in "48" for x in cols])
    s=pd.Series(dates,index=dates); month_end=set(s.groupby(s.index.to_period("M")).max().tolist())
    sig_days=[i for i,t in enumerate(dates) if t in month_end and i>=300 and i+1<len(dates)]
    ma20=c.rolling(20).mean(); breadth=((c>ma20).sum(axis=1)/c.notna().sum(axis=1)).reindex(dates).ffill()

    def base(n=5,k_hold=None,cost=0.0,w=0.5,mp=3.0):
        cash=1.0; pos={}; last={}; navs=[]; nd=[]; pending=None
        for i in range(300,len(dates)):
            if pending is not None:
                for code,q in list(pos.items()):
                    px=oa[i,code]
                    if np.isfinite(px): cash+=q*px*(1-cost); del pos[code]
                tgt=pending; nav_now=cash
                for code,wt in tgt.items():
                    px=oa[i,code]
                    if np.isfinite(px) and px>0 and wt>0:
                        budget=nav_now*wt
                        if budget>cash: budget=cash
                        pos[code]=budget*(1-cost)/px; cash-=budget
                pending=None
            val=cash
            for code,q in pos.items():
                px=c_arr[i,code]
                if np.isfinite(px): last[code]=px
                val+=q*last.get(code,0.0)
            navs.append(val); nd.append(i)
            if i in sig_days:
                valid=(seasoned[i])&(~np.isnan(c_arr[i]))&(adv_arr[i]>5e6)&(~st_arr[i])&(~is_bj)
                valid&=(cap_arr[i]>=1e9)&(cap_arr[i]<=1e10)&(rc_arr[i]>=mp)&(rc_arr[i]<=50)&np.isfinite(cap_arr[i])
                idxs=np.where(valid)[0]
                if len(idxs)>=n:
                    rcap=pd.Series(cap_arr[i,idxs]).rank(pct=True).to_numpy()
                    rp=pd.Series(rc_arr[i,idxs]).rank(pct=True).to_numpy()
                    score=(1-w)*rcap+w*rp
                    order=idxs[np.argsort(score)]
                    picks=[]
                    if k_hold is not None and pos:
                        topk=set(order[:k_hold].tolist())
                        picks=[code for code in pos if code in topk]
                        if len(picks)>n:
                            picks=picks[:n]
                    for code in order:
                        if len(picks)>=n: break
                        if int(code) not in picks: picks.append(int(code))
                    pending={int(code):1.0/n for code in picks[:n]}
        ser=pd.Series(navs,index=dates[nd]); return ser.pct_change().dropna()

    def timing(r,mode,th=0.30,th2=None,cost=0.005):
        b=breadth.reindex(r.index).ffill()
        if mode=="daily":
            e=(b>th).astype(float)
        elif mode=="hyst":
            e=[]; st_=1.0
            for x in b.values:
                if st_>=1.0 and x<th2: st_=0.0
                elif st_<1.0 and x>th: st_=1.0
                e.append(st_)
            e=pd.Series(e,index=r.index)
        elif mode=="weekly":
            e=(b>th).astype(float)
            e=e.where(pd.Series(r.index.weekday,index=r.index)==0).ffill().fillna(1.0)
        elif mode=="monthly":
            e=(b>th).astype(float)
            e=e.where(pd.Series(r.index.month,index=r.index)!=pd.Series(r.index.month,index=r.index).shift(1)).ffill().fillna(1.0)
        elif mode=="ma5":
            e=(b.rolling(5).mean()>th).astype(float)
        elif mode=="ma10":
            e=(b.rolling(10).mean()>th).astype(float)
        e=e*np.where(np.isin(r.index.month,[1,4,12]),0.0,1.0)
        e=pd.Series(e,index=r.index).shift(1).fillna(1.0)
        return r*e - e.diff().abs().fillna(0.0)*cost

    rows=[]
    for k_hold in (None,8,12,20):
        for base_cost in (0.0,0.005):
            r=base(n=5,k_hold=k_hold,cost=base_cost)
            for mode,th,th2 in [("daily",0.30,None),("hyst",0.40,0.30),("hyst",0.35,0.25),
                                ("weekly",0.30,None),("monthly",0.30,None),("ma5",0.30,None),("ma10",0.30,None)]:
                for tcost in (0.005,):
                    rr=timing(r,mode,th,th2,tcost)
                    f=stats(rr.loc["2015-01-01":]); o=stats(rr.loc["2023-07-01":])
                    rows.append(dict(k_hold=k_hold,base_cost=base_cost,mode=mode,th=th,th2=th2,
                        full_ann=f["ann"],full_mdd=f["mdd"],full_cal=f["calmar"],
                        oos_ann=o["ann"],oos_mdd=o["mdd"]))
                print(f"k={k_hold} basecost={base_cost} {mode} th={th}/{th2}: full {f['ann']*100:5.1f}%/{f['mdd']*100:5.1f}% | OOS {o['ann']*100:5.1f}%/{o['mdd']*100:5.1f}%",flush=True)
    df=pd.DataFrame(rows); df.to_json(ROOT/"results"/"goal23_lowturnover.json",orient="records",indent=1)
    print("\n=== full 40/20 hits ===")
    h=df[(df.full_ann>0.40)&(df.full_mdd>-0.20)]
    print(len(h)); print(h.to_string(index=False,float_format=lambda x:f"{x:.4f}") if len(h) else "")
    print("\n=== best full calmar ===")
    print(df.sort_values("full_cal",ascending=False).head(10).to_string(index=False,float_format=lambda x:f"{x:.4f}"))

if __name__=="__main__":
    main()
