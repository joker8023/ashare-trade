#!/usr/bin/env python3
"""Goal-16: RSRS timing overlay on the dual-low (small-cap + low-price) strategy."""
from __future__ import annotations
import sys
from pathlib import Path
import numpy as np, pandas as pd

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from research.f1_lab import stats

POST="2015-01-01"; OOS="2023-07-01"

def rsrs_z(idx, N=18, M=600):
    h=idx["high"].astype(float); l=idx["low"].astype(float)
    cov=h.rolling(N).cov(l); var=l.rolling(N).var()
    beta=cov/var
    z=(beta-beta.rolling(M).mean())/beta.rolling(M).std()
    return beta,z

def main():
    r=pd.read_csv(ROOT/"results"/"goal15_dual_low_daily.csv",index_col=0,parse_dates=True).iloc[:,0]
    idx=pd.read_pickle(ROOT/"data"/"index_sh000852_daily.pkl")
    idx["date"]=pd.to_datetime(idx["date"]); idx=idx.set_index("date").sort_index()
    idx=idx.reindex(r.index.union(idx.index)).ffill().reindex(r.index)
    print("r",len(r),r.index.min().date(),r.index.max().date(),"idx",idx.index.min().date(),idx.index.max().date())
    rows=[]
    for N in (18,24):
      for M in (300,600):
        beta,z=rsrs_z(idx,N,M)
        for thr in (0.5,0.7,0.9,1.1):
          for cut in (0.0,0.2):
            exp=(z>thr).astype(float)*1.0
            exp=exp.where(exp>0,cut)
            e=exp.shift(1).fillna(1.0)  # signal at close t -> apply t+1
            rr=r*e - e.diff().abs().fillna(0.0)*0.005
            ss={}
            for per,a,b in (("full","2015-01-01",None),("post",POST,None),("oos",OOS,None)):
                ss[per]=stats(rr.loc[a:b] if b else rr.loc[a:])
            rows.append(dict(N=N,M=M,thr=thr,cut=cut,
                full_ann=ss["full"]["ann"],full_mdd=ss["full"]["mdd"],full_cal=ss["full"]["calmar"],
                post_ann=ss["post"]["ann"],post_mdd=ss["post"]["mdd"],post_cal=ss["post"]["calmar"],
                oos_ann=ss["oos"]["ann"],oos_mdd=ss["oos"]["mdd"]))
            print(f"N={N} M={M} thr={thr} cut={cut}: full {ss['full']['ann']*100:6.1f}%/{ss['full']['mdd']*100:6.1f}% | oos {ss['oos']['ann']*100:6.1f}%/{ss['oos']['mdd']*100:6.1f}%",flush=True)
    res=pd.DataFrame(rows); res.to_json(ROOT/"results"/"goal16_rsrs.json",orient="records",indent=1)
    print("\n=== 40/20 hits ===")
    for per in ("full","post","oos"):
        h=res[(res[per+"_ann"]>0.40)&(res[per+"_mdd"]>-0.20)]
        print(per,len(h))
        if len(h): print(h.to_string(index=False,float_format=lambda x:f"{x:.4f}"))
    print("\n=== best post calmar ===")
    print(res.sort_values("post_cal",ascending=False).head(8).to_string(index=False,float_format=lambda x:f"{x:.4f}"))

if __name__=="__main__":
    main()
