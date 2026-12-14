#!/usr/bin/env python3
"""Goal-9 (round 3): can an ensemble of long-only sleeves reach 40/20?

Builds 7 low-correlation sleeves, applies MA30 timing, then tests:
  - equal weight, quarterly rebalance
  - inverse-vol weight
  - portfolio-level drawdown brake
All long-only, no leverage, no short, A-share stocks only.
"""
from __future__ import annotations
import sys, time
from pathlib import Path
import numpy as np, pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from research.f1_lab import Data, stats, ma_scale
from research.step1_factor_scan import build_all_factors, cs_rank
from research.step2_alpha_architecture import load_industry_dict, run_buffered_cohorts

FULL_START="2011-09-27"; POST_START="2015-01-01"; DESIGN_END="2023-06-30"; OOS_START="2023-07-01"

def apply_scale(r,s,cost=0.005):
    s=s.reindex(r.index).fillna(1.0).clip(0.0,1.0)
    return s*r - s.diff().abs().fillna(0.0)*cost

def sub_stats(x):
    out={}
    for lab,a,b in [("full",FULL_START,None),("post",POST_START,None),("des",FULL_START,DESIGN_END),("oos",OOS_START,None)]:
        z=x.loc[a:b] if b else x.loc[a:]
        out[lab]=stats(z)
    return out

def main():
    t0=time.time()
    D=Data(); ind=load_industry_dict(); facs=build_all_factors(D)
    g=facs["nomax_40"].rank(axis=1,pct=True)>=0.20
    r_ami60=cs_rank(facs["amihud_60"]); r_ami5=cs_rank(facs["amihud_5"])
    r_hl20=cs_rank(facs["illiq_hl_20"]); r_tstd=cs_rank(facs["turn_std_20"])
    r_inrev=cs_rank(facs["in_vol_w_rev_20"]); r_pv60=cs_rank(facs["pv_corr_60"])
    c2=0.60*r_hl20+0.40*r_tstd
    c7=0.40*r_ami5+0.30*r_tstd+0.30*r_inrev
    m3=0.30*r_ami60+0.25*r_tstd+0.25*cs_rank(facs["lowvol_20"])+0.20*cs_rank(facs["ov_in_diff_20"])
    rev5=cs_rank(facs["rev_5"])

    def rb(fdf,n,kh,reb,size,icap,offs):
        r,_=run_buffered_cohorts(D,offsets=offs,fac_df=fdf,gate_mask_df=g,n=n,k_hold=kh,rebal=reb,
            size=size,cost=0.005,star_cap=5,ind_cap=icap,ind_map=ind,st_filter=True,tradable=True,end_date=None)
        return r.loc[FULL_START:]

    sleeves={
      "F0_R20": rb(facs["amihud_60"],15,35,20,(0.02,0.12),3,(0,7,14)),
      "F0_0212": rb(facs["amihud_60"],15,15,60,(0.02,0.12),None,(0,20,40)),
      "F0_0110": rb(facs["amihud_60"],15,15,60,(0.01,0.10),None,(0,20,40)),
      "C2": rb(c2,15,15,60,(0.02,0.12),3,(0,20,40)),
      "C7": rb(c7,15,15,60,(0.02,0.12),3,(0,20,40)),
      "M3": rb(m3,15,15,60,(0.02,0.12),3,(0,20,40)),
      "REV5": rb(rev5,15,15,20,(0.02,0.12),3,(0,7,14)),
    }
    print("sleeves",len(sleeves),f"{time.time()-t0:.0f}s",flush=True)
    for k,r in sleeves.items():
        s=stats(r.loc[POST_START:])
        print(f"  {k:9s} post ann={s['ann']*100:6.1f}% mdd={s['mdd']*100:6.1f}% sh={s['sharpe']:.2f}",flush=True)

    # MA30 timing on each sleeve
    timed={}
    for k,r in sleeves.items():
        s=ma_scale(r,D.idx,ma=30,cut=0.0,hyst=0.0)
        timed[k]=apply_scale(r,s)
    print("timed",f"{time.time()-t0:.0f}s",flush=True)

    # align
    df=pd.concat(timed,axis=1).dropna(how="any")
    rets=df
    # equal weight, quarterly rebalance (weights reset every 60 trading days)
    def ensemble(weights_mode="equal", rebal=60, cost=0.001, dd_brake=None):
        cols=list(rets.columns)
        w=pd.Series(1/len(cols),index=cols)
        port=[]; idxs=[]
        n=len(rets)
        for i in range(n):
            if i%rebal==0:
                # reset weights at open of day i, based on trailing vol if needed
                if weights_mode=="invvol" and i>=60:
                    vol=rets.iloc[max(0,i-60):i].std()
                    w=(1/vol)/ (1/vol).sum()
                elif weights_mode=="equal":
                    w=pd.Series(1/len(cols),index=cols)
                else:
                    w=pd.Series(1/len(cols),index=cols)
            port.append(float((rets.iloc[i]*w).sum()))
        r=pd.Series(port,index=rets.index)
        if dd_brake is not None:
            trig,cut=dd_brake
            eq=(1+r).cumprod(); peak=eq.cummax(); dd=eq/peak-1
            state=pd.Series(1.0,index=r.index); st=1.0
            for i in range(len(r)):
                if st>=1.0 and dd.iloc[i]<=trig: st=cut
                elif st<1.0 and dd.iloc[i]>=-0.04: st=1.0
                state.iloc[i]=st
            r=r*state.shift(1).fillna(1.0)
        return r

    rows=[]
    def add(name,r):
        ss=sub_stats(r)
        rows.append(dict(name=name,
            full_ann=ss["full"]["ann"],full_mdd=ss["full"]["mdd"],full_cal=ss["full"]["calmar"],
            post_ann=ss["post"]["ann"],post_mdd=ss["post"]["mdd"],post_cal=ss["post"]["calmar"],
            des_ann=ss["des"]["ann"],des_mdd=ss["des"]["mdd"],
            oos_ann=ss["oos"]["ann"],oos_mdd=ss["oos"]["mdd"],oos_cal=ss["oos"]["calmar"]))
    for mode in ("equal","invvol"):
        for rebal in (20,60,120):
            add(f"ens_{mode}_R{rebal}",ensemble(mode,rebal))
        for trig in (-0.08,-0.10,-0.12):
            add(f"ens_{mode}_DD{int(abs(trig)*100)}",ensemble(mode,60,dd_brake=(trig,0.2)))
    # single best for reference
    add("F0_0212_MA30",timed["F0_0212"])
    add("F0_R20_MA30",timed["F0_R20"])
    res=pd.DataFrame(rows)
    res.to_json(ROOT/"results"/"goal9_ensemble.json",orient="records",indent=1)
    print("\n=== ensemble results ===")
    print(res.to_string(index=False,float_format=lambda x:f"{x:.4f}"))
    print("\n=== 40/20 hits ===")
    for c in ("full","post","oos"):
        h=res[(res[c+"_ann"]>0.40)&(res[c+"_mdd"]>-0.20)]
        print(c,len(h))
    # save daily best
    best=res.sort_values("post_cal",ascending=False).iloc[0]["name"]
    print("\nbest post calmar:",best)
    # save ensemble daily for audit
    pd.DataFrame({"ens_equal":ensemble("equal",60),"ens_invvol":ensemble("invvol",60),
                  "ens_equal_dd10":ensemble("equal",60,dd_brake=(-0.10,0.2))}).to_csv(ROOT/"results"/"goal9_ensemble_daily.csv")
    print(f"{time.time()-t0:.0f}s")

if __name__=="__main__":
    main()
