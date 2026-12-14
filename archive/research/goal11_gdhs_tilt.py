#!/usr/bin/env python3
"""Goal-11b: tilt the Amihud microcap sleeve toward 股东户数 concentration.

Composite score = (1-w)*rank(amihud_60) + w*rank(-shareholder_change).
Keeps the sleeve fully invested; tests whether the tilt improves Calmar.
"""
from __future__ import annotations
import sys, glob
from pathlib import Path
import numpy as np, pandas as pd

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from research.f1_lab import Data, stats, ma_scale
from research.step1_factor_scan import build_all_factors

FULL="2011-09-27"; POST="2015-01-01"; OOS="2023-07-01"

def load_gdhs_panel(dates, cols):
    files=sorted(glob.glob(str(ROOT/"data"/"_gdhs"/"gdhs_*.pkl")))
    dfs=[]
    for f in files:
        x=pd.read_pickle(f)
        if len(x)==0: continue
        x["period"]=Path(f).stem.replace("gdhs_",""); dfs.append(x)
    df=pd.concat(dfs,ignore_index=True)
    df["code"]=df["代码"].astype(str).str.zfill(6)
    df["ann"]=pd.to_datetime(df["公告日期"],errors="coerce")
    df["chg"]=pd.to_numeric(df["股东户数-增减比例"],errors="coerce")/100.0
    df=df.dropna(subset=["ann","chg"])
    df=df.sort_values(["code","period","ann"]).drop_duplicates(["code","period"],keep="first")
    df["chg"]=df["chg"].clip(-1,3)
    # keep only codes in pivots
    df=df[df.code.isin(cols)]
    p=df.pivot_table(index="ann",columns="code",values="chg",aggfunc="last")
    p=p.reindex(p.index.union(dates)).ffill().reindex(dates)
    p=p.reindex(columns=cols)
    return p

def main():
    D=Data(); facs=build_all_factors(D)
    fac=facs["amihud_60"]; gate=facs["nomax_40"].rank(axis=1,pct=True)>=0.20
    c=D.c; mktcap=D.mktcap; adv20=D.adv20; st=D.st
    dates=D.dates; cols=[str(x) for x in c.columns]
    print("loading gdhs panel...",flush=True)
    gd=load_gdhs_panel(dates,cols)
    print("panel",gd.shape,"non-null last",int(gd.iloc[-1].notna().sum()),flush=True)
    c_arr=c.to_numpy(); fac_arr=fac.to_numpy(); gate_arr=gate.to_numpy()
    st_arr=st.to_numpy(); adv_arr=adv20.to_numpy(); cap_arr=mktcap.to_numpy()
    gd_arr=gd.to_numpy()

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
                    a=fac_arr[i,idxs].copy(); ch=gd_arr[i,idxs].copy()
                    ra=pd.Series(a).rank(pct=True).to_numpy()
                    # missing chg -> neutral 0.5 (no tilt)
                    rc=pd.Series(-ch).rank(pct=True).to_numpy()
                    rc=np.where(np.isfinite(ch),rc,0.5)
                    score=(1-w)*ra+w*rc
                    order=idxs[np.argsort(-score)][:topn]
                    wt=np.ones(len(order))/len(order)
                    pending={int(code):float(x) for code,x in zip(order,wt)}
        s=pd.Series(navs,index=dates[nav_dates])
        return s.pct_change().dropna()

    rows=[]
    for w in (0.0,0.15,0.25,0.35,0.5):
        rs=[run(off,w).rename(off) for off in (0,20,40)]
        df=pd.concat(rs,axis=1).dropna(how="any"); r=df.mean(axis=1)
        sm=ma_scale(r,D.idx,ma=30,cut=0.0,hyst=0.0)
        r_t=sm*r - sm.diff().abs().fillna(0.0)*0.005
        for lab,rr in (("raw",r),("ma30",r_t)):
            ss={}
            for per,a,b in (("full",FULL,None),("post",POST,None),("oos",OOS,None)):
                ss[per]=stats(rr.loc[a:b] if b else rr.loc[a:])
            rows.append(dict(w=w,timing=lab,
                full_ann=ss["full"]["ann"],full_mdd=ss["full"]["mdd"],full_cal=ss["full"]["calmar"],
                post_ann=ss["post"]["ann"],post_mdd=ss["post"]["mdd"],post_cal=ss["post"]["calmar"],
                oos_ann=ss["oos"]["ann"],oos_mdd=ss["oos"]["mdd"]))
            print(f"w={w} {lab:4s}: post {ss['post']['ann']*100:6.1f}%/{ss['post']['mdd']*100:6.1f}% cal {ss['post']['calmar']:.2f} | full {ss['full']['ann']*100:6.1f}%/{ss['full']['mdd']*100:6.1f}% | oos {ss['oos']['ann']*100:6.1f}%/{ss['oos']['mdd']*100:6.1f}%",flush=True)
    res=pd.DataFrame(rows); res.to_json(ROOT/"results"/"goal11_gdhs_tilt.json",orient="records",indent=1)
    print("\n=== 40/20 hits ===")
    for per in ("full","post","oos"):
        h=res[(res[per+"_ann"]>0.40)&(res[per+"_mdd"]>-0.20)]
        print(per,len(h))
    print(res.sort_values("post_cal",ascending=False).head(6).to_string(index=False,float_format=lambda x:f"{x:.4f}"))

if __name__=="__main__":
    main()
