#!/usr/bin/env python3
"""Goal-22b: deeper decomposition of why the 5 OOS strategies fail.

  - OOS sub-period returns (2023H2 / 2024 / 2025 / 2026)
  - timing exposure stats for D1
  - cost sensitivity for D3
  - simple size benchmark comparison
"""
from __future__ import annotations
import sys
from pathlib import Path
import numpy as np, pandas as pd

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from research.f1_lab import Data, stats

def main():
    d5=pd.read_csv(ROOT/"results"/"goal20_final5_daily.csv",index_col=0,parse_dates=True)
    print("=== OOS 分段收益 ===")
    for c in d5.columns:
        r=d5[c]
        parts={}
        for lab,a,b in [("2023H2","2023-07-01","2023-12-31"),("2024","2024-01-01","2024-12-31"),
                        ("2025","2025-01-01","2025-12-31"),("2026","2026-01-01",None)]:
            x=r.loc[a:b] if b else r.loc[a:]
            parts[lab]=(1+x).prod()-1
        print(c, {k:round(v*100,1) for k,v in parts.items()}, "| 2026 YTD", round(parts["2026"]*100,1))

    print("\n=== D1 择时暴露 ===")
    D=Data(); c=D.c
    ma20=c.rolling(20).mean()
    breadth=((c>ma20).sum(axis=1)/c.notna().sum(axis=1))
    r=d5["D1"]
    b=breadth.reindex(r.index).ffill()
    e=((b>0.35).astype(float)).where(b>0.35,0.2)
    e=e*np.where(np.isin(r.index.month,[1,4,12]),0.0,1.0)
    e=pd.Series(e,index=r.index).shift(1).fillna(1.0)
    for lab,a in [("full","2015-01-01"),("OOS","2023-07-01")]:
        x=r.loc[a:]; ee=e.loc[a:]
        on=x[ee>=0.9]; off=x[ee<0.9]
        print(f"{lab}: avg exposure {ee.mean():.2f} | on-days {len(on)} mean {on.mean()*100:.3f}%/d | "
              f"off-days {len(off)} mean {off.mean()*100:.3f}%/d | "
              f"sum on {on.sum()*100:.0f}% off {off.sum()*100:.0f}%")

    print("\n=== D3 成本敏感性 ===")
    # rebuild D3 base with different costs
    rc=D.p["raw_close"]; mktcap=D.mktcap; adv20=D.adv20; st=D.st
    dates=D.dates; cols=[str(x) for x in D.c.columns]
    c_arr=D.c.to_numpy(); rc_arr=rc.to_numpy(); cap_arr=mktcap.to_numpy(); adv_arr=adv20.to_numpy(); st_arr=st.to_numpy()
    oa=D.p["open"].to_numpy()
    seasoned=(~np.isnan(c_arr))&(~np.isnan(D.c.shift(250).to_numpy()))
    is_bj=np.array([str(x)[0] in "48" for x in cols])
    s=pd.Series(dates,index=dates); month_end=set(s.groupby(s.index.to_period("M")).max().tolist())
    sig_days=[i for i,t in enumerate(dates) if t in month_end and i>=300 and i+1<len(dates)]
    def base(cost):
        cash=1.0; pos={}; last={}; navs=[]; nd=[]; pending=None
        for i in range(300,len(dates)):
            if pending is not None:
                for code,q in list(pos.items()):
                    px=oa[i,code]
                    if np.isfinite(px): cash+=q*px*(1-cost); del pos[code]
                tgt=pending; nav_now=cash
                for code,wt in tgt.items():
                    px=oa[i,code]
                    if np.isfinite(px) and px>0 and wt>0:
                        budget=nav_now*wt
                        if budget>cash: budget=cash
                        pos[code]=budget*(1-cost)/px; cash-=budget
                pending=None
            val=cash
            for code,q in pos.items():
                px=c_arr[i,code]
                if np.isfinite(px): last[code]=px
                val+=q*last.get(code,0.0)
            navs.append(val); nd.append(i)
            if i in sig_days:
                valid=(seasoned[i])&(~np.isnan(c_arr[i]))&(adv_arr[i]>5e6)&(~st_arr[i])&(~is_bj)
                valid&=(cap_arr[i]>=1e9)&(cap_arr[i]<=1e10)&(rc_arr[i]>=3.0)&(rc_arr[i]<=50)&np.isfinite(cap_arr[i])
                idxs=np.where(valid)[0]
                if len(idxs)>=5:
                    rcap=pd.Series(cap_arr[i,idxs]).rank(pct=True).to_numpy()
                    rp=pd.Series(rc_arr[i,idxs]).rank(pct=True).to_numpy()
                    score=0.5*rcap+0.5*rp
                    order=idxs[np.argsort(score)][:5]
                    pending={int(code):0.2 for code in order}
        ser=pd.Series(navs,index=dates[nd]); return ser.pct_change().dropna()
    for cost in (0.0,0.002,0.005,0.01):
        r=base(cost)
        b=breadth.reindex(r.index).ffill()
        e=((b>0.30).astype(float)).where(b>0.30,0.0)
        e=e*np.where(np.isin(r.index.month,[1,4,12]),0.0,1.0)
        e=pd.Series(e,index=r.index).shift(1).fillna(1.0)
        rr=r*e - e.diff().abs().fillna(0.0)*cost
        print(f"cost {cost*100:.1f}%: full {stats(rr.loc['2015-01-01':])['ann']*100:.1f}%/{stats(rr.loc['2015-01-01':])['mdd']*100:.1f}% | "
              f"OOS {stats(rr.loc['2023-07-01':])['ann']*100:.1f}%/{stats(rr.loc['2023-07-01':])['mdd']*100:.1f}%")

if __name__=="__main__":
    main()
