#!/usr/bin/env python3
"""Goal-8: PEAD (业绩预告) long-only portfolio with overlapping slots."""
from __future__ import annotations
import sys, glob
from pathlib import Path
import numpy as np, pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
POS = ["预增","略增","扭亏","续盈","减亏"]

def stats(r):
    r=r.dropna()
    if len(r)<2: return dict(ann=np.nan,mdd=np.nan,sharpe=np.nan,calmar=np.nan,vol=np.nan)
    eq=(1+r).cumprod(); yrs=len(r)/252.0
    ann=eq.iloc[-1]**(1/yrs)-1 if eq.iloc[-1]>0 else np.nan
    mdd=(eq/eq.cummax()-1).min(); vol=r.std()*np.sqrt(252)
    return dict(ann=float(ann),mdd=float(mdd),sharpe=float(r.mean()*252/vol) if vol>0 else np.nan,
                calmar=float(ann/abs(mdd)) if mdd<0 else np.nan,vol=float(vol))

def load_yjyg():
    files=sorted(glob.glob(str(ROOT/"data"/"_yjyg"/"yjyg_*.pkl")))
    dfs=[]
    for f in files:
        x=pd.read_pickle(f)
        if len(x):
            x["period"]=Path(f).stem.replace("yjyg_","")
            dfs.append(x)
    df=pd.concat(dfs,ignore_index=True)
    df["code"]=df["股票代码"].astype(str).str.zfill(6)
    df["date"]=pd.to_datetime(df["公告日期"],errors="coerce")
    df["mag"]=pd.to_numeric(df["业绩变动幅度"],errors="coerce")
    df["prio"]=(df["预测指标"]=="归属于上市公司股东的净利润").astype(int)
    df=df.sort_values(["code","date","prio"],ascending=[True,True,False]).drop_duplicates(["code","date"],keep="first")
    df=df.dropna(subset=["date"])
    # point-in-time: keep earliest announcement per code+period (avoid later revisions)
    df=df.sort_values(["code","period","date"]).drop_duplicates(["code","period"],keep="first")
    df["is_st"]=df["股票简称"].astype(str).str.contains("ST",case=False,na=False)
    return df

def main():
    y=load_yjyg()
    print("yjyg",len(y),y.date.min().date(),y.date.max().date())
    d=pd.read_pickle(ROOT/"data"/"pivots_2020_clean.pkl")
    o,c=d["open"],d["close"]; amt=d["amount"]; mcap=d["mktcap"]
    dates=c.index; cols={str(x):i for i,x in enumerate(c.columns)}
    oa,ca=o.to_numpy(),c.to_numpy(); amt_a=amt.to_numpy(); mcap_a=mcap.to_numpy()
    date_pos={t:i for i,t in enumerate(dates)}
    adv20=amt.rolling(20,min_periods=10).mean().to_numpy()
    seasoned=(~np.isnan(c.to_numpy()))&(~np.isnan(c.shift(250).to_numpy()))
    st=c.pct_change(fill_method=None).abs().rolling(250,min_periods=120).max().to_numpy()<=0.055

    # signals per day
    pos=y[y.typ.isin(POS)|y["预告类型"].isin(POS)].copy() if False else y[y["预告类型"].isin(POS)].copy()
    pos=pos[~pos.is_st]
    print("positive events",len(pos))
    sig={}
    for r in pos.itertuples(index=False):
        if not np.isfinite(r.mag): continue
        j=cols.get(r.code)
        if j is None: continue
        i0=date_pos.get(r.date)
        if i0 is None: continue
        sig.setdefault(i0,[]).append((j,r.mag))

    def build_sig(min_mag, max_mag, size_hi, sort):
        out={}
        for i0,lst in sig.items():
            ent=[]
            for j,mag in lst:
                if mag<min_mag or mag>max_mag: continue
                if not seasoned[i0,j] or not np.isfinite(mcap_a[i0,j]): continue
                if adv20[i0,j]<5e6 or st[i0,j]: continue
                ent.append((j,mag))
            if not ent: continue
            js=np.array([x[0] for x in ent]); mg=np.array([x[1] for x in ent])
            lo=np.nanquantile(mcap_a[i0,js],0.0); hi=np.nanquantile(mcap_a[i0,js],size_hi)
            keep=(mcap_a[i0,js]>=lo)&(mcap_a[i0,js]<=hi)
            js=js[keep]; mg=mg[keep]
            if len(js)==0: continue
            if sort=="mag": order=np.argsort(-mg)
            elif sort=="small": order=np.argsort(mcap_a[i0,js])
            else: order=np.arange(len(js))
            out[i0]=js[order]
        return out

    def run_slot(s,H,sig,max_pos,cost):
        posd={}; cash=1.0; last={}; navs=[]
        for i in range(260,len(dates)):
            if i%H==s and i>260:
                val=cash
                for code,q in posd.items():
                    px=oa[i,code]
                    if not np.isfinite(px): px=last.get(code,ca[i-1,code])
                    val+=q*px
                if posd: val*=(1-cost)
                posd={}
                if (i-1) in sig and val>0:
                    codes=sig[i-1][:max_pos]
                    if len(codes):
                        per=val*(1-cost)/len(codes)
                        for code in codes:
                            px=oa[i,code]
                            if np.isfinite(px) and px>0:
                                posd[int(code)]=per/px; last[int(code)]=px
                        cash=0.0
                    else: cash=val
                else: cash=val
            elif i==260 and (i-1) in sig:
                codes=sig[i-1][:max_pos]
                per=(1-cost)/max(len(codes),1)
                for code in codes:
                    px=oa[i,code]
                    if np.isfinite(px) and px>0: posd[int(code)]=per/px; last[int(code)]=px
                cash=0.0 if posd else 1.0
            val=cash
            for code,q in posd.items():
                px=ca[i,code]
                if np.isfinite(px): last[code]=px
                val+=q*last.get(code,0.0)
            navs.append(val)
        return pd.Series(navs,index=dates[260:])

    def run(H,sig,max_pos,cost):
        df=pd.concat({s:run_slot(s,H,sig,max_pos,cost) for s in range(H)},axis=1).dropna(how="any")
        port=df.mean(axis=1); r=port.pct_change().dropna()
        return r,port

    rows=[]
    for (min_mag,max_mag) in [(0,1e9),(50,1e9),(100,1e9),(200,1e9),(0,300)]:
        for H in (10,20,40):
            for mp in (20,40):
                sigd=build_sig(min_mag,max_mag,0.60,"mag")
                r,s=run(H,sigd,mp,0.005); stt=stats(r)
                rows.append(dict(min_mag=min_mag,max_mag=max_mag,H=H,N=mp,**stt))
                print(f"mag[{min_mag},{max_mag}] H={H:2d} N={mp:2d}: ann={stt['ann']*100:7.1f}% mdd={stt['mdd']*100:7.1f}% sh={stt['sharpe']:.2f} cal={stt['calmar']:.2f}",flush=True)
    pd.DataFrame(rows).to_json(ROOT/"results"/"goal8_pead_portfolio.json",orient="records",indent=1)

if __name__=="__main__":
    main()
