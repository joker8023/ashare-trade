#!/usr/bin/env python3
"""
Goal-6: Long-only, no leverage, no shorting, A-shares only.
Find the best 5 strategies and test whether >40% ann / <20% MDD is feasible.

Constraints:
  - stock gross in [0, 1], no margin, no futures, no ETFs, no cross-asset
  - no short positions
  - cash earns 0
  - stock one-way cost 0.5%; timing cost 0.5% on |delta scale|
  - T+1, limit/suspension blocked, ST excluded

Outputs:
  results/goal6_longonly_20261211.json
  results/goal6_longonly_daily_20261211.csv
"""
from __future__ import annotations
import sys, time, json
from pathlib import Path
import numpy as np, pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from research.f1_lab import Data, ma_scale, vol_scale, dd_scale, overlay, stats, slice_stats, survivorship_stress
from research.step1_factor_scan import build_all_factors, cs_rank, COMMON_START, DESIGN_END
from research.step2_alpha_architecture import load_industry_dict, run_buffered_cohorts

FULL_START = COMMON_START          # 2011-09-27
POST_START = "2015-01-01"
OOS_START = "2023-07-01"
OUT = ROOT / "results" / "goal6_longonly_20261211.json"
OUT_CSV = ROOT / "results" / "goal6_longonly_daily_20261211.csv"


def apply_scale(r: pd.Series, s: pd.Series, cost: float = 0.005):
    s = s.reindex(r.index).fillna(1.0).clip(0.0, 1.0)
    turn = s.diff().abs().fillna(0.0)
    return s * r - turn * cost


