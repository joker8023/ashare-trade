#!/usr/bin/env python3
"""Goal-15b: dual low strategy + calendar seasonality filter (Jan/Apr/Dec weak for small caps)."""
from __future__ import annotations
import sys
from pathlib import Path
import numpy as np, pandas as pd

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from research.f1_lab import Data, stats, ma_scale

FULL="2010-01-01"; POST="2015-01-01"; OOS="2023-07-01"

def main():
    D=Data(); c=D.c; rc=D.p["raw_close"]; mktcap=D.mktcap; adv20=D.adv20; st=D.st
    dates=D.dates; cols=[str(x) for x in c.columns]
    c_arr=c.to_numpy(); rc_arr=rc.to_numpy(); cap_arr=mktcap.to_numpy(); adv_arr=adv20.to_numpy(); st_arr=st.to_numpy()
    oa=D.p["open"].to_numpy(); ca=c_arr
    seasoned=(~np.isnan(c_arr))&(~np.isnan(c.shift(250).to_numpy()))
    is_bj=np.array([str(x)[0] in "48" for x in cols])
    s=pd.Series(dates,index=dates)
    month_end=set(s.groupby(s.index.to_period("M")).max().tolist())
    sig_days=[i for i,t in enumerate(dates) if t in month_end and i>=300 and i+1<len(dates)]

    def pick(i,n=10,min_price=3.0):
        valid=(seasoned[i])&(~np.isnan(c_arr[i]))&(adv_arr[i]>5e6)&(~st_arr[i])&(~is_bj)
        valid&=(rc_arr[i]>=min_price)&np.isfinite(cap_arr[i])
        idxs=np.where(valid)[0]
        if len(idxs)<n: return None
        rc_=pd.Series(cap_arr[i,idxs]).rank(pct=True).to_numpy()
        rp=pd.Series(rc_arr[i,idxs]).rank(pct=True).to_numpy()
        score=0.5*rc_+0.5*rp
        return idxs[np.argsort(score)][:n]

    def run(n=10,cost=0.005):
        cash=1.0; shares={}; last={}; navs=[]; nav_dates=[]; pending=None
        for i in range(300,len(dates)):
            if pending is not None:
                for code,q in list(shares.items()):
                    px=oa[i,code]
                    if np.isfinite(px): cash+=q*px*(1-cost); del shares[code]
                tgt=pending; nav_now=cash
                for code,wt in tgt.items():
                    px=oa[i,code]
                    if np.isfinite(px) and px>0 and wt>0:
                        budget=nav_now*wt
                        if budget>cash: budget=cash
                        shares[code]=budget*(1-cost)/px; cash-=budget
                pending=None
            val=cash
            for code,q in shares.items():
                px=ca[i,code]
                if np.isfinite(px): last[code]=px
                val+=q*last.get(code,0.0)
            navs.append(val); nav_dates.append(i)
            if i in sig_days:
                order=pick(i,n)
                if order is not None and len(order)==n:
                    pending={int(code):1.0/n for code in order}
        ser=pd.Series(navs,index=dates[nav_dates])
        return ser.pct_change().dropna()

    r=run(10)
    r.to_csv(ROOT/"results"/"goal15_dual_low_daily.csv")
    print("base",stats(r.loc[POST:]),flush=True)

    months=r.index.month
    masks={
      "none": np.ones(len(r),bool),
      "skip_jan": months!=1,
      "skip_apr": months!=4,
      "skip_dec": months!=12,
      "skip_jan_apr": ~np.isin(months,[1,4]),
      "skip_jan_apr_dec": ~np.isin(months,[1,4,12]),
      "skip_jan_dec": ~np.isin(months,[1,12]),
    }
    rows=[]
    sm=ma_scale(r,D.idx,ma=30,cut=0.0,hyst=0.0)
    for name,mask in masks.items():
        for timing in ("raw","ma30"):
            # combined exposure: MA30 scale x calendar mask
            exp=pd.Series(mask.astype(float),index=r.index)
            e = exp if timing=="raw" else sm*exp
            rr = r*e - e.diff().abs().fillna(0.0)*0.005
            ss={}
            for per,a,b in (("full",FULL,None),("post",POST,None),("oos",OOS,None)):
                ss[per]=stats(rr.loc[a:b] if b else rr.loc[a:])
            rows.append(dict(mask=name,timing=timing,
                full_ann=ss["full"]["ann"],full_mdd=ss["full"]["mdd"],full_cal=ss["full"]["calmar"],
                post_ann=ss["post"]["ann"],post_mdd=ss["post"]["mdd"],post_cal=ss["post"]["calmar"],
                oos_ann=ss["oos"]["ann"],oos_mdd=ss["oos"]["mdd"]))
            print(f"{name:18s} {timing:4s}: full {ss['full']['ann']*100:6.1f}%/{ss['full']['mdd']*100:6.1f}% | post {ss['post']['ann']*100:6.1f}%/{ss['post']['mdd']*100:6.1f}% | oos {ss['oos']['ann']*100:6.1f}%/{ss['oos']['mdd']*100:6.1f}%",flush=True)
    res=pd.DataFrame(rows); res.to_json(ROOT/"results"/"goal15_calendar.json",orient="records",indent=1)
    print("\n=== 40/20 hits ===")
    for per in ("full","post","oos"):
        h=res[(res[per+"_ann"]>0.40)&(res[per+"_mdd"]>-0.20)]
        print(per,len(h))
        if len(h): print(h.to_string(index=False,float_format=lambda x:f"{x:.4f}"))
    print(res.sort_values("post_cal",ascending=False).head(8).to_string(index=False,float_format=lambda x:f"{x:.4f}"))

if __name__=="__main__":
    main()
