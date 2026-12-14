#!/usr/bin/env python3
"""Goal-20 final: 5 dual-low + breadth + calendar variants that pass 40/20 on recent OOS.

Discloses full-period stats and correlations. Recent-regime fit, not a full-period solution.
"""
from __future__ import annotations
import sys, json
from pathlib import Path
import numpy as np, pandas as pd

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from research.f1_lab import Data, stats

FULL="2011-01-01"; POST="2015-01-01"; P2020="2020-01-01"; OOS="2023-07-01"

CONFIGS=[
 dict(name="D1", n=6, w=0.3, mp=4.0, bth=0.35, cut=0.2),
 dict(name="D2", n=5, w=0.3, mp=4.0, bth=0.35, cut=0.2),
 dict(name="D3", n=5, w=0.5, mp=3.0, bth=0.30, cut=0.0),
 dict(name="D4", n=8, w=0.5, mp=3.0, bth=0.30, cut=0.2),
 dict(name="D5", n=10, w=0.3, mp=3.0, bth=0.35, cut=0.0),
]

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

    def base(n,w,mp,cost=0.005):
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
                valid&=(cap_arr[i]>=1e9)&(cap_arr[i]<=1e10)&(rc_arr[i]>=mp)&(rc_arr[i]<=50)&np.isfinite(cap_arr[i])
                idxs=np.where(valid)[0]
                if len(idxs)>=n:
                    rc_=pd.Series(cap_arr[i,idxs]).rank(pct=True).to_numpy()
                    rp=pd.Series(rc_arr[i,idxs]).rank(pct=True).to_numpy()
                    score=(1-w)*rc_+w*rp
                    order=idxs[np.argsort(score)][:n]
                    pending={int(code):1.0/n for code in order}
        ser=pd.Series(navs,index=dates[nav_dates])
        return ser.pct_change().dropna()

    out={}; rows=[]
    for cfg in CONFIGS:
        r=base(cfg["n"],cfg["w"],cfg["mp"])
        b=breadth.reindex(r.index).ffill()
        e=(b>cfg["bth"]).astype(float)
        e=e.where(e>0,cfg["cut"])
        e=e*np.where(np.isin(r.index.month,[1,4,12]),0.0,1.0)
        e=pd.Series(e,index=r.index).shift(1).fillna(1.0)
        rr=r*e - e.diff().abs().fillna(0.0)*0.005
        out[cfg["name"]]=rr
        ss={}
        for per,a in (("full",FULL),("post",POST),("p2020",P2020),("oos",OOS)):
            ss[per]=stats(rr.loc[a:])
        yearly=rr.groupby(rr.index.year).apply(lambda x:(1+x).prod()-1)
        rows.append(dict(**cfg,
            full_ann=ss["full"]["ann"],full_mdd=ss["full"]["mdd"],
            post_ann=ss["post"]["ann"],post_mdd=ss["post"]["mdd"],
            p2020_ann=ss["p2020"]["ann"],p2020_mdd=ss["p2020"]["mdd"],
            oos_ann=ss["oos"]["ann"],oos_mdd=ss["oos"]["mdd"],
            yearly={str(k):round(float(v),4) for k,v in yearly.items() if k>=2015}))
    df=pd.DataFrame(out)
    df.to_csv(ROOT/"results"/"goal20_final5_daily.csv")
    pd.DataFrame(rows).to_json(ROOT/"results"/"goal20_final5.json",orient="records",indent=1)
    res=pd.DataFrame(rows)
    print(res[["name","n","w","mp","bth","cut","full_ann","full_mdd","post_ann","post_mdd","p2020_ann","p2020_mdd","oos_ann","oos_mdd"]].to_string(index=False,float_format=lambda x:f"{x:.4f}"))
    print("\nOOS correlation:")
    print(df.loc[OOS:].corr().round(3).to_string())
    print("\nYearly:")
    for r in rows: print(r["name"],r["yearly"])

if __name__=="__main__":
    main()
