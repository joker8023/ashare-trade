#!/usr/bin/env python3
"""Goal-24: can lower turnover + stock stops preserve the gross alpha?

Tests rebalance frequency (20/60/120 days), N (5/10), stock stop (-12%),
and timing (none / monthly breadth). 0.5% one-way stock + timing cost.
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
    ma20=c.rolling(20).mean(); breadth=((c>ma20).sum(axis=1)/c.notna().sum(axis=1)).reindex(dates).ffill()
    N_D=len(dates)

    def run(rebal=60,n=5,stop=None,cost=0.005,timing="none",wprice=0.5):
        sig=list(range(300,N_D-2,rebal))
        sigset=set(sig)
        cash=1.0; pos={}; last={}; entry={}; navs=[]; nd=[]; pending=None; psell=set()
        for i in range(300,N_D):
            if psell:
                for code in list(psell):
                    if code in pos:
                        px=oa[i,code]
                        if np.isfinite(px): cash+=pos[code]*px*(1-cost); del pos[code]; entry.pop(code,None)
                psell=set()
            if pending is not None:
                for code in list(pos.keys()):
                    if code not in pending:
                        px=oa[i,code]
                        if np.isfinite(px): cash+=pos[code]*px*(1-cost); del pos[code]; entry.pop(code,None)
                n2=len(pending)
                if n2:
                    nav_now=cash+sum(pos.get(code,0)*last.get(code,0) for code in pos)
                    per=nav_now/n2
                    for code in pending:
                        px=oa[i,code]
                        if not np.isfinite(px) or px<=0: continue
                        cur=pos.get(code,0)*px; need=per-cur
                        if need>0:
                            budget=min(need,cash/(1+cost))
                            if budget>0:
                                pos[code]=pos.get(code,0)+budget*(1-cost)/px; cash-=budget
                                entry.setdefault(code,px)
                pending=None
            val=cash
            for code,q in pos.items():
                px=c_arr[i,code]
                if np.isfinite(px): last[code]=px
                val+=q*last.get(code,0.0)
            navs.append(val); nd.append(i)
            if stop is not None:
                for code,q in pos.items():
                    px=c_arr[i,code]
                    if not np.isfinite(px): continue
                    if px/entry.get(code,px)-1 <= stop: psell.add(code)
            if i in sigset:
                valid=(seasoned[i])&(~np.isnan(c_arr[i]))&(adv_arr[i]>5e6)&(~st_arr[i])&(~is_bj)
                valid&=(cap_arr[i]>=1e9)&(cap_arr[i]<=1e10)&(rc_arr[i]>=3)&(rc_arr[i]<=50)&np.isfinite(cap_arr[i])
                idxs=np.where(valid)[0]
                if len(idxs)>=n:
                    rcap=pd.Series(cap_arr[i,idxs]).rank(pct=True).to_numpy()
                    rp=pd.Series(rc_arr[i,idxs]).rank(pct=True).to_numpy()
                    score=(1-wprice)*rcap+wprice*rp
                    order=idxs[np.argsort(score)][:n]
                    pending={int(code):1.0/n for code in order}
        ser=pd.Series(navs,index=dates[nd]); r=ser.pct_change().dropna()
        if timing=="none":
            return r
        b=breadth.reindex(r.index).ffill()
        if timing=="monthly":
            e=(b>0.30).astype(float)
            e=e.where(pd.Series(r.index.month,index=r.index)!=pd.Series(r.index.month,index=r.index).shift(1)).ffill().fillna(1.0)
        else:
            e=(b>0.30).astype(float)
        e=e*np.where(np.isin(r.index.month,[1,4,12]),0.0,1.0)
        e=pd.Series(e,index=r.index).shift(1).fillna(1.0)
        return r*e - e.diff().abs().fillna(0.0)*cost

    rows=[]
    for rebal,n,stop,timing in itertools.product((20,60,120),(5,10),(None,-0.12),("none","monthly")):
        r=run(rebal,n,stop,0.005,timing)
        f=stats(r.loc["2015-01-01":]); o=stats(r.loc["2023-07-01":])
        rows.append(dict(rebal=rebal,n=n,stop=stop,timing=timing,full_ann=f["ann"],full_mdd=f["mdd"],full_cal=f["calmar"],oos_ann=o["ann"],oos_mdd=o["mdd"]))
        print(f"R={rebal:3d} N={n:2d} stop={stop} {timing:7s}: full {f['ann']*100:5.1f}%/{f['mdd']*100:5.1f}% cal {f['calmar']:.2f} | OOS {o['ann']*100:5.1f}%/{o['mdd']*100:5.1f}%",flush=True)
    df=pd.DataFrame(rows); df.to_json(ROOT/"results"/"goal24_lowcost.json",orient="records",indent=1)
    print("\n=== full 40/20 ===")
    h=df[(df.full_ann>0.40)&(df.full_mdd>-0.20)]; print(len(h)); print(h.to_string(index=False) if len(h) else "")
    print(df.sort_values("full_cal",ascending=False).head(6).to_string(index=False,float_format=lambda x:f"{x:.4f}"))

if __name__=="__main__":
    main()