def main():
    t0 = time.time()
    D = Data()
    ind_map = load_industry_dict()
    facs = build_all_factors(D)
    g_nomax = facs["nomax_40"].rank(axis=1, pct=True) >= 0.20

    r_ami60 = cs_rank(facs["amihud_60"])
    r_ami20 = cs_rank(facs["amihud_20"])
    r_ami5 = cs_rank(facs["amihud_5"])
    r_hl20 = cs_rank(facs["illiq_hl_20"])
    r_tstd = cs_rank(facs["turn_std_20"])
    r_inrev = cs_rank(facs["in_vol_w_rev_20"])
    r_pv60 = cs_rank(facs["pv_corr_60"])
    r_idio = cs_rank(facs["idio_vol_60"])
    c2 = 0.60 * r_hl20 + 0.40 * r_tstd
    c5 = 0.35 * r_ami60 + 0.25 * r_tstd + 0.20 * r_inrev + 0.20 * r_pv60
    c7 = 0.40 * r_ami5 + 0.30 * r_tstd + 0.30 * r_inrev
    c8 = 0.40 * r_tstd + 0.30 * r_idio + 0.30 * r_pv60
    m3 = 0.30 * r_ami60 + 0.25 * r_tstd + 0.25 * cs_rank(facs["lowvol_20"]) + 0.20 * cs_rank(facs["ov_in_diff_20"])

    def rb(fdf, n=15, kh=15, reb=60, size=(0.02, 0.12), icap=None, offs=(0, 20, 40)):
        r, _ = run_buffered_cohorts(D, offsets=offs, fac_df=fdf, gate_mask_df=g_nomax, n=n, k_hold=kh,
                                    rebal=reb, size=size, cost=0.005, star_cap=5, ind_cap=icap,
                                    ind_map=ind_map, st_filter=True, tradable=True, end_date=None)
        return r

    sleeves = {}
    sleeves["F0_0212_N15"] = rb(facs["amihud_60"], 15, 15, 60, (0.02, 0.12))
    sleeves["F0_0110_N15"] = rb(facs["amihud_60"], 15, 15, 60, (0.01, 0.10))
    sleeves["F0_0110_N8"] = rb(facs["amihud_60"], 8, 8, 60, (0.01, 0.10), 2)
    sleeves["F0_0110_N5"] = rb(facs["amihud_60"], 5, 5, 60, (0.01, 0.10), 2)
    sleeves["F0_R20_buf35"] = rb(facs["amihud_60"], 15, 35, 20, (0.02, 0.12), 3, (0, 7, 14))
    sleeves["C2_hl_tstd"] = rb(c2, 15, 15, 60, (0.02, 0.12), 3)
    sleeves["C5_liq_rev"] = rb(c5, 15, 15, 60, (0.02, 0.12), 3)
    sleeves["C7_ami5_inrev"] = rb(c7, 15, 15, 60, (0.02, 0.12), 3)
    sleeves["C8_tstd_idio_pv"] = rb(c8, 15, 15, 60, (0.02, 0.12), 3)
    sleeves["M3_liq_lowvol"] = rb(m3, 15, 15, 60, (0.02, 0.12), 3)
    sleeves["REV5"] = rb(cs_rank(facs["rev_5"]), 15, 15, 20, (0.02, 0.12), 3, (0, 7, 14))
    sleeves["REV20"] = rb(cs_rank(facs["rev_20"]), 15, 15, 20, (0.02, 0.12), 3, (0, 7, 14))
    sleeves["MOM60"] = rb(cs_rank(facs["mom_60"]), 15, 15, 60, (0.02, 0.12), 3)
    sleeves["LOWVOL"] = rb(cs_rank(facs["lowvol_20"]), 15, 15, 60, (0.02, 0.12), 3)

    # Common start
    for k in sleeves:
        sleeves[k] = sleeves[k].loc[FULL_START:]

    print("sleeves built", len(sleeves), f"{time.time()-t0:.0f}s", flush=True)

    # Overlay grid: long-only scale in [0,1]
    variants = {}
    for nm, r in sleeves.items():
        for ma in (10, 15, 20, 30, 60):
            for cut in (0.0, 0.2, 0.5):
                s = ma_scale(r, D.idx, ma=ma, cut=cut, hyst=0.0)
                variants[f"{nm}|MA{ma}_c{int(cut*100)}"] = apply_scale(r, s)
        for vt in (0.10, 0.12, 0.15, 0.18, 0.20):
            s = vol_scale(r, target=vt, window=20, floor=0.0)
            variants[f"{nm}|VT{int(vt*100)}"] = apply_scale(r, s)
        for trig, cutd in ((-0.08, 0.3), (-0.10, 0.3), (-0.10, 0.5), (-0.12, 0.5)):
            s = dd_scale(r, trigger=trig, recover=-0.04, cut=cutd)
            variants[f"{nm}|DD{int(abs(trig)*100)}_c{int(cutd*100)}"] = apply_scale(r, s)
        for ma in (15, 20, 30):
            for vt in (0.12, 0.15, 0.18):
                for trig in (-0.08, -0.10):
                    s = overlay(r, D.idx, kind=f"ma{ma}", cut=0.0, ma=ma, vol_target=vt, dd=(trig, -0.04, 0.3))
                    variants[f"{nm}|MA{ma}+VT{int(vt*100)}+DD{int(abs(trig)*100)}"] = apply_scale(r, s)

    print("variants", len(variants), f"{time.time()-t0:.0f}s", flush=True)

    rows = []
    for nm, s in variants.items():
        d = stats(s.loc[FULL_START:DESIGN_END])
        f = stats(s.loc[FULL_START:])
        p = stats(s.loc[POST_START:])
        o = stats(s.loc[OOS_START:])
        rows.append(dict(name=nm, des_ann=d["ann"], des_mdd=d["mdd"], des_sharpe=d["sharpe"], des_calmar=d["calmar"],
                         full_ann=f["ann"], full_mdd=f["mdd"], full_sharpe=f["sharpe"], full_calmar=f["calmar"],
                         post_ann=p["ann"], post_mdd=p["mdd"], post_sharpe=p["sharpe"], post_calmar=p["calmar"],
                         oos_ann=o["ann"], oos_mdd=o["mdd"], oos_sharpe=o["sharpe"], oos_calmar=o["calmar"]))
    df = pd.DataFrame(rows)
    df.to_json(OUT, orient="records", indent=1)

    # Frontier
    print("\n=== A. Does any single long-only variant hit 40/20? ===")
    hit = df[(df.full_ann > 0.40) & (df.full_mdd > -0.20) & (df.post_ann > 0.40) & (df.post_mdd > -0.20)]
    print("full+post pass:", len(hit))
    if len(hit):
        print(hit.sort_values("post_calmar", ascending=False)[["name", "full_ann", "full_mdd", "post_ann", "post_mdd", "oos_ann", "oos_mdd"]].head(20).to_string(index=False, float_format=lambda x: f"{x:.3f}"))

    print("\n=== B. Best by post-2015 Calmar ===")
    print(df.sort_values("post_calmar", ascending=False)[["name", "post_ann", "post_mdd", "post_sharpe", "post_calmar", "full_ann", "full_mdd", "oos_ann", "oos_mdd"]].head(20).to_string(index=False, float_format=lambda x: f"{x:.3f}"))

    print("\n=== C. Frontier: max post ann subject to post MDD > -20% ===")
    f20 = df[df.post_mdd > -0.20].sort_values("post_ann", ascending=False)
    print(f20[["name", "post_ann", "post_mdd", "post_sharpe", "post_calmar", "full_ann", "full_mdd", "oos_ann", "oos_mdd"]].head(15).to_string(index=False, float_format=lambda x: f"{x:.3f}"))

    print("\n=== D. Frontier: min post MDD subject to post ann > 40% ===")
    f40 = df[df.post_ann > 0.40].sort_values("post_mdd", ascending=False)
    print(f40[["name", "post_ann", "post_mdd", "post_sharpe", "post_calmar", "full_ann", "full_mdd", "oos_ann", "oos_mdd"]].head(15).to_string(index=False, float_format=lambda x: f"{x:.3f}"))

    # Save best 5 by post Calmar among "reasonable" variants (post ann > 20, post mdd > -35)
    best = df[(df.post_ann > 0.20) & (df.post_mdd > -0.35)].sort_values("post_calmar", ascending=False).head(5)
    daily = {r["name"]: variants[r["name"]] for r in best.to_dict("records")}
    pd.DataFrame(daily).to_csv(OUT_CSV)
    print("\n=== E. Best 5 (post-2015 Calmar) saved ===")
    print(best[["name", "post_ann", "post_mdd", "post_calmar", "full_ann", "full_mdd", "oos_ann", "oos_mdd"]].to_string(index=False, float_format=lambda x: f"{x:.3f}"))
    print(f"\nSaved {OUT}\nSaved {OUT_CSV}\n{time.time()-t0:.0f}s")


if __name__ == "__main__":
    main()
