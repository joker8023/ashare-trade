#!/usr/bin/env python3
"""Goal-25: cost x drawdown-brake grid for the best low-turnover strategy.

Question: at what execution cost + DD brake does the strategy reach 40/20?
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

    def base(n=5,stop=-0.12,cost=0.005,wprice=0.5):
        sig=list(range(300,len(dates)-2,20)); sigset=set(sig)
        cash=1.0; pos={}; last={}; entry={}; navs=[]; nd=[]; pending=None; psell=set()
        for i in range(300,len(dates)):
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
                    if np.isfinite(px) and px/entry.get(code,px)-1<=stop: psell.add(code)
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
        ser=pd.Series(navs,index=dates[nd]); return ser.pct_change().dropna()

    def monthly_timing(r,cost):
        b=breadth.reindex(r.index).ffill()
        e=(b>0.30).astype(float)
        e=e.where(pd.Series(r.index.month,index=r.index)!=pd.Series(r.index.month,index=r.index).shift(1)).ffill().fillna(1.0)
        e=e*np.where(np.isin(r.index.month,[1,4,12]),0.0,1.0)
        e=pd.Series(e,index=r.index).shift(1).fillna(1.0)
        return r*e - e.diff().abs().fillna(0.0)*cost

    def dd_brake(r,trig,cut,cost=0.005):
        eq=(1+r).cumprod(); peak=eq.cummax(); dd=eq/peak-1
        st=1.0; ex=[]
        for i in range(len(r)):
            if st>=1.0 and dd.iloc[i]<=trig: st=cut
            elif st<1.0 and dd.iloc[i]>=-0.05: st=1.0
            ex.append(st)
        e=pd.Series(ex,index=r.index).shift(1).fillna(1.0)
        return r*e - e.diff().abs().fillna(0.0)*cost

    rows=[]
    for stop in (-0.12,None):
        for cost in (0.001,0.0015,0.002,0.003,0.005):
            r=base(5,stop,cost)
            r=monthly_timing(r,cost)
            for brake in (None,-0.10,-0.12,-0.15):
                rr=r if brake is None else dd_brake(r,brake,0.2,0.005)
                f=stats(rr.loc["2015-01-01":]); o=stats(rr.loc["2023-07-01":])
                rows.append(dict(stop=stop,cost=cost,brake=brake,full_ann=f["ann"],full_mdd=f["mdd"],full_cal=f["calmar"],oos_ann=o["ann"],oos_mdd=o["mdd"]))
                print(f"stop={stop} cost={cost*100:.2f}% brake={brake}: full {f['ann']*100:5.1f}%/{f['mdd']*100:5.1f}% cal {f['calmar']:.2f} | OOS {o['ann']*100:5.1f}%/{o['mdd']*100:5.1f}%",flush=True)
    df=pd.DataFrame(rows); df.to_json(ROOT/"results"/"goal25_cost_dd.json",orient="records",indent=1)
    print("\n=== full 40/20 hits ===")
    h=df[(df.full_ann>0.40)&(df.full_mdd>-0.20)]
    print(len(h)); print(h.to_string(index=False,float_format=lambda x:f"{x:.4f}") if len(h) else "")
    print("\n=== closest (full ann + mdd) ===")
    df["gap"]=(0.40-df.full_ann).clip(lower=0)+((-0.20)-df.full_mdd).clip(lower=0)
    print(df.sort_values("gap").head(10).to_string(index=False,float_format=lambda x:f"{x:.4f}"))

if __name__=="__main__":
    main()
