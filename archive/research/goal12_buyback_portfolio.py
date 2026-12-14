#!/usr/bin/env python3
"""Goal-12: long-only buyback (回购) portfolio, H=60, 3 cohorts, MA30."""
from __future__ import annotations
import sys
from pathlib import Path
import numpy as np, pandas as pd

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from research.f1_lab import Data, stats, ma_scale

FULL="2011-09-27"; POST="2015-01-01"; OOS="2023-07-01"

def main():
    import akshare as ak
    r=ak.stock_repurchase_em()
    r["code"]=r["股票代码"].astype(str).str.zfill(6)
    r["date"]=pd.to_datetime(r["回购起始时间"],errors="coerce")
    r["amt"]=pd.to_numeric(r["计划回购金额区间-下限"],errors="coerce")
    r["status"]=r["实施进度"].astype(str)
    r=r.dropna(subset=["date","amt"])
    r=r[(r.date>=pd.Timestamp("2015-01-01"))&(r.status.isin(["完成实施","实施中"]))&(r.amt>0)]
    r=r.sort_values(["code","date"]).drop_duplicates(["code","date"],keep="first")
    print("buyback signals",len(r),r.date.min().date(),r.date.max().date())

    D=Data(); c=D.c; mktcap=D.mktcap; adv20=D.adv20; st=D.st
    dates=D.dates; cols={str(k):i for i,k in enumerate(c.columns)}
    oa=D.p["open"].to_numpy(); ca=D.p["close"].to_numpy()
    mcap_a=mktcap.to_numpy(); adv_a=adv20.to_numpy(); st_a=st.to_numpy()
    seasoned=(~np.isnan(c.to_numpy()))&(~np.isnan(c.shift(250).to_numpy()))
    date_pos={t:i for i,t in enumerate(dates)}
    sig={}
    for x in r.itertuples(index=False):
        j=cols.get(x.code)
        if j is None: continue
        i0=date_pos.get(x.date)
        if i0 is None: continue
        sig.setdefault(i0,[]).append((j,x.amt))
    print("signal days",len(sig),flush=True)

    def build(size=(0.02,0.30),sort="amt",min_adv=5e6):
        out={}
        for i0,lst in sig.items():
            cand=[]
            for j,amt in lst:
                if not seasoned[i0,j] or not np.isfinite(mcap_a[i0,j]): continue
                if adv_a[i0,j]<min_adv or st_a[i0,j]: continue
                cand.append((j,amt))
            if len(cand)<5: continue
            js=np.array([x[0] for x in cand]); am=np.array([x[1] for x in cand])
            lo=np.nanquantile(mcap_a[i0,js],size[0]); hi=np.nanquantile(mcap_a[i0,js],size[1])
            keep=(mcap_a[i0,js]>=lo)&(mcap_a[i0,js]<=hi)
            js=js[keep]; am=am[keep]
            if len(js)<5: continue
            if sort=="amt": order=np.argsort(am)       # smaller buybacks better
            elif sort=="yield": order=np.argsort(-(am/np.maximum(mcap_a[i0,js],1)))
            else: order=np.arange(len(js))
            out[i0]=js[order]
        return out

    def run_slot(s,H,sig,max_pos,cost):
        pos={};cash=1.0;last={};navs=[]
        for i in range(300,len(dates)):
            if i%H==s and i>300:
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
            elif i==300 and (i-1) in sig:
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
        return pd.Series(navs,index=dates[300:])

    def run(H,sg,max_pos,cost=0.005):
        df=pd.concat({s:run_slot(s,H,sg,max_pos,cost) for s in range(H)},axis=1).dropna(how="any")
        port=df.mean(axis=1); return port.pct_change().dropna()

    rows=[]
    for sort in ("amt","yield"):
        for H in (20,60):
            for size in ((0.02,0.12),(0.02,0.30),(0.02,1.0)):
                sg=build(size,sort)
                r=run(H,sg,20)
                sm=ma_scale(r,D.idx,ma=30,cut=0.0,hyst=0.0)
                r_t=sm*r - sm.diff().abs().fillna(0.0)*0.005
                for lab,rr in (("raw",r),("ma30",r_t)):
                    ss={}
                    for per,a,b in (("full",FULL,None),("post",POST,None),("oos",OOS,None)):
                        ss[per]=stats(rr.loc[a:b] if b else rr.loc[a:])
                    rows.append(dict(sort=sort,H=H,size=str(size),timing=lab,
                        full_ann=ss["full"]["ann"],full_mdd=ss["full"]["mdd"],full_cal=ss["full"]["calmar"],
                        post_ann=ss["post"]["ann"],post_mdd=ss["post"]["mdd"],post_cal=ss["post"]["calmar"],
                        oos_ann=ss["oos"]["ann"],oos_mdd=ss["oos"]["mdd"]))
                    print(f"{sort} H={H} size={size} {lab:4s}: post {ss['post']['ann']*100:6.1f}%/{ss['post']['mdd']*100:6.1f}% cal {ss['post']['calmar']:.2f} | oos {ss['oos']['ann']*100:6.1f}%/{ss['oos']['mdd']*100:6.1f}%",flush=True)
    res=pd.DataFrame(rows); res.to_json(ROOT/"results"/"goal12_buyback_portfolio.json",orient="records",indent=1)
    print("\n=== 40/20 hits ===")
    for per in ("full","post","oos"):
        h=res[(res[per+"_ann"]>0.40)&(res[per+"_mdd"]>-0.20)]
        print(per,len(h))
        if len(h): print(h.to_string(index=False,float_format=lambda x:f"{x:.4f}"))
    print("\n=== best post calmar ===")
    print(res.sort_values("post_cal",ascending=False).head(8).to_string(index=False,float_format=lambda x:f"{x:.4f}"))

if __name__=="__main__":
    main()
