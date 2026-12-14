#!/usr/bin/env python3
"""Goal-10 (round 4): does inverse-vol / capped weighting improve long-only Calmar?

Simple full-rebalance cohort engine (3 offsets, R=60, N=15, Amihud microcap).
Compares equal weight vs inverse-vol vs inverse-vol with a weight cap.
No leverage, no short, A-share stocks only, 0.5% one-way cost.
"""
from __future__ import annotations
import sys, time
from pathlib import Path
import numpy as np, pandas as pd

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from research.f1_lab import Data, stats, ma_scale
from research.step1_factor_scan import build_all_factors

FULL_START="2011-09-27"; POST_START="2015-01-01"; OOS_START="2023-07-01"

def apply_scale(r,s,cost=0.005):
    s=s.reindex(r.index).fillna(1.0).clip(0.0,1.0)
    return s*r - s.diff().abs().fillna(0.0)*cost

def main():
    t0=time.time()
    D=Data(); facs=build_all_factors(D)
    fac=facs["amihud_60"]
    gate=facs["nomax_40"].rank(axis=1,pct=True)>=0.20
    c=D.c; mktcap=D.mktcap; adv20=D.adv20; st=D.st
    ret=D.ret
    vol20=ret.rolling(20,min_periods=10).std()
    dates=D.dates; cols=list(c.columns)
    c_arr=c.to_numpy(); vol_arr=vol20.to_numpy(); fac_arr=fac.to_numpy()
    gate_arr=gate.to_numpy(); st_arr=st.to_numpy(); adv_arr=adv20.to_numpy()
    cap_arr=mktcap.to_numpy(); dates_idx={t:i for i,t in enumerate(dates)}

    def run_cohort(offset, mode="equal", cap=1.0, cost=0.005):
        sig_days=list(range(300+offset, len(dates)-2, 60))
        cash=1.0; shares={}; last={}; navs=[]; nav_dates=[]
        # execute at t+1 close
        pending=None
        for i in range(300+offset, len(dates)):
            # execute pending target at today's close
            if pending is not None:
                # sell all
                for code,q in list(shares.items()):
                    px=c_arr[i,code]
                    if np.isfinite(px):
                        cash+=q*px*(1-cost); del shares[code]
                # buy
                tgt=pending
                nav_now=cash
                for code,w in tgt.items():
                    px=c_arr[i,code]
                    if np.isfinite(px) and px>0 and w>0:
                        budget=nav_now*w
                        if budget>cash: budget=cash
                        shares[code]=budget*(1-cost)/px
                        cash-=budget
                pending=None
            # mark
            val=cash
            for code,q in shares.items():
                px=c_arr[i,code]
                if np.isfinite(px): last[code]=px
                val+=q*last.get(code,0.0)
            navs.append(val); nav_dates.append(i)
            # new signal at today's close -> execute tomorrow
            if i in sig_days and i+1 < len(dates):
                valid=(~np.isnan(c_arr[i])) & (~np.isnan(fac_arr[i])) & (adv_arr[i]>5e6) & gate_arr[i] & (~st_arr[i])
                cp=cap_arr[i]
                if np.isfinite(cp).sum()>100:
                    lo=np.nanquantile(cp,np.float64(0.02)); hi=np.nanquantile(cp,np.float64(0.12))
                    valid &= (cp>=lo)&(cp<=hi)
                idxs=np.where(valid)[0]
                if len(idxs)>=15:
                    order=idxs[np.argsort(-fac_arr[i,idxs])][:15]
                    if mode=="equal":
                        w=np.ones(len(order))/len(order)
                    elif mode=="invvol":
                        v=vol_arr[i,order]
                        v=np.where(np.isfinite(v)&(v>0),v,np.nanmedian(v))
                        raw=1.0/v; raw=raw/raw.sum()
                        w=np.minimum(raw,cap); w=w/w.sum()
                    else:
                        w=np.ones(len(order))/len(order)
                    pending={int(code):float(wi) for code,wi in zip(order,w)}
        s=pd.Series(navs,index=dates[nav_dates])
        return s.pct_change().dropna()

    rows=[]
    for mode,cap in [("equal",1.0),("invvol",0.10),("invvol",0.12),("invvol",0.15)]:
        rs=[]
        for off in (0,20,40):
            rs.append(run_cohort(off,mode,cap).rename(off))
        df=pd.concat(rs,axis=1).dropna(how="any")
        r=df.mean(axis=1)
        # MA30 timing
        sm=ma_scale(r,D.idx,ma=30,cut=0.0,hyst=0.0)
        r_t=apply_scale(r,sm)
        for lab,rr in [("raw",r),("ma30",r_t)]:
            for per,a,b in [("full",FULL_START,None),("post",POST_START,None),("oos",OOS_START,None)]:
                z=rr.loc[a:b] if b else rr.loc[a:]
                stt=stats(z)
                rows.append(dict(mode=mode,cap=cap,timing=lab,period=per,ann=stt["ann"],mdd=stt["mdd"],sharpe=stt["sharpe"],calmar=stt["calmar"]))
        print(f"{mode} cap={cap}: post raw {stats(r.loc[POST_START:])['ann']*100:.1f}%/{stats(r.loc[POST_START:])['mdd']*100:.1f}% "
              f"ma30 {stats(r_t.loc[POST_START:])['ann']*100:.1f}%/{stats(r_t.loc[POST_START:])['mdd']*100:.1f}%",flush=True)
    res=pd.DataFrame(rows)
    res.to_json(ROOT/"results"/"goal10_weighting.json",orient="records",indent=1)
    print("\n=== 40/20 hits ===")
    for per in ("full","post","oos"):
        h=res[(res.period==per)&(res.ann>0.40)&(res.mdd>-0.20)]
        print(per,len(h))
        if len(h): print(h.to_string(index=False,float_format=lambda x:f"{x:.4f}"))
    print("\n=== best post calmar ===")
    print(res[res.period=="post"].sort_values("calmar",ascending=False).head(8).to_string(index=False,float_format=lambda x:f"{x:.4f}"))
    print(f"{time.time()-t0:.0f}s")

if __name__=="__main__":
    main()
