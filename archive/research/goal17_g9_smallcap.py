#!/usr/bin/env python3
"""Goal-17: reproduce the "小市值低回撤 94.67%" strategy (technical core).

Rules from the article:
  - universe: 10-100亿 market cap, exclude 30/68, ST, 次新<375d, 停牌, price>50
  - sort by total mktcap asc; dynamic N = 3/3/4/5/6 based on 399101 close - MA10
  - weekly Tuesday rebalance, equal weight
  - January & April in cash
  - stop-loss -9%, take-profit +100%, market stop if 399101 daily return < -5%
  - 0.5% one-way cost
Fundamental filters (net profit>0, revenue>1亿) are NOT applied: no local financial data.
"""
from __future__ import annotations
import sys
from pathlib import Path
import numpy as np, pandas as pd

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from research.f1_lab import Data, stats

def main():
    D=Data(); c=D.c; rc=D.p["raw_close"]; mktcap=D.mktcap; adv20=D.adv20; st=D.st
    dates=D.dates; cols=[str(x) for x in c.columns]
    c_arr=c.to_numpy(); rc_arr=rc.to_numpy(); cap_arr=mktcap.to_numpy(); adv_arr=adv20.to_numpy(); st_arr=st.to_numpy()
    oa=D.p["open"].to_numpy()
    seasoned=(~np.isnan(c_arr))&(~np.isnan(c.shift(375).to_numpy()))
    is_bad_board=np.array([str(x).startswith("30") or str(x).startswith("68") for x in cols])
    # 399101 index
    idx=pd.read_pickle(ROOT/"data"/"index_sz399101_daily.pkl")
    idx["date"]=pd.to_datetime(idx["date"]); idx=idx.set_index("date").sort_index()
    idx=idx.reindex(dates).ffill()
    idx_close=idx["close"].to_numpy(); ma10=idx["close"].rolling(10).mean().to_numpy()
    idx_ret=idx["close"].pct_change().to_numpy()
    mkt_avg=D.ret.mean(axis=1).to_numpy()  # equal-weight all-stock daily return
    wd=dates.weekday
    month=dates.month

    def target_n(i):
        d=idx_close[i]-ma10[i]
        if not np.isfinite(d): return 4
        if d>=500: return 3
        if d>=200: return 3
        if d>=-200: return 4
        if d>=-500: return 5
        return 6

    def pick(i,n):
        valid=(seasoned[i])&(~np.isnan(c_arr[i]))&(adv_arr[i]>5e6)&(~st_arr[i])&(~is_bad_board)
        valid&=(cap_arr[i]>=1e9)&(cap_arr[i]<=1e10)&(rc_arr[i]<=50)
        idxs=np.where(valid)[0]
        if len(idxs)<n: return None
        order=idxs[np.argsort(cap_arr[i,idxs])][:n]
        return order

    def run(cost=0.005, start="2015-01-01"):
        cash=1.0; pos={}; last={}; entry={}; navs=[]; nav_dates=[]
        pending=None; pending_sell=set(); last_month=None
        for i in range(400,len(dates)):
            # month transition: Jan/Apr -> cash at first trading day
            if month[i] in (1,4) and (i==0 or month[i-1]!=month[i]):
                pending={}; pending_sell=set(pos.keys())
            # execute at open
            if pending_sell:
                for code in list(pending_sell):
                    if code in pos:
                        px=oa[i,code]
                        if np.isfinite(px):
                            cash+=pos[code]*px*(1-cost); del pos[code]; entry.pop(code,None)
                pending_sell=set()
            if pending is not None:
                # sell all not in target
                for code in list(pos.keys()):
                    if code not in pending:
                        px=oa[i,code]
                        if np.isfinite(px):
                            cash+=pos[code]*px*(1-cost); del pos[code]; entry.pop(code,None)
                # buy / rebalance to equal weight
                n=len(pending)
                if n:
                    nav_now=cash+sum(pos.get(code,0)*last.get(code,0) for code in pos)
                    per=nav_now/n
                    for code in pending:
                        px=oa[i,code]
                        if not np.isfinite(px) or px<=0: continue
                        cur=pos.get(code,0)*px
                        need=per-cur
                        if need>0:
                            budget=min(need,cash/(1+cost))
                            if budget>0:
                                pos[code]=pos.get(code,0)+budget*(1-cost)/px
                                cash-=budget
                                entry.setdefault(code,px)
                pending=None
            # mark close
            val=cash
            for code,q in pos.items():
                px=c_arr[i,code]
                if np.isfinite(px): last[code]=px
                val+=q*last.get(code,0.0)
            navs.append(val); nav_dates.append(i)
            # stops at close
            for code,q in pos.items():
                px=c_arr[i,code]
                if not np.isfinite(px): continue
                ep=entry.get(code,px)
                if px/ep-1 <= -0.09 or px/ep-1 >= 1.0:
                    pending_sell.add(code)
            # market stop
            if np.isfinite(mkt_avg[i]) and mkt_avg[i] <= -0.05:
                pending_sell=set(pos.keys())
            # weekly Tuesday signal (skip Jan/Apr)
            if wd[i]==1 and month[i] not in (1,4) and i+1<len(dates):
                n=target_n(i)
                order=pick(i,n)
                if order is not None:
                    pending={int(code):None for code in order}
        ser=pd.Series(navs,index=dates[nav_dates]).loc[start:]
        return ser.pct_change().dropna(), ser

    for start in ("2015-01-01","2020-01-01"):
        r,ser=run(0.005,start)
        ss={}
        for per,a,b in (("period",start,None),("oos","2023-07-01",None)):
            ss[per]=stats(r.loc[a:b] if b else r.loc[a:])
        print(f"start {start}: {ss['period']['ann']*100:.1f}%/{ss['period']['mdd']*100:.1f}% (Calmar {ss['period']['calmar']:.2f}) | OOS {ss['oos']['ann']*100:.1f}%/{ss['oos']['mdd']*100:.1f}%",flush=True)
        r.to_csv(ROOT/"results"/f"goal17_g9_{start[:4]}_daily.csv")
    # zero-cost check
    r,_=run(0.0,"2020-01-01"); s=stats(r); print(f"zero cost 2020+: {s['ann']*100:.1f}%/{s['mdd']*100:.1f}%",flush=True)

if __name__=="__main__":
    main()
