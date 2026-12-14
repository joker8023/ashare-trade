#!/usr/bin/env python3
"""Goal-15: Douyin "小市值 + 低价" monthly rotation strategy (long-only A-share).

Rules (from the video summary):
  - exclude ST, 次新, 停牌, very low price (<3 yuan)
  - rank by small market cap + low absolute price
  - monthly rebalance: signal last trading day, buy next trading day open, equal weight N=10
  - 0.5% one-way cost, no leverage, no short
"""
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
    # exclude BJ (4/8 prefix)
    is_bj=np.array([str(x)[0] in "48" for x in cols])
    # month-end signal dates
    s=pd.Series(dates,index=dates)
    month_end=set(s.groupby(s.index.to_period("M")).max().tolist())
    sig_days=[i for i,t in enumerate(dates) if t in month_end and i>=300 and i+1<len(dates)]
    print("month-end signals",len(sig_days),flush=True)

    def pick(i, mode="combo", n=10, min_price=3.0, cap_pct=0.20):
        valid=(seasoned[i])&(~np.isnan(c_arr[i]))&(adv_arr[i]>5e6)&(~st_arr[i])&(~is_bj)
        valid&=(rc_arr[i]>=min_price)&np.isfinite(cap_arr[i])
        idxs=np.where(valid)[0]
        if len(idxs)<n: return None
        cap=cap_arr[i,idxs]; price=rc_arr[i,idxs]
        rc_=pd.Series(cap).rank(pct=True).to_numpy()
        rp=pd.Series(price).rank(pct=True).to_numpy()
        if mode=="combo":
            score=0.5*rc_+0.5*rp
        elif mode=="cap_then_price":
            keep=rc_<=cap_pct
            if keep.sum()<n: keep=rc_<=max(cap_pct, n/len(idxs)*2)
            score=np.where(keep,rp,9.0)
        elif mode=="cap":
            score=rc_
        elif mode=="price":
            score=rp
        order=idxs[np.argsort(score)][:n]
        return order

    def run(mode="combo", n=10, min_price=3.0, cost=0.005):
        # build target weights at each month-end, execute next open
        cash=1.0; shares={}; last={}; navs=[]; nav_dates=[]
        pending=None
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
                order=pick(i,mode,n,min_price)
                if order is not None and len(order)==n:
                    wt=np.ones(n)/n
                    pending={int(code):float(x) for code,x in zip(order,wt)}
        ser=pd.Series(navs,index=dates[nav_dates])
        return ser.pct_change().dropna()

    rows=[]
    for mode in ("combo","cap_then_price","cap","price"):
        for n in (10,20):
            r=run(mode,n,3.0)
            sm=ma_scale(r,D.idx,ma=30,cut=0.0,hyst=0.0)
            r_t=sm*r - sm.diff().abs().fillna(0.0)*0.005
            for lab,rr in (("raw",r),("ma30",r_t)):
                ss={}
                for per,a,b in (("full",FULL,None),("post",POST,None),("oos",OOS,None)):
                    ss[per]=stats(rr.loc[a:b] if b else rr.loc[a:])
                rows.append(dict(mode=mode,n=n,timing=lab,
                    full_ann=ss["full"]["ann"],full_mdd=ss["full"]["mdd"],full_cal=ss["full"]["calmar"],
                    post_ann=ss["post"]["ann"],post_mdd=ss["post"]["mdd"],post_cal=ss["post"]["calmar"],
                    oos_ann=ss["oos"]["ann"],oos_mdd=ss["oos"]["mdd"]))
                print(f"{mode:14s} N={n:2d} {lab:4s}: full {ss['full']['ann']*100:6.1f}%/{ss['full']['mdd']*100:6.1f}% | post {ss['post']['ann']*100:6.1f}%/{ss['post']['mdd']*100:6.1f}% cal {ss['post']['calmar']:.2f} | oos {ss['oos']['ann']*100:6.1f}%/{ss['oos']['mdd']*100:6.1f}%",flush=True)
    res=pd.DataFrame(rows); res.to_json(ROOT/"results"/"goal15_dual_low.json",orient="records",indent=1)
    print("\n=== 40/20 hits ===")
    for per in ("full","post","oos"):
        h=res[(res[per+"_ann"]>0.40)&(res[per+"_mdd"]>-0.20)]
        print(per,len(h))
        if len(h): print(h.to_string(index=False,float_format=lambda x:f"{x:.4f}"))
    print("\n=== best post calmar ===")
    print(res.sort_values("post_cal",ascending=False).head(10).to_string(index=False,float_format=lambda x:f"{x:.4f}"))

if __name__=="__main__":
    main()
