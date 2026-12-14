import sys, numpy as np, pandas as pd
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
d=pd.read_pickle(ROOT/"data"/"pivots_2020_clean.pkl")
o,h,l,c=d["open"],d["high"],d["low"],d["close"]; rc=d["raw_close"]; amt=d["amount"]; mcap=d["mktcap"]
dates=c.index; cols=list(c.columns); n_d=len(dates); n_s=len(cols)
raw_ret=rc.pct_change(fill_method=None).to_numpy()
is_star=np.array([str(x).startswith("688") for x in cols]); is_gem=np.array([str(x).startswith("30") for x in cols])
gem20=np.asarray(dates>=pd.Timestamp("2020-08-24"))[:,None]
thr=np.where(is_star[None,:]|(gem20&is_gem[None,:]),0.195,0.095)
hit_dn=(raw_ret<=-thr+0.004)
prev=np.vstack([np.zeros((1,n_s),bool),hit_dn[:-1]])
first_dn=hit_dn&~prev
seasoned=(~np.isnan(c.to_numpy()))&(~np.isnan(c.shift(250).to_numpy()))
adv20=amt.rolling(20,min_periods=10).mean().to_numpy()
st=d["close"].pct_change(fill_method=None).abs().rolling(250,min_periods=120).max().to_numpy()<=0.055
oa,ca=o.to_numpy(),c.to_numpy(); mcap_a=mcap.to_numpy()
H=9; max_pos=20
entries={}
for i in range(260,n_d-1):
    m=first_dn[i]&seasoned[i]&(adv20[i]>2e7)&(~st[i])
    valid=m&np.isfinite(mcap_a[i])
    if valid.sum()==0: continue
    lo=np.nanquantile(mcap_a[i][valid],0.0); hi=np.nanquantile(mcap_a[i][valid],0.6)
    valid&=(mcap_a[i]>=lo)&(mcap_a[i]<=hi)
    codes=np.where(valid)[0]
    if len(codes)==0: continue
    codes=codes[np.argsort(raw_ret[i,codes])[:max_pos]]
    entries[i]=codes
print('entry days',len(entries),'avg names',np.mean([len(v) for v in entries.values()]))
cash=1.0;pos={};navs=[];last={};cost=0.005
for i in range(260,n_d):
    if (i-1) in entries:
        codes=entries[i-1]; nav_open=cash+sum(sh["shares"]*last.get(code,sh["entry_px"]) for code,sh in pos.items())
        n_exist=len([k for k in pos if pos[k]["exit_i"]>i]); n_new=len(codes); total=max(n_exist+n_new,1); tw=1.0/total
        for code in codes:
            px=oa[i,code]
            if not np.isfinite(px) or px<=0: continue
            budget=min(tw*nav_open,cash)
            if budget<=0: continue
            sh=budget/px; cash-=budget; cash-=budget*cost
            pos[code]=dict(shares=sh,entry_px=px,exit_i=i+1+H)
    mv=0.0
    for code,sh in list(pos.items()):
        px=ca[i,code]
        if np.isfinite(px): last[code]=px
        mv+=sh["shares"]*last.get(code,sh["entry_px"])
    nav=cash+mv
    for code,sh in list(pos.items()):
        if i>=sh["exit_i"]:
            px=ca[i,code]
            if np.isfinite(px):
                cash+=sh["shares"]*px*(1-cost); del pos[code]
    navs.append(nav)
s=pd.Series(navs,index=dates[260:])
print(s.describe())
print('min idx',s.idxmin(),s.min())
r=s.pct_change().dropna()
print('worst days'); print(r.nsmallest(5))
print('cash/min/max',cash, min(navs), max(navs))
print(s.iloc[::250].head(30))
