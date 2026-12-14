#!/usr/bin/env python3
"""Goal-22: why the 5 OOS strategies do not meet 40/20 robustly.

Quantitative diagnosis:
  - return/vol/Sharpe/MDD/Calmar
  - beta/alpha/R2 vs CSI1000 and equal-weight market
  - up/down capture
  - drawdown episodes
  - rolling 3-year 40/20 pass rate
  - yearly contribution
"""
from __future__ import annotations
import sys
from pathlib import Path
import numpy as np, pandas as pd

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from research.f1_lab import Data, stats

def drawdown_episodes(r, top=5):
    eq=(1+r).cumprod(); peak=eq.cummax(); dd=eq/peak-1
    eps=[]; in_dd=False; peak_date=None; trough_date=None; trough_val=0
    for t,v in dd.items():
        if v<0 and not in_dd:
            in_dd=True; peak_date=dd.loc[:t].idxmax() if False else eq.loc[:t].idxmax()
            trough_date=t; trough_val=v
        elif in_dd:
            if v<trough_val: trough_val=v; trough_date=t
            if v>=-0.001:
                eps.append((peak_date,trough_date,trough_val,eq.loc[:t].idxmax()))
                in_dd=False
    if in_dd: eps.append((peak_date,trough_date,trough_val,None))
    # dedupe, sort by depth
    eps=sorted(eps,key=lambda x:x[2])[:top]
    return eps

def main():
    d5=pd.read_csv(ROOT/"results"/"goal20_final5_daily.csv",index_col=0,parse_dates=True)
    raw=pd.read_csv(ROOT/"results"/"goal15_dual_low_daily.csv",index_col=0,parse_dates=True).iloc[:,0]
    ami=pd.read_csv(ROOT/"results"/"goal6_longonly_daily_20261211.csv",index_col=0,parse_dates=True)
    ami_col=ami.columns[1]  # F0_0212 + MA30
    ami=ami[ami_col]
    D=Data()
    mkt=D.ret.mean(axis=1)  # equal-weight all-stock
    idx=pd.read_pickle(ROOT/"data"/"index_sh000852_daily.pkl")
    idx["date"]=pd.to_datetime(idx["date"]); idx=idx.set_index("date").sort_index()["close"]
    idx=idx.reindex(mkt.index.union(idx.index)).ffill().reindex(mkt.index)
    m_idx=idx.pct_change()

    strategies={"RAW_DUAL":raw,"AMIHUD_MA30":ami}
    for c in d5.columns: strategies[c]=d5[c]
    print("=== 1. 基本指标（全样本 2015-2026）===")
    rows=[]
    for name,r in strategies.items():
        r=r.loc["2015-01-01":].dropna()
        s=stats(r)
        # regression vs 000852
        m=m_idx.reindex(r.index).fillna(0.0)
        x=pd.concat([r,m],axis=1).dropna()
        b=np.cov(x.iloc[:,0],x.iloc[:,1])[0,1]/np.var(x.iloc[:,1])
        a=x.iloc[:,0].mean()-b*x.iloc[:,1].mean()
        corr=x.iloc[:,0].corr(x.iloc[:,1]); r2=corr**2
        up=x[x.iloc[:,1]>0]; dn=x[x.iloc[:,1]<0]
        upcap=up.iloc[:,0].mean()/up.iloc[:,1].mean()
        dncap=dn.iloc[:,0].mean()/dn.iloc[:,1].mean()
        rows.append(dict(name=name,ann=s["ann"],vol=s["vol"],sharpe=s["sharpe"],mdd=s["mdd"],calmar=s["calmar"],
                         beta=b,alpha_ann=a*252,r2=r2,upcap=upcap,dncap=dncap,mdd_over_vol=abs(s["mdd"])/s["vol"]))
    df=pd.DataFrame(rows)
    print(df.to_string(index=False,float_format=lambda x:f"{x:.3f}"))

    print("\n=== 2. 最大回撤 episode（前5）===")
    for name,r in strategies.items():
        print("\n",name)
        for p,t,v,rec in drawdown_episodes(r.loc["2015-01-01":].dropna()):
            print(f"  peak {p.date()} -> trough {t.date()}  {v*100:.1f}%  recovery {rec.date() if rec is not None else '未恢复'}")

    print("\n=== 3. 年度收益 / 年内回撤 ===")
    for name,r in strategies.items():
        r=r.loc["2015-01-01":].dropna()
        y=r.groupby(r.index.year).apply(lambda x:(1+x).prod()-1)
        yd=r.groupby(r.index.year).apply(lambda x:((1+x).cumprod()/(1+x).cumprod().cummax()-1).min())
        print("\n",name)
        print(pd.DataFrame({"ret":y,"mdd":yd}).round(3).to_string())

    print("\n=== 4. 滚动 3 年窗口 40/20 通过率 ===")
    for name,r in strategies.items():
        r=r.loc["2015-01-01":].dropna()
        n=756; step=20; pass_=0; tot=0; anns=[]; mdds=[]
        for i in range(0,len(r)-n,step):
            x=r.iloc[i:i+n]; s=stats(x); tot+=1
            anns.append(s["ann"]); mdds.append(s["mdd"])
            if s["ann"]>0.40 and s["mdd"]>-0.20: pass_+=1
        print(f"{name}: {pass_}/{tot} = {pass_/max(tot,1)*100:.1f}% windows pass 40/20 | "
              f"ann p50={np.percentile(anns,50)*100:.1f}% p90={np.percentile(anns,90)*100:.1f}% | "
              f"mdd p50={np.percentile(mdds,50)*100:.1f}% p90={np.percentile(mdds,90)*100:.1f}%")

    print("\n=== 5. OOS 窗口的市场环境 ===")
    for name,r in strategies.items():
        r=r.loc["2023-07-01":].dropna(); m=m_idx.reindex(r.index).fillna(0.0)
        print(f"{name}: strat {stats(r)['ann']*100:.1f}%/{stats(r)['mdd']*100:.1f}% | "
              f"000852 {stats(m)['ann']*100:.1f}%/{stats(m)['mdd']*100:.1f}% | "
              f"equal-wt {stats(mkt.reindex(r.index).fillna(0))['ann']*100:.1f}%/{stats(mkt.reindex(r.index).fillna(0))['mdd']*100:.1f}%")

if __name__=="__main__":
    main()
