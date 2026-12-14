#!/usr/bin/env python3
"""Goal-12b: tilt the Amihud microcap sleeve toward recent buybacks."""
from __future__ import annotations
import sys
from pathlib import Path
import numpy as np, pandas as pd

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from research.f1_lab import Data, stats, ma_scale
from research.step1_factor_scan import build_all_factors

FULL="2011-09-27"; POST="2015-01-01"; OOS="2023-07-01"

def main():
    import akshare as ak
    r=ak.stock_repurchase_em()
    r["code"]=r["股票代码"].astype(str).str.zfill(6)
    r["date"]=pd.to_datetime(r["回购起始时间"],errors="coerce")
    r["amt"]=pd.to_numeric(r["计划回购金额区间-下限"],errors="coerce")
    r["status"]=r["实施进度"].astype(str)
    r=r.dropna(subset=["date","amt"])
    r=r[(r.date>=pd.Timestamp("2014-09-01"))&(r.status.isin(["完成实施","实施中"]))&(r.amt>0)]
    r=r.sort_values(["code","date"]).drop_duplicates(["code","date"],keep="first")
    print("buybacks",len(r),flush=True)

    D=Data(); facs=build_all_factors(D)
    fac=facs["amihud_60"]; gate=facs["nomax_40"].rank(axis=1,pct=True)>=0.20
    c=D.c; mktcap=D.mktcap; adv20=D.adv20; st=D.st
    dates=D.dates; cols=list(c.columns); colmap={str(k):i for i,k in enumerate(cols)}
    fac_arr=fac.to_numpy(); gate_arr=gate.to_numpy(); st_arr=st.to_numpy(); adv_arr=adv20.to_numpy(); cap_arr=mktcap.to_numpy()
    c_arr=c.to_numpy(); oa=D.p["open"].to_numpy(); ca=D.p["close"].to_numpy()
    seasoned=(~np.isnan(c_arr))&(~np.isnan(c.shift(250).to_numpy()))
    date_pos={t:i for i,t in enumerate(dates)}

    ev={}
    for x in r.itertuples(index=False):
        j=colmap.get(x.code)
        if j is None: continue
        i0=date_pos.get(x.date)
        if i0 is None: continue
        ev.setdefault(j,[]).append(i0)

    for lookback in (60,120,250):
        panel=np.zeros((len(dates),len(cols)),dtype=np.float32)
        for j,idxs in ev.items():
            for i0 in idxs:
                panel[max(0,i0-lookback):i0+1,j]=1.0

        def run(offset,w,rebal=60,topn=15,cost=0.005):
            sig_days=list(range(300+offset,len(dates)-2,rebal))
            cash=1.0; shares={}; last={}; navs=[]; nav_dates=[]; pending=None
            for i in range(300+offset,len(dates)):
                if pending is not None:
                    for code,q in list(shares.items()):
                        px=c_arr[i,code]
                        if np.isfinite(px): cash+=q*px*(1-cost); del shares[code]
                    tgt=pending; nav_now=cash
                    for code,wt in tgt.items():
                        px=c_arr[i,code]
                        if np.isfinite(px) and px>0 and wt>0:
                            budget=nav_now*wt
                            if budget>cash: budget=cash
                            shares[code]=budget*(1-cost)/px; cash-=budget
                    pending=None
                val=cash
                for code,q in shares.items():
                    px=c_arr[i,code]
                    if np.isfinite(px): last[code]=px
                    val+=q*last.get(code,0.0)
                navs.append(val); nav_dates.append(i)
                if i in sig_days and i+1<len(dates):
                    valid=(~np.isnan(c_arr[i]))&(~np.isnan(fac_arr[i]))&(adv_arr[i]>5e6)&gate_arr[i]&(~st_arr[i])
                    cp=cap_arr[i]
                    if np.isfinite(cp).sum()>100:
                        lo=np.nanquantile(cp,0.02); hi=np.nanquantile(cp,0.12)
                        valid&=(cp>=lo)&(cp<=hi)
                    idxs=np.where(valid)[0]
                    if len(idxs)>=topn:
                        ra=pd.Series(fac_arr[i,idxs]).rank(pct=True).to_numpy()
                        score=ra+w*panel[i,idxs]
                        order=idxs[np.argsort(-score)][:topn]
                        wt=np.ones(len(order))/len(order)
                        pending={int(code):float(x) for code,x in zip(order,wt)}
            s=pd.Series(navs,index=dates[nav_dates])
            return s.pct_change().dropna()

        rows=[]
        for w in (0.0,0.2,0.5,1.0):
            rs=[run(off,w).rename(off) for off in (0,20,40)]
            df=pd.concat(rs,axis=1).dropna(how="any"); rr=df.mean(axis=1)
            sm=ma_scale(rr,D.idx,ma=30,cut=0.0,hyst=0.0)
            rt=sm*rr - sm.diff().abs().fillna(0.0)*0.005
            for lab,x in (("raw",rr),("ma30",rt)):
                ss={}
                for per,a,b in (("full",FULL,None),("post",POST,None),("oos",OOS,None)):
                    ss[per]=stats(x.loc[a:b] if b else x.loc[a:])
                rows.append(dict(lookback=lookback,w=w,timing=lab,
                    full_ann=ss["full"]["ann"],full_mdd=ss["full"]["mdd"],full_cal=ss["full"]["calmar"],
                    post_ann=ss["post"]["ann"],post_mdd=ss["post"]["mdd"],post_cal=ss["post"]["calmar"],
                    oos_ann=ss["oos"]["ann"],oos_mdd=ss["oos"]["mdd"]))
                print("lb=%d w=%s %s: post %.1f%%/%.1f%% cal %.2f | oos %.1f%%/%.1f%%" % (
                    lookback,w,lab,ss["post"]["ann"]*100,ss["post"]["mdd"]*100,ss["post"]["calmar"],
                    ss["oos"]["ann"]*100,ss["oos"]["mdd"]*100),flush=True)
        res=pd.DataFrame(rows); res.to_json(ROOT/"results"/("goal12_buyback_tilt_%d.json"%lookback),orient="records",indent=1)
        print("40/20 hits:", int(((res.full_ann>0.4)&(res.full_mdd>-0.2)).sum()),
              int(((res.post_ann>0.4)&(res.post_mdd>-0.2)).sum()),
              int(((res.oos_ann>0.4)&(res.oos_mdd>-0.2)).sum()),flush=True)

if __name__=="__main__":
    main()
