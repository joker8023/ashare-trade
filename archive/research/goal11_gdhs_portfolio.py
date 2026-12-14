#!/usr/bin/env python3
"""Goal-11: long-only 股东户数 concentration portfolio (with min_names diversification)."""
from __future__ import annotations
import sys, glob
from pathlib import Path
import numpy as np, pandas as pd

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from research.f1_lab import Data, stats, ma_scale
from research.step1_factor_scan import build_all_factors

FULL="2011-09-27"; POST="2015-01-01"; OOS="2023-07-01"

def load_gdhs():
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
    df["mv"]=pd.to_numeric(df["总市值"],errors="coerce")
    df=df.dropna(subset=["ann","chg"])
    df=df.sort_values(["code","period","ann"]).drop_duplicates(["code","period"],keep="first")
    df["chg"]=df["chg"].clip(-1,3)
    return df

def main():
    g=load_gdhs()
    D=Data(); facs=build_all_factors(D)
    fac=facs["amihud_60"]
    c=D.c; mktcap=D.mktcap; adv20=D.adv20; st=D.st
    dates=D.dates; cols={str(k):i for i,k in enumerate(c.columns)}
    oa=D.p["open"].to_numpy(); ca=D.p["close"].to_numpy()
    mcap_a=mktcap.to_numpy(); adv_a=adv20.to_numpy(); st_a=st.to_numpy()
    fac_a=fac.to_numpy(); seasoned=(~np.isnan(c.to_numpy()))&(~np.isnan(c.shift(250).to_numpy()))
    date_pos={t:i for i,t in enumerate(dates)}

    # build signals
    sig={}
    for r in g.itertuples(index=False):
        j=cols.get(r.code)
        if j is None: continue
        i0=date_pos.get(r.ann)
        if i0 is None: continue
        sig.setdefault(i0,[]).append((j,r.chg))
    print("signal days",len(sig),flush=True)

    def build(mode="chg", max_chg=-0.10, min_adv=5e6, size=(0.02,0.12), topn=20, require_n=5):
        out={}
        for i0,lst in sig.items():
            cand=[]
            for j,chg in lst:
                if chg>max_chg: continue
                if not seasoned[i0,j] or not np.isfinite(mcap_a[i0,j]): continue
                if adv_a[i0,j]<min_adv or st_a[i0,j]: continue
                cand.append((j,chg))
            if len(cand)<require_n: continue
            js=np.array([x[0] for x in cand]); cg=np.array([x[1] for x in cand])
            lo=np.nanquantile(mcap_a[i0,js],size[0]); hi=np.nanquantile(mcap_a[i0,js],size[1])
            keep=(mcap_a[i0,js]>=lo)&(mcap_a[i0,js]<=hi)&np.isfinite(fac_a[i0,js])
            js=js[keep]; cg=cg[keep]
            if len(js)<require_n: continue
            if mode=="chg":
                order=np.argsort(cg)
            elif mode=="combo":
                # rank: low chg + high amihud
                r1=pd.Series(cg).rank(pct=True).to_numpy()
                r2=pd.Series(fac_a[i0,js]).rank(pct=True).to_numpy()
                score=0.5*(1-r1)+0.5*r2
                order=np.argsort(-score)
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

    def run(H,sig,max_pos,cost=0.005):
        df=pd.concat({s:run_slot(s,H,sig,max_pos,cost) for s in range(H)},axis=1).dropna(how="any")
        port=df.mean(axis=1); r=port.pct_change().dropna()
        return r

    rows=[]
    for mode in ("chg","combo"):
      for thr in (-0.05,-0.10,-0.15):
        for H in (20,40,60):
            sg=build(mode,thr)
            r=run(H,sg,20)
            sm=ma_scale(r,D.idx,ma=30,cut=0.0,hyst=0.0)
            r_t=sm*r - sm.diff().abs().fillna(0.0)*0.005
            for lab,rr in (("raw",r),("ma30",r_t)):
                ss={}
                for per,a,b in (("full",FULL,None),("post",POST,None),("oos",OOS,None)):
                    ss[per]=stats(rr.loc[a:b] if b else rr.loc[a:])
                rows.append(dict(mode=mode,thr=thr,H=H,timing=lab,
                    full_ann=ss["full"]["ann"],full_mdd=ss["full"]["mdd"],full_cal=ss["full"]["calmar"],
                    post_ann=ss["post"]["ann"],post_mdd=ss["post"]["mdd"],post_cal=ss["post"]["calmar"],
                    oos_ann=ss["oos"]["ann"],oos_mdd=ss["oos"]["mdd"]))
                print(f"{mode} thr={thr} H={H:2d} {lab:4s}: post {ss['post']['ann']*100:6.1f}%/{ss['post']['mdd']*100:6.1f}% full {ss['full']['ann']*100:6.1f}%/{ss['full']['mdd']*100:6.1f}%",flush=True)
    res=pd.DataFrame(rows); res.to_json(ROOT/"results"/"goal11_gdhs_portfolio.json",orient="records",indent=1)
    print("\n=== 40/20 hits ===")
    for per in ("full","post","oos"):
        h=res[(res[per+"_ann"]>0.40)&(res[per+"_mdd"]>-0.20)]
        print(per,len(h))
        if len(h): print(h.to_string(index=False,float_format=lambda x:f"{x:.4f}"))
    print("\n=== best post calmar ===")
    print(res.sort_values("post_cal",ascending=False).head(10).to_string(index=False,float_format=lambda x:f"{x:.4f}"))

if __name__=="__main__":
    main()
