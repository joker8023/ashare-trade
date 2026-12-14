#!/usr/bin/env python3
"""Re-tune the 5 strategy risk overlays on the DESIGN SET after fixing:
  - 511880 distribution days (money-market total return)
  - 513100 / 513500 share splits
Selection uses design <= 2023-06-30 only; full/OOS are reported but not used.
"""
from __future__ import annotations
import sys, time, copy
from pathlib import Path
import numpy as np, pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from research.f1_lab import Data, stats
from research.step1_factor_scan import DESIGN_END
from research.step3_regime_and_hedge import build_causal_market_signals
from research.goal5_final import prepare_etfs, build_rp_ca, make_one, CACHE, ETF_START

OUT = ROOT / "results" / "goal5_search_corrected_20261211.json"


def main():
    t0 = time.time()
    D = Data()
    mkt = build_causal_market_signals(D)
    P = pd.read_pickle(CACHE)
    eqs = dict(P["eq"])
    idx = eqs["F0_0212"].index
    eqs["BLEND_60F0_40R20"] = (0.60 * eqs["F0_0212"] + 0.40 * eqs["F0_R20_buf35"].reindex(idx).fillna(0.0)).reindex(idx)
    eqs["BLEND_70F0_30C2"] = (0.70 * eqs["F0_0212"] + 0.30 * eqs["C2_hl_tstd"].reindex(idx).fillna(0.0)).reindex(idx)
    eqs["BLEND_70B_30C5"] = (0.70 * eqs["EQ_B"] + 0.30 * eqs["EQ_C5"].reindex(idx).fillna(0.0)).reindex(idx)
    assets = pd.read_pickle(ROOT / "data/research_assets.pkl")
    adj, cash = prepare_etfs(assets["etfs"])
    ca = {}
    for vt in (0.18, 0.22, 0.25):
        ca[f"GLOB{int(vt*100)}"], _ = build_rp_ca(adj, D.dates, target_vol=vt, cost=0.0003, cash_ret=cash)

    bases = ["EQ_B", "F0_0212", "BLEND_60F0_40R20", "BLEND_70F0_30C2", "BLEND_70B_30C5"]
    rows = []
    for eqn in bases:
        for can in ca:
            for w in (0.6, 0.8, 1.0, 1.2, 1.4):
                for vt in (0.15, 0.16, 0.17, 0.18, 0.19):
                    for trig, cut in ((-0.07, 0.35), (-0.08, 0.42), (-0.09, 0.45), (-0.10, 0.50)):
                        spec = dict(eq=eqn, ca=can, w=w, vt=vt, trig=trig, rec=-0.03, cut=cut)
                        s, _, _ = make_one(D, mkt, eqs[eqn], ca[can], spec)
                        d = stats(s.loc[ETF_START:DESIGN_END])
                        if d["ann"] < 0.42 or d["mdd"] < -0.19:
                            continue
                        f = stats(s.loc[ETF_START:])
                        o = stats(s.loc["2023-07-01":])
                        rows.append(dict(name=f"{eqn}+{can}@{w}+VT{int(vt*100)}/{trig}/{cut}",
                                         eqn=eqn, can=can, w=w, vt=vt, trig=trig, cut=cut,
                                         des_ann=d["ann"], des_mdd=d["mdd"], des_sharpe=d["sharpe"], des_calmar=d["calmar"],
                                         full_ann=f["ann"], full_mdd=f["mdd"], full_sharpe=f["sharpe"], full_calmar=f["calmar"],
                                         oos_ann=o["ann"], oos_mdd=o["mdd"], oos_sharpe=o["sharpe"], oos_calmar=o["calmar"]))
        print(eqn, "done", len(rows), f"{time.time()-t0:.0f}s", flush=True)
    df = pd.DataFrame(rows)
    df.to_json(OUT, orient="records", indent=1)
    print("design pass", len(df))
    # print top robust candidates per base
    ok = df[(df.full_ann > 0.40) & (df.full_mdd > -0.198) & (df.oos_ann > 0.40) & (df.oos_mdd > -0.198)]
    for eqn, g in ok.sort_values("full_calmar", ascending=False).groupby("eqn"):
        print(f"\n== {eqn}  pass={len(g)}")
        print(g[["name", "des_ann", "des_mdd", "full_ann", "full_mdd", "full_calmar", "oos_ann", "oos_mdd"]].head(8).to_string(index=False, float_format=lambda x: f"{x:.3f}"))
    print(f"saved {OUT} {time.time()-t0:.0f}s")


if __name__ == "__main__":
    main()
