#!/usr/bin/env python3
"""Goal-18: G9 small-cap strategy WITH point-in-time fundamental filter.

Adds the article's fundamental filter:
  - 归母净利润 > 0 (use 净利润 as proxy)
  - 营业总收入 > 1亿
from AKShare 业绩报表, available from announcement date.
"""
from __future__ import annotations
import sys, glob
from pathlib import Path
import numpy as np, pandas as pd

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from research.f1_lab import Data, stats

def build_fund_panel(dates, cols):
    files=sorted(glob.glob(str(ROOT/"data"/"_yjbb"/"yjbb_*.pkl")))
    dfs=[]
    for f in files:
        x=pd.read_pickle(f)
        if len(x)==0: continue
        x["period"]=Path(f).stem.replace("yjbb_",""); dfs.append(x)
    df=pd.concat(dfs,ignore_index=True)
    df["code"]=df["股票代码"].astype(str).str.zfill(6)
    df["ann"]=pd.to_datetime(df["最新公告日期"],errors="coerce")
    df["np"]=pd.to_numeric(df["净利润-净利润"],errors="coerce")
    df["rev"]=pd.to_numeric(df["营业总收入-营业总收入"],errors="coerce")
    df=df.dropna(subset=["ann","np","rev"])
    df["ok"]=((df.np>0)&(df.rev>1e8)).astype(float)
    df=df.sort_values(["code","period","ann"]).drop_duplicates(["code","period"],keep="first")
    df=df[df.code.isin(cols)]
    # earliest availability per code+ann
    p=df.pivot_table(index="ann",columns="code",values="ok",aggfunc="last")
    p=p.reindex(p.index.union(dates)).ffill().reindex(dates)
    p=p.reindex(columns=cols)
    return p

def main():
    D=Data(); c=D.c; rc=D.p["raw_close"]; mktcap=D.mktcap; adv20=D.adv20; st=D.st
    dates=D.dates; cols=[str(x) for x in c.columns]
    c_arr=c.to_numpy(); rc_arr=rc.to_numpy(); cap_arr=mktcap.to_numpy(); adv_arr=adv20.to_numpy(); st_arr=st.to_numpy()
    oa=D.p["open"].to_numpy()
    seasoned=(~np.isnan(c_arr))&(~np.isnan(c.shift(375).to_numpy()))
    is_bad_board=np.array([str(x).startswith("30") or str(x).startswith("68") for x in cols])
    idx=pd.read_pickle(ROOT/"data"/"index_sz399101_daily.pkl")
    idx["date"]=pd.to_datetime(idx["date"]); idx=idx.set_index("date").sort_index().reindex(dates).ffill()
    idx_close=idx["close"].to_numpy(); ma10=idx["close"].rolling(10).mean().to_numpy()
    mkt_avg=D.ret.mean(axis=1).to_numpy()
    wd=dates.weekday; month=dates.month
    print("building fund panel...",flush=True)
    fund=build_fund_panel(dates,cols).to_numpy()
    print("panel",fund.shape,"last ok",np.nanmean(fund[-1]==1),flush=True)

    def target_n(i):
        d=idx_close[i]-ma10[i]
        if not np.isfinite(d): return 4
        if d>=500: return 3
        if d>=200: return 3
        if d>=-200: return 4
        if d>=-500: return 5
        return 6

    def pick(i,n,use_fund=True):
        valid=(seasoned[i])&(~np.isnan(c_arr[i]))&(adv_arr[i]>5e6)&(~st_arr[i])&(~is_bad_board)
        valid&=(cap_arr[i]>=1e9)&(cap_arr[i]<=1e10)&(rc_arr[i]<=50)
        if use_fund:
            valid&=(fund[i]==1)
        idxs=np.where(valid)[0]
        if len(idxs)<n: return None
        return idxs[np.argsort(cap_arr[i,idxs])][:n]

    def run(cost=0.005, start="2020-01-01", use_fund=True):
        cash=1.0; pos={}; last={}; entry={}; navs=[]; nav_dates=[]; pending=None; pending_sell=set()
        for i in range(400,len(dates)):
            if 1<=i<len(dates) and month[i] in (1,4) and month[i-1]!=month[i]:
                pending={}; pending_sell=set(pos.keys())
            if pending_sell:
                for code in list(pending_sell):
                    if code in pos:
                        px=oa[i,code]
                        if np.isfinite(px): cash+=pos[code]*px*(1-cost); del pos[code]; entry.pop(code,None)
                pending_sell=set()
            if pending is not None:
                for code in list(pos.keys()):
                    if code not in pending:
                        px=oa[i,code]
                        if np.isfinite(px): cash+=pos[code]*px*(1-cost); del pos[code]; entry.pop(code,None)
                n=len(pending)
                if n:
                    nav_now=cash+sum(pos.get(code,0)*last.get(code,0) for code in pos)
                    per=nav_now/n
                    for code in pending:
                        px=oa[i,code]
                        if not np.isfinite(px) or px<=0: continue
                        cur=pos.get(code,0)*px; need=per-cur
                        if need>0:
                            budget=min(need,cash/(1+cost))
                            if budget>0:
                                pos[code]=pos.get(code,0)+budget*(1-cost)/px; cash-=budget
                                entry.setdefault(code,px)
                pending=None
            val=cash
            for code,q in pos.items():
                px=c_arr[i,code]
                if np.isfinite(px): last[code]=px
                val+=q*last.get(code,0.0)
            navs.append(val); nav_dates.append(i)
            for code,q in pos.items():
                px=c_arr[i,code]
                if not np.isfinite(px): continue
                ep=entry.get(code,px)
                if px/ep-1 <= -0.09 or px/ep-1 >= 1.0: pending_sell.add(code)
            if np.isfinite(mkt_avg[i]) and mkt_avg[i] <= -0.05: pending_sell=set(pos.keys())
            if wd[i]==1 and month[i] not in (1,4) and i+1<len(dates):
                n=target_n(i); order=pick(i,n,use_fund)
                if order is not None: pending={int(code):None for code in order}
        ser=pd.Series(navs,index=dates[nav_dates]).loc[start:]
        return ser.pct_change().dropna()

    rows=[]
    for use in (True,False):
      for cost in (0.005,0.003,0.002,0.0):
        r=run(cost,"2020-01-01",use)
        ss={}
        for per,a,b in (("p2020","2020-01-01",None),("oos","2023-07-01",None)):
            ss[per]=stats(r.loc[a:b] if b else r.loc[a:])
        rows.append(dict(fund=use,cost=cost,
            ann2020=ss["p2020"]["ann"],mdd2020=ss["p2020"]["mdd"],
            oos_ann=ss["oos"]["ann"],oos_mdd=ss["oos"]["mdd"]))
        print(f"fund={use} cost={cost}: 2020+ {ss['p2020']['ann']*100:6.1f}%/{ss['p2020']['mdd']*100:6.1f}% | OOS {ss['oos']['ann']*100:6.1f}%/{ss['oos']['mdd']*100:6.1f}%",flush=True)
    pd.DataFrame(rows).to_json(ROOT/"results"/"goal18_g9_fund.json",orient="records",indent=1)
    print("\n=== 40/20 hits ===")
    for c1,c2 in (("ann2020","mdd2020"),("oos_ann","oos_mdd")):
        h=pd.DataFrame(rows); h=h[(h[c1]>0.4)&(h[c2]>-0.2)]
        print(c1,len(h)); print(h.to_string(index=False) if len(h) else "")

if __name__=="__main__":
    main()
