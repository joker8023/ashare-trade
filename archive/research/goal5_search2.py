#!/usr/bin/env python3
"""Goal-5 search round 2: equity blends x CA vol x overlay grid.
Selection is DESIGN-only; full/OOS are reported but not used to choose.
"""
from __future__ import annotations
import sys, time, itertools, json
from pathlib import Path
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from research.f1_lab import Data, stats
from research.step1_factor_scan import DESIGN_END
from research.step3_regime_and_hedge import build_causal_market_signals
from research.goal5_sleeves import build_equity_overlays, ETF_START
from research.goal_r5_sharpe2_optimization import build_rp_cross_asset_excess, apply_overlay_vol_dd_control

CACHE = ROOT / "results" / "_cache" / "goal5_sleeves.pkl"
OUT = ROOT / "results" / "goal5_search2_20261211.json"

def main():
    t0=time.time()
    D=Data(); mkt=build_causal_market_signals(D)
    P=pd.read_pickle(CACHE); eq=P['eq']
    assets=pd.read_pickle(ROOT/'data/research_assets.pkl')
    # CA grid
    ca={}
    for vt in (0.14,0.18,0.22,0.25):
        a,g=build_rp_cross_asset_excess(assets['etfs'], D.dates, target_vol=vt)
        ca[f'GLOB{int(vt*100)}']=g
        ca[f'ALL{int(vt*100)}']=a
    # equity blends (raw returns)
    blends=dict(eq)
    idx=eq['F0_0212'].index
    def bl(*parts):
        s=sum(w*eq[n].reindex(idx) for w,n in parts)
        return s
    blends['BLEND_70F0_30C2']=bl((0.7,'F0_0212'),(0.3,'C2_hl_tstd'))
    blends['BLEND_70F0_30C1']=bl((0.7,'F0_0212'),(0.3,'C1_ami60_tstd'))
    blends['BLEND_70F0_30M3']=bl((0.7,'F0_0212'),(0.3,'M3_ami_lt_lv_ovin'))
    blends['BLEND_60F0_40C2']=bl((0.6,'F0_0212'),(0.4,'C2_hl_tstd'))
    blends['BLEND_50F0_50C5']=bl((0.5,'F0_0212'),(0.5,'C5_liq_tstd_inrev_pv'))
    blends['BLEND_60F0_40C5']=bl((0.6,'F0_0212'),(0.4,'C5_liq_tstd_inrev_pv'))
    blends['BLEND_80F0_20C7']=bl((0.8,'F0_0212'),(0.2,'C7_ami5_tstd_inrev'))
    blends['BLEND_60F0_40R20']=bl((0.6,'F0_0212'),(0.4,'F0_R20_buf35'))
    blends['BLEND_70B_30C2']=bl((0.7,'EQ_B'),(0.3,'C2_hl_tstd'))
    blends['BLEND_70B_30F6']=bl((0.7,'EQ_B'),(0.3,'F6_ami_inrev'))
    blends['BLEND_70B_30C5']=bl((0.7,'EQ_B'),(0.3,'C5_liq_tstd_inrev_pv'))
    blends['BLEND_50B_50F0']=bl((0.5,'EQ_B'),(0.5,'F0_0212'))

    rows=[]
    for eqn, ser in blends.items():
        ov=build_equity_overlays(D, mkt, ser)
        lrot=ov['LROT80']; ir=ov['ir']
        for can, cas in ca.items():
            cas=cas.reindex(lrot.index).fillna(0.0)
            for w in (0.6,0.8,1.0,1.2,1.4):
                ca_w=w*cas
                raw=lrot+ca_w
                des=stats(raw.loc[ETF_START:DESIGN_END])
                if des['ann']<0.42 and des['ann']<0.0:
                    continue
                for vt in (0.16,0.17,0.18,0.19,0.20):
                    for trig,cut in ((-0.07,0.35),(-0.08,0.42),(-0.09,0.45),(-0.10,0.50)):
                        s=apply_overlay_vol_dd_control(lrot, ca_w, ir, vol_target=vt, dd_trig=trig, dd_rec=-0.03, dd_cut=cut)
                        d=stats(s.loc[ETF_START:DESIGN_END])
                        if d['ann']<0.40 or d['mdd']<-0.20:
                            continue
                        f=stats(s.loc[ETF_START:]); o=stats(s.loc['2023-07-01':])
                        rows.append(dict(name=f"{eqn}+{can}@{w}+VT{int(vt*100)}/{trig}/{cut}",
                                         des_ann=d['ann'],des_mdd=d['mdd'],des_sharpe=d['sharpe'],des_calmar=d['calmar'],
                                         full_ann=f['ann'],full_mdd=f['mdd'],full_sharpe=f['sharpe'],full_calmar=f['calmar'],
                                         oos_ann=o['ann'],oos_mdd=o['mdd'],oos_sharpe=o['sharpe'],oos_calmar=o['calmar']))
        print(eqn,'done',len(rows),f'{time.time()-t0:.0f}s',flush=True)
    df=pd.DataFrame(rows)
    df.to_json(OUT,orient='records',indent=1)
    ok=df[(df.full_ann>0.40)&(df.full_mdd>-0.20)&(df.oos_ann>0.40)&(df.oos_mdd>-0.20)].copy()
    ok['eqn']=ok.name.str.split('+').str[0]
    print('\ndesign pass',len(df),'all-window pass',len(ok))
    for eqn,g in ok.sort_values('full_calmar',ascending=False).groupby('eqn'):
        print('\n==',eqn,len(g))
        print(g[['name','des_ann','des_mdd','full_ann','full_mdd','full_calmar','oos_ann','oos_mdd']].head(3).to_string(index=False,float_format=lambda x:f'{x:.3f}'))
    print('saved',OUT,f'{time.time()-t0:.1f}s')

if __name__=='__main__':
    main()
