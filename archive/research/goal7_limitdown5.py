#!/usr/bin/env python3
"""Goal-7 v5: illiquid limit-down reversal (capacity-limited), long-only slots."""
from __future__ import annotations
import sys, time
from pathlib import Path
import numpy as np, pandas as pd

ROOT = Path(__file__).resolve().parents[1]

def stats(r):
    r=r.dropna()
    if len(r)<2: return dict(ann=np.nan,mdd=np.nan,sharpe=np.nan,calmar=np.nan,vol=np.nan)
    eq=(1+r).cumprod(); yrs=len(r)/252.0
    ann=eq.iloc[-1]**(1/yrs)-1 if eq.iloc[-1]>0 else np.nan
    mdd=(eq/eq.cummax()-1).min(); vol=r.std()*np.sqrt(252)
    return dict(ann=float(ann),mdd=float(mdd),sharpe=float(r.mean()*252/vol) if vol>0 else np.nan,
                calmar=float(ann/abs(mdd)) if mdd<0 else np.nan,vol=float(vol))

def main():
    t0=time.time()
    d=pd.read_pickle(ROOT/"data"/"pivots_2020_clean.pkl")
    o,c=d["open"],d["close"]; rc=d["raw_close"]; amt=d["amount"]; mcap=d["mktcap"]
    dates=c.index; cols=list(c.columns); n_d=len(dates); n_s=len(cols)
    rr=rc.pct_change(fill_method=None).to_numpy()
    is_star=np.array([str(x).startswith("688") for x in cols]); is_gem=np.array([str(x).startswith("30") for x in cols])
    gem20=np.asarray(dates>=pd.Timestamp("2020-08-24"))[:,None]
    thr=np.where(is_star[None,:]|(gem20&is_gem[None,:]),0.195,0.095)
    hit=rr<=-thr+0.004
    prev=np.vstack([np.zeros((1,n_s),bool),hit[:-1]])
    fd=hit&~prev
    seasoned=(~np.isnan(c.to_numpy()))&(~np.isnan(c.shift(250).to_numpy()))
    adv20=amt.rolling(20,min_periods=10).mean().to_numpy()
    st=c.pct_change(fill_method=None).abs().rolling(250,min_periods=120).max().to_numpy()<=0.055
    oa,ca=o.to_numpy(),c.to_numpy(); mcap_a=mcap.to_numpy(); amt_a=amt.to_numpy()

    def make_sig(min_adv,max_adv,size_hi):
        sig={}
        for i in range(260,n_d-1):
            m=fd[i]&seasoned[i]&(adv20[i]>min_adv)&(adv20[i]<=max_adv)&(~st[i])&np.isfinite(mcap_a[i])
            codes=np.where(m)[0]
            if len(codes)==0: continue
            v=codes[np.isfinite(mcap_a[i,codes])]
            lo=np.nanquantile(mcap_a[i,v],0.0); hi=np.nanquantile(mcap_a[i,v],size_hi)
            codes=codes[(mcap_a[i,codes]>=lo)&(mcap_a[i,codes]<=hi)]
            if len(codes): sig[i]=codes
        return sig

    def run_slot(s,H,sig,max_pos,sort,cost):
        pos={}; cash=1.0; last={}; navs=[]
        for i in range(260,n_d):
            if i%H==s and i>260:
                val=cash
                for code,q in pos.items():
                    px=oa[i,code]
                    if not np.isfinite(px): px=last.get(code,ca[i-1,code])
                    val+=q*px
                if pos: val*=(1-cost)
                pos={}
                if (i-1) in sig and val>0:
                    codes=sig[i-1].copy()
                    if sort=="adv": codes=codes[np.argsort(adv20[i-1,codes])]
                    elif sort=="drop": codes=codes[np.argsort(rr[i-1,codes])]
                    codes=codes[:max_pos]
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

    def run(H,sig,max_pos,sort,cost):
        df=pd.concat({s:run_slot(s,H,sig,max_pos,sort,cost) for s in range(H)},axis=1).dropna(how="any")
        port=df.mean(axis=1); r=port.pct_change().dropna()
        r=r[r.index>=pd.Timestamp("2013-01-01")]
        return r,port

    rows=[]
    for (lo,hi,sz) in [(2e6,2e7,0.50),(5e6,3e7,0.60),(1e7,5e7,1.0),(2e6,2e7,1.0)]:
        sig=make_sig(lo,hi,sz)
        print(f"\n=== adv {lo/1e6:.0f}-{hi/1e6:.0f}M size<={sz} signaldays={len(sig)} ===",flush=True)
        for H in (5,10,20):
            for mp in (10,20):
                r,s=run(H,sig,mp,"adv",0.005); stt=stats(r)
                rows.append(dict(adv=f"{lo/1e6:.0f}-{hi/1e6:.0f}",size=sz,H=H,N=mp,**stt))
                print(f"H={H:2d} N={mp:2d}: ann={stt['ann']*100:7.1f}% mdd={stt['mdd']*100:7.1f}% sh={stt['sharpe']:.2f} cal={stt['calmar']:.2f}",flush=True)
    pd.DataFrame(rows).to_json(ROOT/"results"/"goal7_limitdown5_probe.json",orient="records",indent=1)
    print(f"{time.time()-t0:.0f}s")

if __name__=="__main__":
    main()
