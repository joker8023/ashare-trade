# SUPERSEDED: slot accounting bug (shared dict / NaN prices). Use goal7_limitdown4/5.py.
#!/usr/bin/env python3
"""Goal-7 v3: H independent overlapping sub-portfolios (slots), long-only limit-down reversal."""
from __future__ import annotations
import sys, time
from pathlib import Path
import numpy as np, pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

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

    sig={}
    for i in range(260,n_d-1):
        m=first_dn[i]&seasoned[i]&(adv20[i]>1e7)&(~st[i])&np.isfinite(mcap_a[i])
        if m.any(): sig[i]=np.where(m)[0]
    print("signal days",len(sig),f"{time.time()-t0:.0f}s",flush=True)

    def run_slot(s,H,max_pos,sort,cost,size_hi=0.75,start_i=260):
        pos={}  # code->qty
        cash=1.0
        navs=[]; nav_dates=[]
        for i in range(start_i,n_d):
            trade = (i % H == s) and ((i-1) in sig)
            if i % H == s and i>start_i:
                # sell all at open
                val=cash
                for code,q in pos.items():
                    px=oa[i,code]
                    if not np.isfinite(px): px=ca[i-1,code]
                    val+=q*px
                val*= (1-cost)
                pos={}
                if (i-1) in sig and val>0:
                    codes=sig[i-1].copy()
                    valid=codes[np.isfinite(mcap_a[i-1,codes])]
                    if len(valid)>0:
                        lo=np.nanquantile(mcap_a[i-1,valid],0.0); hi=np.nanquantile(mcap_a[i-1,valid],size_hi)
                        codes=codes[(mcap_a[i-1,codes]>=lo)&(mcap_a[i-1,codes]<=hi)]
                    if sort=="drop": codes=codes[np.argsort(raw_ret[i-1,codes])]
                    elif sort=="amt": codes=codes[np.argsort(-amt_a[i-1,codes])]
                    elif sort=="small": codes=codes[np.argsort(mcap_a[i-1,codes])]
                    codes=codes[:max_pos]
                    if len(codes)>0:
                        per=val*(1-cost)/len(codes)
                        for code in codes:
                            px=oa[i,code]
                            if np.isfinite(px) and px>0:
                                pos[int(code)]=per/px
                        cash=0.0
                    else:
                        cash=val
                else:
                    cash=val
            elif i==start_i:
                # initialize slot at open with 1.0 cash, may buy if signal
                if (i-1) in sig:
                    codes=sig[i-1].copy()
                    codes=codes[:max_pos]
                    if len(codes)>0:
                        per=1.0*(1-cost)/len(codes)
                        for code in codes:
                            px=oa[i,code]
                            if np.isfinite(px) and px>0:
                                pos[int(code)]=per/px
                        cash=0.0
            # mark close
            val=cash
            for code,q in pos.items():
                px=ca[i,code]
                if not np.isfinite(px): px=ca[i-1,code]
                val+=q*px
            navs.append(val); nav_dates.append(i)
        s_=pd.Series(navs,index=dates[nav_dates])
        return s_

    def run(H,max_pos,sort,cost,size_hi=0.75):
        navs={}
        for s in range(H):
            navs[s]=run_slot(s,H,max_pos,sort,cost,size_hi)
        df=pd.concat(navs,axis=1)
        # align
        df=df.dropna(how="any")
        port=df.mean(axis=1)
        r=port.pct_change().dropna()
        r=r[r.index>=pd.Timestamp("2013-01-01")]
        return r,port

    rows=[]
    print("\n=== cohort limit-down reversal ===",flush=True)
    for H in (5,9,15):
        for mp in (10,20,40):
            r,s=run(H,mp,"drop",0.005); stt=stats(r); rows.append(dict(H=H,N=mp,sort="drop",**stt))
            print(f"H={H:2d} N={mp:2d} drop: ann={stt['ann']*100:7.1f}% mdd={stt['mdd']*100:7.1f}% sh={stt['sharpe']:.2f} cal={stt['calmar']:.2f}",flush=True)
    print("\n=== sort variants H=9 ===",flush=True)
    for sort in ("drop","amt","small"):
        for mp in (10,20,40):
            r,s=run(9,mp,sort,0.005); stt=stats(r); rows.append(dict(H=9,N=mp,sort=sort,**stt))
            print(f"H=9 N={mp:2d} {sort:5s}: ann={stt['ann']*100:7.1f}% mdd={stt['mdd']*100:7.1f}% sh={stt['sharpe']:.2f} cal={stt['calmar']:.2f}",flush=True)
    print("\n=== zero cost check H=9 ===",flush=True)
    for mp in (10,20,40):
        r,s=run(9,mp,"drop",0.0); stt=stats(r); rows.append(dict(H=9,N=mp,sort="drop",cost=0,**stt))
        print(f"H=9 N={mp:2d} drop cost0: ann={stt['ann']*100:7.1f}% mdd={stt['mdd']*100:7.1f}% sh={stt['sharpe']:.2f}",flush=True)
    pd.DataFrame(rows).to_json(ROOT/"results"/"goal7_limitdown3_probe.json",orient="records",indent=1)
    print(f"{time.time()-t0:.0f}s")

if __name__=="__main__":
    main()
