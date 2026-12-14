# SUPERSEDED: slot accounting bug. Use goal7_limitdown4/5.py.
#!/usr/bin/env python3
"""Goal-7 v2: overlapping-cohort limit-down reversal, long-only.

Cohort slot s holds 1/H of NAV, entered at t+1 open after signal at t close,
exited at open H days later. No leverage. Costs on both legs.
"""
from __future__ import annotations
import sys, time, json
from pathlib import Path
import numpy as np, pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

def stats(r):
    r = r.dropna()
    if len(r) < 2: return dict(ann=np.nan,mdd=np.nan,sharpe=np.nan,calmar=np.nan,vol=np.nan)
    eq=(1+r).cumprod(); yrs=len(r)/252.0
    ann=eq.iloc[-1]**(1/yrs)-1 if eq.iloc[-1]>0 else np.nan
    mdd=(eq/eq.cummax()-1).min(); vol=r.std()*np.sqrt(252)
    return dict(ann=float(ann),mdd=float(mdd),sharpe=float(r.mean()*252/vol) if vol>0 else np.nan,
                calmar=float(ann/abs(mdd)) if mdd<0 else np.nan,vol=float(vol))

def main():
    t0=time.time()
    d=pd.read_pickle(ROOT/"data"/"pivots_2020_clean.pkl")
    o,h,l,c=d["open"],d["high"],d["low"],d["close"]
    rc=d["raw_close"]; amt=d["amount"]; mcap=d["mktcap"]
    dates=c.index; cols=list(c.columns); n_d=len(dates); n_s=len(cols)
    raw_ret=rc.pct_change(fill_method=None).to_numpy()
    is_star=np.array([str(x).startswith("688") for x in cols]); is_gem=np.array([str(x).startswith("30") for x in cols])
    gem20=np.asarray(dates>=pd.Timestamp("2020-08-24"))[:,None]
    thr=np.where(is_star[None,:]|(gem20&is_gem[None,:]),0.195,0.095)
    hit_dn=(raw_ret<=-thr+0.004)
    first_dn=hit_dn & ~np.vstack([np.zeros((1,n_s),bool),hit_dn[:-1]])
    seasoned=(~np.isnan(c.to_numpy()))&(~np.isnan(c.shift(250).to_numpy()))
    adv20=amt.rolling(20,min_periods=10).mean().to_numpy()
    st=d["close"].pct_change(fill_method=None).abs().rolling(250,min_periods=120).max().to_numpy()<=0.055
    oa,ca=o.to_numpy(),c.to_numpy(); mcap_a=mcap.to_numpy(); amt_a=amt.to_numpy()

    # Precompute signal candidates per day
    sig={}
    for i in range(260,n_d-1):
        m=first_dn[i]&seasoned[i]&(adv20[i]>1e7)&(~st[i])&np.isfinite(mcap_a[i])
        if not m.any(): continue
        codes=np.where(m)[0]
        sig[i]=codes
    print("signal days",len(sig),"avg",np.mean([len(v) for v in sig.values()]),f"{time.time()-t0:.0f}s",flush=True)

    def run(H=9, max_pos=20, sort="drop", cost=0.005, size_hi=0.75, topn=None, start="2012-01-01"):
        # state per slot
        slots=[dict(codes={}, entry_day=None)]*H
        nav=1.0; navs=[]; nav_dates=[]; gross=[]
        last_px={}
        for i in range(260,n_d):
            # at open: slots scheduled to refresh at this i (entered at i-H)
            s=i%H
            sl=slots[s]
            # sell old at open
            proceeds=0.0
            for code,sh in sl["codes"].items():
                px=oa[i,code]
                if not np.isfinite(px): px=last_px.get(code,sh["px"])
                proceeds+=sh["qty"]*px*(1-cost)
            # compute NAV at open (cash not tracked; we treat each slot independently)
            if sl["entry_day"] is not None:
                # slot value = proceeds; arrive as new capital
                pass
            # buy today's signals at open with slot budget = proceeds (or 1/H initial)
            budget=proceeds if proceeds>0 else (nav/H if sl["entry_day"] is None else 0.0)
            # handle first-ever
            new={}
            if (i-1) in sig and budget>0:
                codes=sig[i-1].copy()
                # optional size filter
                valid=codes[np.isfinite(mcap_a[i-1,codes])]
                if len(valid)>0:
                    lo=np.nanquantile(mcap_a[i-1,valid],0.0); hi=np.nanquantile(mcap_a[i-1,valid],size_hi)
                    codes=codes[(mcap_a[i-1,codes]>=lo)&(mcap_a[i-1,codes]<=hi)]
                if sort=="drop": codes=codes[np.argsort(raw_ret[i-1,codes])]
                elif sort=="amt": codes=codes[np.argsort(-amt_a[i-1,codes])]
                elif sort=="small": codes=codes[np.argsort(mcap_a[i-1,codes])]
                if topn: codes=codes[:topn]
                elif len(codes)>max_pos: codes=codes[:max_pos]
                if len(codes)>0:
                    per=budget/len(codes)
                    for code in codes:
                        px=oa[i,code]
                        if not np.isfinite(px) or px<=0: continue
                        qty=per*(1-cost)/px
                        new[int(code)]=dict(qty=qty,px=px)
            slots[s]=dict(codes=new,entry_day=i)
            # mark to market at close for NAV
            val=0.0
            for s2,sl2 in enumerate(slots):
                for code,sh in sl2["codes"].items():
                    px=ca[i,code]
                    if np.isfinite(px): last_px[code]=px
                    val+=sh["qty"]*last_px.get(code,sh["px"])
            # cash = nav - invested? We don't track cash; instead compute slot values.
            # Reconstruct NAV: each slot's value = sum(qty*price); slots not yet started hold cash 1/H.
            # To keep it simple, compute total from slots and treat unstarted slots as cash pro-rata.
            navs.append(val); nav_dates.append(i)
        # Because slots are self-financing, val is total NAV in units of initial 1/H per slot.
        s=pd.Series(navs,index=dates[nav_dates])
        # normalize: slots each start with nav/H; sum=nav
        s=s/ (s.iloc[0]/1.0) if s.iloc[0]>0 else s
        s=s[s.index>=pd.Timestamp(start)]
        r=s.pct_change().dropna()
        return r,s

    print("\n=== cohort limit-down reversal (sort=drop) ===",flush=True)
    rows=[]
    for H in (5,9,15):
        for mp in (10,20,40):
            r,s=run(H=H,max_pos=mp)
            stt=stats(r); rows.append(dict(H=H,mp=mp,sort="drop",**stt))
            print(f"H={H:2d} N={mp:2d} drop: ann={stt['ann']*100:7.1f}% mdd={stt['mdd']*100:7.1f}% sh={stt['sharpe']:.2f} cal={stt['calmar']:.2f}",flush=True)
    print("\n=== sort variants H=9 N=20 ===",flush=True)
    for sort in ("drop","amt","small"):
        for mp in (10,20,40):
            r,s=run(H=9,max_pos=mp,sort=sort)
            stt=stats(r); rows.append(dict(H=9,mp=mp,sort=sort,**stt))
            print(f"H=9 N={mp:2d} {sort:5s}: ann={stt['ann']*100:7.1f}% mdd={stt['mdd']*100:7.1f}% sh={stt['sharpe']:.2f} cal={stt['calmar']:.2f}",flush=True)
    pd.DataFrame(rows).to_json(ROOT/"results"/"goal7_limitdown2_probe.json",orient="records",indent=1)
    print(f"{time.time()-t0:.0f}s")

if __name__=="__main__":
    main()
