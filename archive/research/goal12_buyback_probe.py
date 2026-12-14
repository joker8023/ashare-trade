#!/usr/bin/env python3
"""Goal-12 probe: buyback (回购) event study, long-only A-share."""
from __future__ import annotations
import sys
from pathlib import Path
import numpy as np, pandas as pd

ROOT=Path(__file__).resolve().parents[1]

def main():
    import akshare as ak
    r=ak.stock_repurchase_em()
    r["code"]=r["股票代码"].astype(str).str.zfill(6)
    r["date"]=pd.to_datetime(r["回购起始时间"],errors="coerce")
    r["amt_lo"]=pd.to_numeric(r["计划回购金额区间-下限"],errors="coerce")
    r["amt_hi"]=pd.to_numeric(r["计划回购金额区间-上限"],errors="coerce")
    r["status"]=r["实施进度"].astype(str)
    r=r.dropna(subset=["date"])
    r=r[r.date>=pd.Timestamp("2010-01-01")]
    print("buybacks",len(r),r.date.min().date(),r.date.max().date())
    print(r.status.value_counts().to_dict())

    d=pd.read_pickle(ROOT/"data"/"pivots_2020_clean.pkl")
    o,c=d["open"],d["close"]; amt=d["amount"]
    dates=c.index; cols={str(k):i for i,k in enumerate(c.columns)}
    oa,ca=o.to_numpy(),c.to_numpy(); date_pos={t:i for i,t in enumerate(dates)}
    idx=pd.read_pickle(ROOT/"data"/"research_assets.pkl")["indices"]["000852"]
    idx=idx.reindex(dates).ffill().to_numpy()
    adv20=amt.rolling(20,min_periods=10).mean().to_numpy()
    rows=[]
    for x in r.itertuples(index=False):
        j=cols.get(x.code)
        if j is None: continue
        i0=date_pos.get(x.date)
        if i0 is None or i0+1>=len(dates): continue
        for H in (20,60):
            ex=i0+1+H
            if ex>=len(dates): continue
            if not(np.isfinite(oa[i0+1,j]) and np.isfinite(ca[ex,j]) and oa[i0+1,j]>0): continue
            sr=ca[ex,j]/oa[i0+1,j]-1; mr=idx[ex]/idx[i0+1]-1
            rows.append(dict(date=x.date,code=x.code,status=x.status,amt=x.amt_lo,H=H,ret=sr,ex=sr-mr,adv=adv20[i0,j]))
    e=pd.DataFrame(rows)
    print("events",len(e))
    for H in (20,60):
        z=e[e.H==H].copy()
        print(f"\n=== H={H} n={len(z)} raw={z.ret.mean()*100:.2f}% excess={z.ex.mean()*100:.2f}% ===")
        print(z.groupby("status").ex.agg(["count","mean","median"]).round(4).to_string())
        z["year"]=z.date.dt.year
        print("by year excess:", {int(k):round(v*100,2) for k,v in z.groupby("year").ex.mean().items()})
        # size of buyback relative to nothing: just quintile by amount
        z["q"]=pd.qcut(z.amt,5,labels=False,duplicates="drop")
        print("by planned amount quintile:")
        print(z.groupby("q").ex.agg(["count","mean","median"]).round(4).to_string())

if __name__=="__main__":
    main()
