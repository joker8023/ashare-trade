#!/usr/bin/env python3
"""Goal-7 probe v2 (fixed): event forward returns using consistent raw-price signals
and qfq forward returns. No mixing of adjusted/unadjusted prices."""
from __future__ import annotations
import sys, time
from pathlib import Path
import numpy as np, pandas as pd

ROOT = Path(__file__).resolve().parents[1]

def fwd_stats(o, c, mask, h_days, cost=0.0):
    ent = o.shift(-1).to_numpy()
    ex = c.shift(-(1+h_days)).to_numpy()
    fr = ex/ent - 1
    x = fr[mask]
    x = x[np.isfinite(x)]
    if len(x)==0: return None
    return dict(n=len(x), mean=x.mean(), med=np.median(x), win=float((x>0).mean()),
                p10=np.percentile(x,10), p90=np.percentile(x,90))

def main():
    t0=time.time()
    d=pd.read_pickle(ROOT/"data"/"pivots_2020_clean.pkl")
    o,c,h,l=d["open"],d["close"],d["high"],d["low"]
    rc=d["raw_close"]; amt=d["amount"]; mcap=d["mktcap"]
    dates=c.index; cols=list(c.columns); n_s=len(cols)
    raw_ret=rc.pct_change(fill_method=None)
    rr=raw_ret.to_numpy()
    is_star=np.array([str(x).startswith("688") for x in cols]); is_gem=np.array([str(x).startswith("30") for x in cols])
    gem20=np.asarray(dates>=pd.Timestamp("2020-08-24"))[:,None]
    thr=np.where(is_star[None,:]|(gem20&is_gem[None,:]),0.195,0.095)
    hit_up=rr>=thr-0.004; hit_dn=rr<=-thr+0.004
    prev_up=np.vstack([np.zeros((1,n_s),bool),hit_up[:-1]])
    prev_dn=np.vstack([np.zeros((1,n_s),bool),hit_dn[:-1]])
    first_up=hit_up&~prev_up; first_dn=hit_dn&~prev_dn
    # 5-day prior return
    r5=(c/c.shift(5)-1).to_numpy(); r20=(c/c.shift(20)-1).to_numpy()
    # intraday close position in range
    rng=(h-l).to_numpy(); clpos=np.where(rng>0,(c-l).to_numpy()/rng,np.nan)
    # overnight gap and intraday move
    gap=(o/rc.shift(1)-1).to_numpy()
    intra=(rc/o-1).to_numpy()
    # 5-day big drop, first in 5d
    big5=r5<=-0.15
    prevbig5=np.vstack([np.zeros((5,n_s),bool),big5[:-5]])
    first_big5=big5&~prevbig5

    events={
      "first_limit_up": first_up,
      "first_limit_dn": first_dn,
      "first_big5_-15": first_big5,
      "big_drop_-7": rr<=-0.07,
      "clpos_low_10pct": (clpos<=0.10)&(rr<=-0.03),
      "gap_dn_-3": gap<=-0.03,
      "intra_dn_-5": intra<=-0.05,
      "r5_low_decile": (r5<=np.nanpercentile(r5,10,axis=1,keepdims=True))&np.isfinite(r5),
    }
    for name,mask in events.items():
        print(f"\n=== {name}: {int(np.nansum(mask))} events ===")
        for hd in (1,3,5,10,20):
            s=fwd_stats(o,c,mask,hd)
            if s: print(f"  {hd:2d}d: n={s['n']:7d} mean={s['mean']*100:6.2f}% med={s['med']*100:6.2f}% win={s['win']*100:4.1f}% p10={s['p10']*100:6.1f}%")
    print(f"\n{time.time()-t0:.0f}s")

if __name__=="__main__":
    main()
