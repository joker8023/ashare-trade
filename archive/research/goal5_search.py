#!/usr/bin/env python3
"""Goal-5 combination search: equity sleeve x hedge x cross-asset x vol/DD overlay.
Design-set selection only; full/OOS reported for transparency.
"""
from __future__ import annotations
import sys, time
from pathlib import Path
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from research.f1_lab import Data, stats, slice_stats
from research.step1_factor_scan import DESIGN_END
from research.step3_regime_and_hedge import build_causal_market_signals
from research.goal5_sleeves import build_equity_overlays, ETF_START
from research.goal_r5_sharpe2_optimization import apply_overlay_vol_dd_control

CACHE = ROOT / "results" / "_cache" / "goal5_sleeves.pkl"
OUT = ROOT / "results" / "goal5_search_20261211.json"

def pack(s, name):
    d = stats(s.loc[ETF_START:DESIGN_END])
    f = stats(s.loc[ETF_START:])
    o = stats(s.loc["2023-07-01":])
    return dict(name=name, design=d, full=f, oos=o)

def main():
    t0=time.time()
    D=Data(); mkt=build_causal_market_signals(D)
    P=pd.read_pickle(CACHE)
    eq=P['eq']; ca=P['ca']
    rows=[]
    for eqn, ser in eq.items():
        ov=build_equity_overlays(D, mkt, ser)
        eq_lrot=ov['LROT80']
        for can, cas in ca.items():
            for w in (0.6,0.8,1.0,1.2):
                raw=eq_lrot + w*cas.reindex(eq_lrot.index).fillna(0.0)
                for vt,trig,cut in ((0.18,-0.09,0.45),(0.17,-0.08,0.42),(0.20,-0.10,0.50)):
                    s=apply_overlay_vol_dd_control(eq_lrot, w*cas.reindex(eq_lrot.index).fillna(0.0),
                                                   ov['ir'], vol_target=vt, dd_trig=trig, dd_rec=-0.03, dd_cut=cut)
                    r=pack(s, f"{eqn}+{can}@{w}+VT{int(vt*100)}/{trig}")
                    rows.append(r)
    df=pd.DataFrame([{**{'name':r['name']},
                      **{f'des_{k}':v for k,v in r['design'].items()},
                      **{f'full_{k}':v for k,v in r['full'].items()},
                      **{f'oos_{k}':v for k,v in r['oos'].items()}} for r in rows])
    # design filter
    sel=df[(df['des_ann']>0.40)&(df['des_mdd']>-0.20)].sort_values('des_calmar',ascending=False)
    print(f"total {len(df)} candidates; design pass {len(sel)}")
    cols=['name','des_ann','des_mdd','des_sharpe','des_calmar','full_ann','full_mdd','full_calmar','oos_ann','oos_mdd']
    print(sel[cols].head(40).to_string(index=False, float_format=lambda x:f"{x:.3f}"))
    df.to_json(OUT, orient='records', indent=1)
    print('saved',OUT,f'{time.time()-t0:.1f}s')

if __name__=='__main__':
    main()
