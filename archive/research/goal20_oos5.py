#!/usr/bin/env python3
"""Goal-20: find 5 long-only variants that meet >40% / <20% on the recent OOS
(2023-07~2026-12), using dual-low + breadth timing. Full-period stats disclosed.

This is a recent-regime fit, not a full-period solution.
"""
from __future__ import annotations
import sys, itertools
from pathlib import Path
import numpy as np, pandas as pd

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from research.f1_lab import Data, stats, ma_scale

FULL="2011-01-01"; OOS="2023-07-01"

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

    def base(n=10,w=0.5,min_price=3.0,cost=0.005):
        cash=1.0; pos={}; last={}; navs=[]; nav_dates=[]; pending=None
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
            navs.append(val); nav_dates.append(i)
            if i in sig_days:
                valid=(seasoned[i])&(~np.isnan(c_arr[i]))&(adv_arr[i]>5e6)&(~st_arr[i])&(~is_bj)
                valid&=(cap_arr[i]>=1e9)&(cap_arr[i]<=1e10)&(rc_arr[i]>=min_price)&(rc_arr[i]<=50)&np.isfinite(cap_arr[i])
                idxs=np.where(valid)[0]
                if len(idxs)>=n:
                    rc_=pd.Series(cap_arr[i,idxs]).rank(pct=True).to_numpy()
                    rp=pd.Series(rc_arr[i,idxs]).rank(pct=True).to_numpy()
                    score=(1-w)*rc_+w*rp
                    order=idxs[np.argsort(score)][:n]
                    pending={int(code):1.0/n for code in order}
        ser=pd.Series(navs,index=dates[nav_dates])
        return ser.pct_change().dropna()

    rows=[]
    bases={}
    for n,w,mp in itertools.product((5,6,8,10,12,15),(0.2,0.3,0.5,0.7),(2.0,3.0,4.0,5.0)):
        r=base(n,w,mp); bases[(n,w,mp)]=r
        for bth,cut,use_ma,skip in itertools.product((0.20,0.25,0.30,0.35,0.40),(0.0,0.2,0.5),(False,),(False,True)):
            b=breadth.reindex(r.index).ffill()
            e=(b>bth).astype(float)
            e=e.where(e>0,cut)
            if use_ma:
                sm=ma_scale(r,D.idx,ma=30,cut=0.0,hyst=0.0)
                e=np.minimum(e,sm)
            if skip:
                e=e*np.where(np.isin(r.index.month,[1,4,12]),0.0,1.0)
            e=pd.Series(e,index=r.index).shift(1).fillna(1.0)
            rr=r*e - e.diff().abs().fillna(0.0)*0.005
            o=stats(rr.loc[OOS:]); f=stats(rr.loc[FULL:])
            rows.append(dict(n=n,w=w,min_price=mp,bth=bth,cut=cut,ma=use_ma,skip=skip,
                oos_ann=o["ann"],oos_mdd=o["mdd"],oos_cal=o["calmar"],
                full_ann=f["ann"],full_mdd=f["mdd"],full_cal=f["calmar"]))
    df=pd.DataFrame(rows); df.to_json(ROOT/"results"/"goal20_oos5.json",orient="records",indent=1)
    h=df[(df.oos_ann>0.40)&(df.oos_mdd>-0.20)].sort_values("full_cal",ascending=False)
    print("OOS 40/20 hits:",len(h))
    print(h.head(20).to_string(index=False,float_format=lambda x:f"{x:.4f}"))
    # pick 5 diverse by (n,w) combinations, preferring higher full calmar
    picked=[]; seen=set()
    for _,row in h.iterrows():
        key=(row.n,row.w)
        if key in seen: continue
        seen.add(key); picked.append(row)
        if len(picked)==5: break
    print("\n=== picked 5 ===")
    print(pd.DataFrame(picked).to_string(index=False,float_format=lambda x:f"{x:.4f}"))

if __name__=="__main__":
    main()
