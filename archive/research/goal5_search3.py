#!/usr/bin/env python3
"""Goal-5 search round 3: alternative hedge instruments / risk engines."""
from __future__ import annotations
import sys, time
from pathlib import Path
import numpy as np, pandas as pd

ROOT=Path(__file__).resolve().parents[1]; sys.path.insert(0,str(ROOT))
from research.f1_lab import Data, stats, ma_scale
from research.step1_factor_scan import DESIGN_END
from research.step3_regime_and_hedge import build_causal_market_signals
from research.step4_breakthrough_search import eval_multi_index_hedge
from research.f1_v3_hedge_guard import spread_dd_gross, spread_ret_gross
from research.goal5_sleeves import ETF_START
from research.goal_r5_sharpe2_optimization import build_rp_cross_asset_excess, apply_overlay_vol_dd_control

CACHE=ROOT/'results'/'_cache'/'goal5_sleeves.pkl'

def hedge_variant(D,mkt,eq,bench_r,kind='IM',basis=0.03):
    idx=eq.index
    ir=D.idx_ret.reindex(idx).fillna(0.0)
    br=bench_r.reindex(idx).fillna(0.0) if bench_r is not None else ir
    mkt_d=mkt.reindex(idx)
    smb=mkt_d['smb_ratio']; smb_slow=(smb>smb.rolling(60).mean()).shift(1).fillna(True)
    eq_l=(1.0+mkt_d['r_large']).cumprod(); l20=(eq_l>eq_l.rolling(20).mean()).shift(1).fillna(False); l60=(eq_l>eq_l.rolling(60).mean()).shift(1).fillna(False)
    s15=ma_scale(eq,D.idx,ma=15,cut=0.0,hyst=0.020)
    sp_dd=spread_dd_gross(eq,ir,trigger=-0.08,recover=-0.03,cut=0.40)
    sp_r5=spread_ret_gross(eq,ir,win=5,trigger=-0.04,recover=0.0,cut=0.30)
    g=np.minimum(sp_dd,sp_r5)
    net=pd.Series(0.0,index=idx)
    bull=(s15>0.5)&(mkt_d['idx_gt_ma60']|smb_slow)
    net[bull]=1.0; net[(s15>0.5)&(~bull)]=0.25
    ps=np.minimum(net,g)-g
    pl=pd.Series(np.where((~smb_slow)&l20&l60,0.80,0.0),index=idx)
    if kind=='IM':
        return eval_multi_index_hedge(eq,ir,mkt_d['r_large'],g,ps,pl,stock_cost=0.008,basis_small_short=0.05,basis_large_short=0.015),g
    if kind=='IC':
        return eval_multi_index_hedge(eq,br,mkt_d['r_large'],g,ps,pl,stock_cost=0.008,basis_small_short=basis,basis_large_short=0.015),g
    if kind=='IF':
        # hedge with 000300 only: use br as small index, no large leg
        return eval_multi_index_hedge(eq,br,mkt_d['r_large'],g,ps,pd.Series(0.0,index=idx),stock_cost=0.008,basis_small_short=basis,basis_large_short=0.015),g
    if kind=='NOFUT':
        # timing-only long/short gross, no futures; cost on gross changes
        gt=s15*g
        turn=gt.diff().abs().fillna(0.0)
        return gt*eq - turn*0.008, g
    if kind=='NEUT':
        # full hedge
        return eval_multi_index_hedge(eq,br,mkt_d['r_large'],g,-g,pd.Series(0.0,index=idx),stock_cost=0.008,basis_small_short=basis,basis_large_short=0.015),g
    raise ValueError(kind)

def main():
    t0=time.time(); D=Data(); mkt=build_causal_market_signals(D)
    P=pd.read_pickle(CACHE); eqs=P['eq']; assets=pd.read_pickle(ROOT/'data/research_assets.pkl')
    ca={}
    for vt in (0.18,0.22,0.25):
        a,g=build_rp_cross_asset_excess(assets['etfs'],D.dates,target_vol=vt); ca[f'GLOB{int(vt*100)}']=g
    idx300=assets['indices']['000300'].pct_change()
    idx905=assets['indices']['000905'].pct_change()
    bases={k:eqs[k] for k in ['EQ_B','F0_0212','F0_R20_buf35','EQ_MULTI','EQ_C5','F0_0110']}
    rows=[]
    for eqn,eq in bases.items():
        for kind,bench in [('IM',None),('IC',idx905),('IF',idx300),('NOFUT',None),('NEUT',idx905)]:
            try: lrot,g=hedge_variant(D,mkt,eq,bench,kind)
            except Exception as e: print('ERR',eqn,kind,e); continue
            ir=D.idx_ret.reindex(lrot.index).fillna(0.0)
            for can,cas in ca.items():
                cas=cas.reindex(lrot.index).fillna(0.0)
                for w in (0.8,1.0,1.2,1.4):
                    cw=w*cas
                    for vt in (0.16,0.17,0.18,0.19,0.20):
                        for trig,cut in ((-0.07,0.35),(-0.09,0.45),(-0.10,0.50)):
                            s=apply_overlay_vol_dd_control(lrot,cw,ir,vol_target=vt,dd_trig=trig,dd_rec=-0.03,dd_cut=cut)
                            d=stats(s.loc[ETF_START:DESIGN_END])
                            if d['ann']<0.40 or d['mdd']<-0.20: continue
                            f=stats(s.loc[ETF_START:]); o=stats(s.loc['2023-07-01':])
                            if f['ann']>0.40 and f['mdd']>-0.20 and o['ann']>0.40 and o['mdd']>-0.20:
                                rows.append(dict(name=f"{eqn}/{kind}+{can}@{w}+VT{int(vt*100)}/{trig}",des_ann=d['ann'],des_mdd=d['mdd'],des_calmar=d['calmar'],full_ann=f['ann'],full_mdd=f['mdd'],full_calmar=f['calmar'],oos_ann=o['ann'],oos_mdd=o['mdd']))
        print(eqn,'done',len(rows),f'{time.time()-t0:.0f}s',flush=True)
    df=pd.DataFrame(rows); df.to_json(ROOT/'results'/'goal5_search3_20261211.json',orient='records',indent=1)
    print('pass',len(df))
    df['eqn']=df.name.str.split('/').str[0]; df['kind']=df.name.str.split('/').str[1].str.split('+').str[0]
    for (eqn,kind),g in df.sort_values('full_calmar',ascending=False).groupby(['eqn','kind']):
        print('\n==',eqn,kind,len(g))
        print(g[['name','des_ann','des_mdd','full_ann','full_mdd','full_calmar','oos_ann','oos_mdd']].head(2).to_string(index=False,float_format=lambda x:f'{x:.3f}'))

if __name__=='__main__': main()
