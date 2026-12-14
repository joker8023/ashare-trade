#!/usr/bin/env python3
"""Goal-8: earnings pre-announcement (业绩预告) PEAD, long-only A-share."""
from __future__ import annotations
import sys, glob
from pathlib import Path
import numpy as np, pandas as pd

ROOT = Path(__file__).resolve().parents[1]
POS = ["预增","略增","扭亏","续盈","减亏"]
NEG = ["预减","略减","首亏","增亏","续亏"]

def load_yjyg():
    files = sorted(glob.glob(str(ROOT/"data"/"_yjyg"/"yjyg_*.pkl")))
    dfs=[]
    for f in files:
        x=pd.read_pickle(f)
        if len(x): x["period"]=Path(f).stem.replace("yjyg_",""); dfs.append(x)
    df=pd.concat(dfs,ignore_index=True)
    df["code"]=df["股票代码"].astype(str).str.zfill(6)
    df["date"]=pd.to_datetime(df["公告日期"], errors="coerce")
    df["mag"]=pd.to_numeric(df["业绩变动幅度"], errors="coerce")
    # prefer 归母净利润 rows
    df["prio"]=(df["预测指标"]=="归属于上市公司股东的净利润").astype(int)
    df=df.sort_values(["code","date","prio"],ascending=[True,True,False])
    df=df.drop_duplicates(["code","date"],keep="first")
    df=df.dropna(subset=["date"])
    # point-in-time: keep earliest announcement per code+period (avoid later revisions)
    df=df.sort_values(["code","period","date"]).drop_duplicates(["code","period"],keep="first")
    df["is_st"]=df["股票简称"].astype(str).str.contains("ST",case=False,na=False)
    return df

def main():
    y=load_yjyg()
    print("yjyg rows",len(y),y.date.min(),y.date.max(),"periods",y.period.nunique())
    print(y["预告类型"].value_counts().to_dict())
    d=pd.read_pickle(ROOT/"data"/"pivots_2020_clean.pkl")
    o,c=d["open"],d["close"]; amt=d["amount"]; mcap=d["mktcap"]
    dates=c.index; cols={str(x):i for i,x in enumerate(c.columns)}
    oa,ca=o.to_numpy(),c.to_numpy(); amt_a=amt.to_numpy(); mcap_a=mcap.to_numpy()
    date_pos={t:i for i,t in enumerate(dates)}
    adv20=amt.rolling(20,min_periods=10).mean().to_numpy()
    # map events to index of announcement date, entry next open
    rows=[]
    for r in y.itertuples(index=False):
        j=cols.get(r.code)
        if j is None: continue
        i0=date_pos.get(r.date)
        if i0 is None or i0+1>=len(dates): continue
        if not np.isfinite(oa[i0+1,j]) or oa[i0+1,j]<=0: continue
        rows.append(dict(date=r.date,code=r.code,typ=r.预告类型,mag=r.mag,is_st=r.is_st,
                         period=r.period,i0=i0,j=j))
    ev=pd.DataFrame(rows)
    print("mapped",len(ev))
    for H in (10,20,40,60):
        rets=[]
        for r in ev.itertuples(index=False):
            ex=r.i0+1+H
            if ex>=len(dates): rets.append(np.nan); continue
            x=ca[ex,r.j]
            rets.append(x/oa[r.i0+1,r.j]-1 if np.isfinite(x) else np.nan)
        e=ev.copy(); e["ret"]=rets; e=e.dropna(subset=["ret"])
        print(f"\n=== H={H} n={len(e)} mean={e.ret.mean()*100:.2f}% med={e.ret.median()*100:.2f}% win={(e.ret>0).mean()*100:.1f}% ===")
        print("by type:")
        print(e.groupby("typ").ret.agg(["count","mean","median"]).round(4).to_string())
        pos=e[e.typ.isin(POS)].copy()
        pos["mq"]=pd.qcut(pos.mag,5,labels=False,duplicates="drop")
        print("positive type by magnitude quintile:")
        print(pos.groupby("mq").ret.agg(["count","mean","median"]).round(4).to_string())
        if H==20:
            e.to_pickle(ROOT/"data"/"_yjyg"/"pead_events_h20.pkl")

if __name__=="__main__":
    main()
