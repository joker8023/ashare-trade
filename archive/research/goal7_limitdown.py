# SUPERSEDED: position accounting bug (no slot isolation). Use goal7_limitdown4/5.py.
#!/usr/bin/env python3
"""Goal-7: pure long-only limit-down reversal portfolio.

Signal (t close): first limit-down in >=2 days, liquid, non-ST, sized.
Entry: t+1 open (executable: limit-down queue gives buyers fills).
Exit: close after H trading days (or stop).
No leverage, no short, A-share stocks only.
"""
from __future__ import annotations
import sys, time, itertools, json
from pathlib import Path
import numpy as np, pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

def stats(r):
    r = r.dropna()
    eq = (1+r).cumprod()
    yrs = len(r)/252.0
    ann = eq.iloc[-1]**(1/yrs)-1 if len(r) and eq.iloc[-1]>0 else np.nan
    mdd = (eq/eq.cummax()-1).min() if len(r) else np.nan
    vol = r.std()*np.sqrt(252) if len(r)>1 else np.nan
    return dict(ann=float(ann), mdd=float(mdd), sharpe=float(r.mean()*252/vol) if vol>0 else np.nan,
                calmar=float(ann/abs(mdd)) if mdd<0 else np.nan, vol=float(vol), n=int(len(r)))

def main():
    t0=time.time()
    d = pd.read_pickle(ROOT/"data"/"pivots_2020_clean.pkl")
    o,h,l,c = d["open"],d["high"],d["low"],d["close"]
    rc = d["raw_close"]; amt=d["amount"]; mcap=d["mktcap"]
    dates=c.index; cols=list(c.columns)
    n_d=len(dates); n_s=len(cols)
    print("loaded", f"{time.time()-t0:.0f}s", flush=True)

    raw_ret = rc.pct_change(fill_method=None).to_numpy()
    is_star=np.array([str(x).startswith("688") for x in cols])
    is_gem=np.array([str(x).startswith("30") for x in cols])
    gem20=np.asarray(dates>=pd.Timestamp("2020-08-24"))[:,None]
    thr=np.where(is_star[None,:]|(gem20&is_gem[None,:]),0.195,0.095)
    hit_dn=(raw_ret<=-thr+0.004)
    # first limit-down: today down, previous day not down
    prev=np.vstack([np.zeros((1,n_s),bool), hit_dn[:-1]])
    first_dn=hit_dn & ~prev
    # tradable / universe
    seasoned=(~np.isnan(c.to_numpy())) & (~np.isnan(c.shift(250).to_numpy()))
    adv20=amt.rolling(20,min_periods=10).mean().to_numpy()
    st = d["close"].pct_change(fill_method=None).abs().rolling(250,min_periods=120).max().to_numpy() <= 0.055
    oa,ca,ha,la = o.to_numpy(),c.to_numpy(),h.to_numpy(),l.to_numpy()
    amt_a=amt.to_numpy(); mcap_a=mcap.to_numpy()
    # qfq daily return
    ret_a = np.vstack([np.full((1,n_s),np.nan), ca[1:]/ca[:-1]-1])

    # signal day t -> entry at t+1 open, exit at close t+1+H
    def simulate(H=9, max_pos=20, min_adv=2e7, size_lo=0.0, size_hi=0.6,
                 cost=0.005, stop=None, start="2012-01-01", regime=None, topn=None,
                 drop_min=0.0):
        # Build entries per day: list of codes
        entries={}
        for i in range(260, n_d-1):
            m = first_dn[i] & seasoned[i] & (adv20[i]>min_adv) & (~st[i])
            if not m.any(): continue
            # size filter by cross-sectional mktcap quantile among valid
            valid = m & np.isfinite(mcap_a[i])
            if valid.sum()==0: continue
            lo=np.nanquantile(mcap_a[i][valid], size_lo); hi=np.nanquantile(mcap_a[i][valid], size_hi)
            valid &= (mcap_a[i]>=lo)&(mcap_a[i]<=hi)
            if drop_min>0:
                # require event-day drop at least drop_min (raw)
                valid &= (raw_ret[i] <= -drop_min)
            codes=np.where(valid)[0]
            if len(codes)==0: continue
            # rank by event-day drop (most oversold) or by amount
            if topn:
                codes=codes[np.argsort(raw_ret[i,codes])[:topn]]
            elif len(codes)>max_pos:
                codes=codes[np.argsort(raw_ret[i,codes])[:max_pos]]
            entries[i]=codes
        # simulate
        cash=1.0; pos={}  # code -> dict(shares, entry_px, exit_i)
        nav_series=[]; idx_series=[]
        last_px={}
        for i in range(260, n_d):
            # 1) mark to market at today's open for existing positions (use prior close for nav)
            # We process entries at open using today's open price.
            if (i-1) in entries:
                codes=entries[i-1]
                # target equal weight among existing + new (gross 1)
                n_new=len(codes)
                # compute nav at open using last close
                mv=sum(sh["shares"]*last_px.get(code, sh["entry_px"]) for code,sh in pos.items())
                nav=cash+mv
                if n_new>0:
                    # allocate equally: if existing positions, split 1/(n_existing+n_new) each
                    n_exist=len([k for k in pos if pos[k]["exit_i"]>i])
                    total=max(n_exist+n_new,1)
                    target_w=1.0/total
                    # sell down/exit not needed; approximate by cash allocation
                    # We'll simply buy each new with target_w*nav, subject to cash
                    for code in codes:
                        if code in pos: continue
                        px=oa[i,code]
                        if not np.isfinite(px) or px<=0: continue
                        budget=min(target_w*nav, cash)
                        if budget<=0: continue
                        sh=budget/px
                        cash-=budget
                        pos[code]=dict(shares=sh, entry_px=px, exit_i=i+1+H)
                        cash-=budget*cost
            # 2) mark to market at close
            mv=0.0
            for code,sh in list(pos.items()):
                px=ca[i,code]
                if np.isfinite(px): last_px[code]=px
                mv+=sh["shares"]*last_px.get(code,sh["entry_px"])
            nav=cash+mv
            # 3) exits at close
            for code,sh in list(pos.items()):
                if i>=sh["exit_i"]:
                    px=ca[i,code]
                    if np.isfinite(px):
                        cash += sh["shares"]*px*(1-cost)
                        del pos[code]
            # stop loss intraday? skip
            nav_series.append(nav); idx_series.append(i)
        nav_s=pd.Series(nav_series,index=dates[idx_series])
        nav_s=nav_s[nav_s.index>=pd.Timestamp(start)]
        r=nav_s.pct_change().dropna()
        return r, nav_s

    print("\n=== limit-down reversal, H=9, max20, cost 0.5% ===", flush=True)
    rows=[]
    for H in (3,5,9,15):
        for mp in (10,20,40):
            try:
                r,nav=simulate(H=H,max_pos=mp)
                s=stats(r)
                rows.append(dict(H=H,mp=mp,**s))
                print(f"H={H:2d} max={mp:2d}: ann={s['ann']*100:6.1f}% mdd={s['mdd']*100:6.1f}% sh={s['sharpe']:.2f} cal={s['calmar']:.2f}", flush=True)
            except Exception as e:
                print("ERR",H,mp,e, flush=True)
    pd.DataFrame(rows).to_json(ROOT/"results"/"goal7_limitdown_probe.json",orient="records",indent=1)

if __name__=="__main__":
    main()
