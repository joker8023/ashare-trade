#!/usr/bin/env python3
"""Goal-8: 龙虎榜 net-buy portfolio, subperiod decay."""
from __future__ import annotations
import sys
from pathlib import Path
import numpy as np, pandas as pd

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))

def stats(r):
    r=r.dropna()
    if len(r)<2: return dict(ann=np.nan,mdd=np.nan,sharpe=np.nan,calmar=np.nan,vol=np.nan)
    eq=(1+r).cumprod(); yrs=len(r)/252.0
    ann=eq.iloc[-1]**(1/yrs)-1 if eq.iloc[-1]>0 else np.nan
    mdd=(eq/eq.cummax()-1).min(); vol=r.std()*np.sqrt(252)
    return dict(ann=float(ann),mdd=float(mdd),sharpe=float(r.mean()*252/vol) if vol>0 else np.nan,
                calmar=float(ann/abs(mdd)) if mdd<0 else np.nan,vol=float(vol))

def main():
    e=pd.read_pickle(ROOT/"data"/"_lhb"/"lhb_events_h5.pkl")
    d=pd.read_pickle(ROOT/"data"/"pivots_2020_clean.pkl")
    o,c=d["open"],d["close"]; dates=c.index; oa,ca=o.to_numpy(),c.to_numpy()
    date_pos={t:i for i,t in enumerate(dates)}
    e=e[~e.is_st].copy()
    e=e[e.reason!="delist"]
    e["i0"]=e.date.map(date_pos)
    e=e.dropna(subset=["i0"]); e["i0"]=e.i0.astype(int)

    def build_sig(thr, lo_mv, hi_mv):
        sig={}
        for i0,g in e[(e.net_ratio>=thr)&(e.circ_mv>=lo_mv)&(e.circ_mv<=hi_mv)].groupby("i0"):
            g=g.sort_values("net_ratio",ascending=False)
            sig[int(i0)]=g.j.to_numpy()
        return sig

    def run_slot(s,H,sig,max_pos,cost):
        pos={};cash=1.0;last={};navs=[]
        for i in range(260,len(dates)):
            if i%H==s and i>260:
                val=cash
                for code,q in pos.items():
                    px=oa[i,code]
                    if not np.isfinite(px): px=last.get(code,ca[i-1,code])
                    val+=q*px
                if pos: val*=(1-cost)
                pos={}
                if (i-1) in sig and val>0:
                    codes=sig[i-1][:max_pos]
                    if len(codes):
                        per=val*(1-cost)/len(codes)
                        for code in codes:
                            px=oa[i,code]
                            if np.isfinite(px) and px>0:
                                pos[int(code)]=per/px; last[int(code)]=px
                        cash=0.0
                    else: cash=val
                else: cash=val
            elif i==260 and (i-1) in sig:
                codes=sig[i-1][:max_pos]
                per=(1-cost)/max(len(codes),1)
                for code in codes:
                    px=oa[i,code]
                    if np.isfinite(px) and px>0: pos[int(code)]=per/px; last[int(code)]=px
                cash=0.0 if pos else 1.0
            val=cash
            for code,q in pos.items():
                px=ca[i,code]
                if np.isfinite(px): last[code]=px
                val+=q*last.get(code,0.0)
            navs.append(val)
        return pd.Series(navs,index=dates[260:])

    def run(H,sig,max_pos,cost):
        df=pd.concat({s:run_slot(s,H,sig,max_pos,cost) for s in range(H)},axis=1).dropna(how="any")
        port=df.mean(axis=1); r=port.pct_change().dropna()
        return r

    rows=[]
    for thr in (5,8,12,20):
        for H in (3,5,10):
            for mp in (10,20):
                sig=build_sig(thr,1e9,1e11)
                r=run(H,sig,mp,0.005)
                for label,a,b in [("full","2015-01-01","2026-12-31"),("2015-2017","2015-01-01","2017-12-31"),
                                  ("2018-2020","2018-01-01","2020-12-31"),("2021-2026","2021-01-01","2026-12-31"),
                                  ("2023-2026","2023-01-01","2026-12-31")]:
                    s=stats(r.loc[a:b]); rows.append(dict(thr=thr,H=H,N=mp,period=label,**s))
                s=stats(r)
                print(f"thr={thr} H={H} N={mp}: full {s['ann']*100:6.1f}%/{s['mdd']*100:6.1f}%",flush=True)
    pd.DataFrame(rows).to_json(ROOT/"results"/"goal8_lhb_portfolio.json",orient="records",indent=1)
    df=pd.DataFrame(rows)
    print("\n=== 2015-2017 best ===")
    print(df[df.period=="2015-2017"].sort_values("ann",ascending=False).head(8).to_string(index=False,float_format=lambda x:f"{x:.3f}"))
    print("\n=== 2023-2026 same configs ===")
    best=df[df.period=="2015-2017"].sort_values("ann",ascending=False).head(8)[["thr","H","N"]]
    m=df[df.period=="2023-2026"].merge(best,on=["thr","H","N"])
    print(m.to_string(index=False,float_format=lambda x:f"{x:.3f}"))

if __name__=="__main__":
    main()
