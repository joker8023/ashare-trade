#!/usr/bin/env python3
"""Goal-13: 限售解禁 event study, long-only A-share."""
from __future__ import annotations
import sys, glob
from pathlib import Path
import numpy as np, pandas as pd

ROOT=Path(__file__).resolve().parents[1]

def main():
    files=sorted(glob.glob(str(ROOT/"data"/"_unlock"/"unlock_*.pkl")))
    df=pd.concat([pd.read_pickle(f) for f in files],ignore_index=True)
    df["code"]=df["股票代码"].astype(str).str.zfill(6)
    df["date"]=pd.to_datetime(df["解禁时间"],errors="coerce")
    df["ratio"]=pd.to_numeric(df["占解禁前流通市值比例"],errors="coerce")
    df["mv"]=pd.to_numeric(df["实际解禁市值"],errors="coerce")
    df["typ"]=df["限售股类型"].astype(str)
    df=df.dropna(subset=["date","ratio"])
    df=df[df.date>=pd.Timestamp("2015-01-01")]
    df=df.sort_values(["code","date"]).drop_duplicates(["code","date"],keep="first")
    print("unlocks",len(df),df.date.min().date(),df.date.max().date())
    print(df.typ.value_counts().head(8).to_dict())

    d=pd.read_pickle(ROOT/"data"/"pivots_2020_clean.pkl")
    o,c=d["open"],d["close"]; amt=d["amount"]
    dates=c.index; cols={str(k):i for i,k in enumerate(c.columns)}
    oa,ca=o.to_numpy(),c.to_numpy(); date_pos={t:i for i,t in enumerate(dates)}
    idx=pd.read_pickle(ROOT/"data"/"research_assets.pkl")["indices"]["000852"]
    idx=idx.reindex(dates).ffill().to_numpy()
    st=c.pct_change(fill_method=None).abs().rolling(250,min_periods=120).max().to_numpy()<=0.055
    rows=[]
    for x in df.itertuples(index=False):
        j=cols.get(x.code)
        if j is None: continue
        i0=date_pos.get(x.date)
        if i0 is None or i0+1>=len(dates): continue
        for H in (20,60):
            ex=i0+1+H
            if ex>=len(dates): continue
            if not(np.isfinite(oa[i0+1,j]) and np.isfinite(ca[ex,j]) and oa[i0+1,j]>0): continue
            sr=ca[ex,j]/oa[i0+1,j]-1; mr=idx[ex]/idx[i0+1]-1
            rows.append(dict(date=x.date,code=x.code,typ=x.typ,ratio=x.ratio,mv=x.mv,H=H,ret=sr,ex=sr-mr,st=st[i0,j]))
    e=pd.DataFrame(rows)
    print("events",len(e))
    for H in (20,60):
        z=e[(e.H==H)&(~e.st)].copy()
        z["q"]=pd.qcut(z.ratio,5,labels=False,duplicates="drop")
        print(f"\n=== H={H} n={len(z)} raw={z.ret.mean()*100:.2f}% excess={z.ex.mean()*100:.2f}% ===")
        print("by unlock ratio quintile (q0=small, q4=large):")
        print(z.groupby("q").agg(n=("ex","size"),ratio=("ratio","mean"),raw=("ret","mean"),excess=("ex","mean"),med=("ex","median")).round(4).to_string())
        print("by type:")
        print(z.groupby("typ").ex.agg(["count","mean","median"]).round(4).sort_values("count",ascending=False).head(8).to_string())
        if H==20:
            z["year"]=z.date.dt.year
            print("q4-q0 spread by year:")
            for y in sorted(z.year.unique()):
                zz=z[z.year==y]
                print(f"  {y}: n={len(zz):5d} q0={zz[zz.q==0].ex.mean()*100:6.2f}% q4={zz[zz.q==4].ex.mean()*100:6.2f}%")

if __name__=="__main__":
    main()
