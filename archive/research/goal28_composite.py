#!/usr/bin/env python3
"""Goal-28: composite factor optimization on top of S1.

Score = weighted rank of: small size, low price, high amihud, low vol, low max.
Monthly N=5, breadth 0.25, Jan/Apr/Dec cash, 0.1% cost, 6% cash.
"""
from __future__ import annotations
import sys, itertools
from pathlib import Path
import numpy as np, pandas as pd

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from research.f1_lab import Data, stats
from research.step1_factor_scan import build_all_factors

def main():
    D=Data(); c=D.c; rc=D.p["raw_close"]; mktcap=D.mktcap; adv20=D.adv20; st=D.st
    facs=build_all_factors(D)
    ami=facs["amihud_60"].to_numpy(); lv=facs["lowvol_20"].to_numpy(); nm=facs["nomax_40"].to_numpy()
    dates=D.dates; cols=[str(x) for x in c.columns]
    c_arr=c.to_numpy(); rc_arr=rc.to_numpy(); cap_arr=mktcap.to_numpy(); adv_arr=adv20.to_numpy(); st_arr=st.to_numpy()
    oa=D.p["open"].to_numpy()
    seasoned=(~np.isnan(c_arr))&(~np.isnan(c.shift(250).to_numpy()))
    is_bj=np.array([str(x)[0] in "48" for x in cols])
    ma20=c.rolling(20).mean(); breadth=((c>ma20).sum(axis=1)/c.notna().sum(axis=1)).reindex(dates).ffill()
    sig=list(range(300,len(dates)-2,20)); sigset=set(sig)

    def run(weights,n=5,cost=0.001,mp=4.0):
        # weights: dict size/price/ami/lv/nm
        wsum=sum(weights.values()); wts={k:v/wsum for k,v in weights.items()}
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
                    nav_now=cash+sum(pos.get(code,0)*last.get(code,0) for code in pos); per=nav_now/n2
                    for code in pending:
                        px=oa[i,code]
                        if not np.isfinite(px) or px<=0: continue
                        cur=pos.get(code,0)*px; need=per-cur
                        if need>0:
                            budget=min(need,cash/(1+cost))
                            if budget>0:
                                pos[code]=pos.get(code,0)+budget*(1-cost)/px; cash-=budget; entry.setdefault(code,px)
                pending=None
            val=cash
            for code,q in pos.items():
                px=c_arr[i,code]
                if np.isfinite(px): last[code]=px
                val+=q*last.get(code,0.0)
            navs.append(val); nd.append(i)
            if i in sigset:
                valid=(seasoned[i])&(~np.isnan(c_arr[i]))&(adv_arr[i]>5e6)&(~st_arr[i])&(~is_bj)
                valid&=(cap_arr[i]>=1e9)&(cap_arr[i]<=1e10)&(rc_arr[i]>=mp)&(rc_arr[i]<=50)&np.isfinite(cap_arr[i])
                idxs=np.where(valid)[0]
                if len(idxs)>=n:
                    size=1-pd.Series(cap_arr[i,idxs]).rank(pct=True).to_numpy()
                    price=1-pd.Series(rc_arr[i,idxs]).rank(pct=True).to_numpy()
                    a=pd.Series(ami[i,idxs]).rank(pct=True).to_numpy()
                    l=pd.Series(lv[i,idxs]).rank(pct=True).to_numpy()
                    m=pd.Series(nm[i,idxs]).rank(pct=True).to_numpy()
                    score=(wts["size"]*size+wts["price"]*price+wts["ami"]*a+wts["lv"]*l+wts["nm"]*m)
                    order=idxs[np.argsort(-score)][:n]
                    pending={int(code):1.0/n for code in order}
        ser=pd.Series(navs,index=dates[nd]); r=ser.pct_change().dropna()
        b=breadth.reindex(r.index).ffill(); e=(b>0.25).astype(float)
        e=e.where(pd.Series(r.index.month,index=r.index)!=pd.Series(r.index.month,index=r.index).shift(1)).ffill().fillna(1.0)
        e=e*np.where(np.isin(r.index.month,[1,4,12]),0.0,1.0); e=pd.Series(e,index=r.index).shift(1).fillna(1.0)
        r=r*e - e.diff().abs().fillna(0.0)*cost
        return r

    configs=[
        ("S1_0.5_0.5",dict(size=0.5,price=0.5,ami=0,lv=0,nm=0)),
        ("C1",dict(size=0.4,price=0.2,ami=0.2,lv=0.1,nm=0.1)),
        ("C2",dict(size=0.35,price=0.15,ami=0.2,lv=0.15,nm=0.15)),
        ("C3",dict(size=0.3,price=0.2,ami=0.2,lv=0.2,nm=0.1)),
        ("C4",dict(size=0.4,price=0.3,ami=0,lv=0.2,nm=0.1)),
        ("C5",dict(size=0.5,price=0.2,ami=0,lv=0,nm=0.3)),
        ("C6",dict(size=0.3,price=0.3,ami=0.2,lv=0.1,nm=0.1)),
        ("C7",dict(size=0.25,price=0.25,ami=0.25,lv=0.15,nm=0.10)),
    ]
    rows=[]
    for name,wts in configs:
        r=run(wts)
        f=stats(r.loc["2015-01-01":]); o=stats(r.loc["2023-07-01":])
        # cash buffer to MDD 20% (if MDD deeper)
        fbuf=min(1.0,0.20/abs(f["mdd"])) if f["mdd"]<0 else 1.0
        ann_buf=(1+f["ann"])**fbuf-1 if np.isfinite(f["ann"]) else np.nan
        rows.append(dict(name=name,full_ann=f["ann"],full_mdd=f["mdd"],full_cal=f["calmar"],
                         oos_ann=o["ann"],oos_mdd=o["mdd"],buf=fbuf,buf_ann=ann_buf))
        print(f"{name:10s}: full {f['ann']*100:6.1f}%/{f['mdd']*100:6.1f}% cal {f['calmar']:.2f} | OOS {o['ann']*100:6.1f}%/{o['mdd']*100:6.1f}% | buf {fbuf:.2f} -> {ann_buf*100:6.1f}%/-20%",flush=True)
    df=pd.DataFrame(rows); df.to_json(ROOT/"results"/"goal28_composite.json",orient="records",indent=1)
    print("\nbest:")
    print(df.sort_values("full_cal",ascending=False).head(6).to_string(index=False,float_format=lambda x:f"{x:.4f}"))

if __name__=="__main__":
    main()
