#!/usr/bin/env python3
"""Goal-11: 股东户数变化 (shareholder concentration) event/panel study.

Hypothesis: 股东户数减少 (筹码集中) -> positive future returns; 增加 -> negative.
Long-only A-share, next-open entry, excess vs CSI1000.
"""
from __future__ import annotations
import sys, glob
from pathlib import Path
import numpy as np, pandas as pd

ROOT=Path(__file__).resolve().parents[1]

def load_gdhs():
    files=sorted(glob.glob(str(ROOT/"data"/"_gdhs"/"gdhs_*.pkl")))
    dfs=[]
    for f in files:
        x=pd.read_pickle(f)
        if len(x)==0: continue
        x["period"]=Path(f).stem.replace("gdhs_","")
        dfs.append(x)
    df=pd.concat(dfs,ignore_index=True)
    df["code"]=df["代码"].astype(str).str.zfill(6)
    df["ann"]=pd.to_datetime(df["公告日期"],errors="coerce")
    df["chg"]=pd.to_numeric(df["股东户数-增减比例"],errors="coerce")/100.0
    df["holders"]=pd.to_numeric(df["股东户数-本次"],errors="coerce")
    df["mv"]=pd.to_numeric(df["总市值"],errors="coerce")
    df=df.dropna(subset=["ann","chg"])
    # point-in-time: earliest announcement per code+period
    df=df.sort_values(["code","period","ann"]).drop_duplicates(["code","period"],keep="first")
    # clip extreme
    df["chg"]=df["chg"].clip(-1,3)
    return df

def main():
    g=load_gdhs()
    print("gdhs rows",len(g),g.ann.min().date(),g.ann.max().date(),"periods",g.period.nunique())
    d=pd.read_pickle(ROOT/"data"/"pivots_2020_clean.pkl")
    o,c=d["open"],d["close"]; amt=d["amount"]
    dates=c.index; cols={str(k):i for i,k in enumerate(c.columns)}
    oa,ca=o.to_numpy(),c.to_numpy()
    date_pos={t:i for i,t in enumerate(dates)}
    idx=pd.read_pickle(ROOT/"data"/"research_assets.pkl")["indices"]["000852"]
    idx=idx.reindex(dates).ffill().to_numpy()
    adv20=amt.rolling(20,min_periods=10).mean().to_numpy()
    st=c.pct_change(fill_method=None).abs().rolling(250,min_periods=120).max().to_numpy()<=0.055

    rows=[]
    for r in g.itertuples(index=False):
        j=cols.get(r.code)
        if j is None: continue
        i0=date_pos.get(r.ann)
        if i0 is None or i0+1>=len(dates): continue
        for H in (20,60):
            ex=i0+1+H
            if ex>=len(dates): continue
            if not(np.isfinite(oa[i0+1,j]) and np.isfinite(ca[ex,j]) and oa[i0+1,j]>0): continue
            sr=ca[ex,j]/oa[i0+1,j]-1
            mr=idx[ex]/idx[i0+1]-1
            rows.append(dict(date=r.ann,code=r.code,period=r.period,chg=r.chg,H=H,ret=sr,ex=sr-mr))
    e=pd.DataFrame(rows)
    print("events",len(e))
    for H in (20,60):
        x=e[e.H==H].copy()
        x["q"]=pd.qcut(x.chg,5,labels=False,duplicates="drop")
        print(f"\n=== H={H} n={len(x)} raw={x.ret.mean()*100:.2f}% excess={x.ex.mean()*100:.2f}% ===")
        print("by chg quintile (q0=most concentration, q4=most dilution):")
        print(x.groupby("q").agg(n=("ex","size"),chg=("chg","mean"),raw=("ret","mean"),excess=("ex","mean"),med=("ex","median")).round(4).to_string())
        print("q0 vs q4 spread:", round((x[x.q==0].ex.mean()-x[x.q==4].ex.mean())*100,2),"pp")
        if H==20:
            x["year"]=x.date.dt.year
            print("q0-q4 spread by year:")
            for y in sorted(x.year.unique()):
                z=x[x.year==y]
                print(f"  {y}: n={len(z):5d} q0={z[z.q==0].ex.mean()*100:6.2f}% q4={z[z.q==4].ex.mean()*100:6.2f}%")
            x.to_pickle(ROOT/"data"/"_gdhs"/"gdhs_events_h20.pkl")

if __name__=="__main__":
    main()
