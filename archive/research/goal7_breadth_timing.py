#!/usr/bin/env python3
"""Goal-7: breadth / panic timing overlays on the best long-only microcap sleeve.

All overlays are long-only exposure in [0,1]; no leverage, no short.
"""
from __future__ import annotations
import sys, time
from pathlib import Path
import numpy as np, pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from research.f1_lab import Data, stats, ma_scale
from research.step1_factor_scan import build_all_factors
from research.step2_alpha_architecture import load_industry_dict, run_buffered_cohorts

FULL_START="2011-09-27"; POST_START="2015-01-01"; DESIGN_END="2023-06-30"; OOS_START="2023-07-01"

def apply_scale(r,s,cost=0.005):
    s=s.reindex(r.index).fillna(1.0).clip(0.0,1.0)
    return s*r - s.diff().abs().fillna(0.0)*cost

def main():
    t0=time.time()
    D=Data(); ind=load_industry_dict(); facs=build_all_factors(D)
    g=facs["nomax_40"].rank(axis=1,pct=True)>=0.20
    r,_=run_buffered_cohorts(D,offsets=(0,20,40),fac_df=facs["amihud_60"],gate_mask_df=g,
        n=15,k_hold=15,rebal=60,size=(0.02,0.12),cost=0.005,star_cap=5,ind_cap=None,
        ind_map=ind,st_filter=True,tradable=True,end_date=None)
    r=r.loc[FULL_START:]
    print("sleeve",stats(r.loc[POST_START:]),f"{time.time()-t0:.0f}s",flush=True)

    # breadth / panic series
    c=D.c; ret=D.ret
    ma20=c.rolling(20).mean()
    breadth=(c>ma20).sum(axis=1)/(c.notna().sum(axis=1))
    lim_dn=(ret<=-0.095).sum(axis=1)
    lim_up=(ret>=0.095).sum(axis=1)
    panic5=lim_dn.rolling(5).sum()
    idx=D.idx.reindex(r.index).ffill()
    idx_ret5=idx.pct_change(5)

    def overlay(kind, cut=0.0, **kw):
        s=pd.Series(1.0,index=r.index)
        if kind=="ma":
            s=ma_scale(r,D.idx,ma=kw.get("ma",30),cut=cut,hyst=kw.get("hyst",0.0))
        elif kind=="breadth":
            b=breadth.reindex(r.index).ffill()
            sig=(b>kw.get("bth",0.30)).shift(1)
            s=sig.map({True:1.0,False:cut}).astype(float).fillna(1.0)
        elif kind=="panic":
            p=panic5.reindex(r.index).ffill()
            bad=(p>kw.get("pth",300)).shift(1).fillna(False).astype(bool)
            s=bad.map({True:cut,False:1.0}).astype(float).fillna(1.0)
        elif kind=="ma_panic":
            s=ma_scale(r,D.idx,ma=kw.get("ma",30),cut=cut,hyst=kw.get("hyst",0.0))
            p=panic5.reindex(r.index).ffill()
            bad=(p>kw.get("pth",300)).shift(1).fillna(False).astype(bool)
            s=s.where(~bad,cut)
        elif kind=="ma_breadth":
            s=ma_scale(r,D.idx,ma=kw.get("ma",30),cut=cut,hyst=kw.get("hyst",0.0))
            b=breadth.reindex(r.index).ffill()
            bad=(b<kw.get("bth",0.25)).shift(1).fillna(False).astype(bool)
            s=s.where(~bad,cut)
        elif kind=="ma_idxret":
            s=ma_scale(r,D.idx,ma=kw.get("ma",30),cut=cut,hyst=kw.get("hyst",0.0))
            ir=idx_ret5.reindex(r.index)
            bad=(ir<kw.get("rth",-0.08)).shift(1).fillna(False).astype(bool)
            s=s.where(~bad,cut)
        return s

    rows=[]
    def add(name,s):
        x=apply_scale(r,s)
        f=stats(x); p=stats(x.loc[POST_START:]); o=stats(x.loc[OOS_START:]); de=stats(x.loc[:DESIGN_END])
        rows.append(dict(name=name,full_ann=f["ann"],full_mdd=f["mdd"],full_cal=f["calmar"],
                         post_ann=p["ann"],post_mdd=p["mdd"],post_cal=p["calmar"],
                         des_ann=de["ann"],des_mdd=de["mdd"],des_cal=de["calmar"],
                         oos_ann=o["ann"],oos_mdd=o["mdd"],oos_cal=o["calmar"]))
    add("raw",pd.Series(1.0,index=r.index))
    for cut in (0.0,0.2):
        for ma in (15,30,60):
            add(f"ma{ma}_c{int(cut*100)}",overlay("ma",cut,ma=ma))
    for cut in (0.0,0.2):
        for bth in (0.20,0.30,0.40):
            add(f"breadth{bth}_c{int(cut*100)}",overlay("breadth",cut,bth=bth))
    for pth in (100,200,300,500,800):
        for cut in (0.0,0.2):
            add(f"panic{pth}_c{int(cut*100)}",overlay("panic",cut,pth=pth))
    for pth in (200,300,500):
        for cut in (0.0,0.2):
            for ma in (30,60):
                add(f"ma{ma}_panic{pth}_c{int(cut*100)}",overlay("ma_panic",cut,ma=ma,pth=pth))
    for bth in (0.15,0.25,0.35):
        for cut in (0.0,0.2):
            for ma in (30,60):
                add(f"ma{ma}_breadth{bth}_c{int(cut*100)}",overlay("ma_breadth",cut,ma=ma,bth=bth))
    for rth in (-0.05,-0.08,-0.12):
        for cut in (0.0,0.2):
            for ma in (30,60):
                add(f"ma{ma}_idx{rth}_c{int(cut*100)}",overlay("ma_idxret",cut,ma=ma,rth=rth))
    df=pd.DataFrame(rows)
    df.to_json(ROOT/"results"/"goal7_breadth_timing.json",orient="records",indent=1)
    print("\n=== best post Calmar ===")
    print(df.sort_values("post_cal",ascending=False).head(15).to_string(index=False,float_format=lambda x:f"{x:.3f}"))
    print("\n=== best OOS ann with OOS mdd>-0.20 ===")
    h=df[df.oos_mdd>-0.20].sort_values("oos_ann",ascending=False)
    print(h.head(15).to_string(index=False,float_format=lambda x:f"{x:.3f}"))
    print("\n=== any 40/20 full or post or oos ===")
    for col in ("full","post","oos"):
        h=df[(df[col+"_ann"]>0.40)&(df[col+"_mdd"]>-0.20)]
        print(col,len(h))
    print(f"{time.time()-t0:.0f}s")

if __name__=="__main__":
    main()
