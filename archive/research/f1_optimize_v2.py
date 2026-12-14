"""
Principled F1 Optimization (Design Period: 2011-09-27 ~ 2023-06-30)
==================================================================
Fixes all audit issues in simulation:
  - st_filter=True (exclude 5%-limit / ST proxy stocks)
  - tradable=True (limit-up/suspension buy skip; limit-down/suspension delayed sell)
  - Independent 3-cohort sleeves (no daily cross-sleeve rebalancing)
  - Honest timing evaluation:
      * Cash mode at 0.5% (optimistic) and 0.8% (realistic microcap impact)
      * Index hedge mode: r - (1 - scale) * r_idx - turn*0.0002 - (1-scale)*5%/252
  - Parameter selection strictly on design set (<= 2023-06-30);
    test (2023-07~2024-12) and oos (2025-01~2026-12) checked ONLY after freezing choices.
"""
import sys
from pathlib import Path
import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from research.f1_lab import (
    Data, run_cohorts_realistic, ma_scale, evaluate, stats, slice_stats, board_of
)

DESIGN_END = "2023-06-30"
COMMON_START = "2011-09-27"


def eval_design(r, trn, s, D):
    r_d = r[r.index >= pd.Timestamp(COMMON_START)]
    s_d = s.reindex(r_d.index)
    trn_d = trn.reindex(r_d.index).fillna(0.0)

    _, n_c05, t_turn = evaluate(r_d, s_d, timing_cost=0.005, mode="cash")
    _, n_c08, _ = evaluate(r_d, s_d, timing_cost=0.008, mode="cash")
    _, n_hdg, _ = evaluate(r_d, s_d, timing_cost=0.0002, mode="hedge", idx_ret=D.idx_ret, basis_ann=0.05)

    dc05 = slice_stats(n_c05, COMMON_START, DESIGN_END)
    dc08 = slice_stats(n_c08, COMMON_START, DESIGN_END)
    dhdg = slice_stats(n_hdg, COMMON_START, DESIGN_END)
    yrs = len(r_d.loc[:DESIGN_END]) / 252.0
    t_pa = float(t_turn.loc[:DESIGN_END].sum() / yrs)
    s_pa = float((trn_d * s_d).loc[:DESIGN_END].sum() / yrs)
    return {
        "c05_ann": dc05["ann"], "c05_mdd": dc05["mdd"], "c05_sh": dc05["sharpe"], "c05_cal": dc05["calmar"],
        "c08_ann": dc08["ann"], "c08_mdd": dc08["mdd"], "c08_sh": dc08["sharpe"], "c08_cal": dc08["calmar"],
        "hdg_ann": dhdg["ann"], "hdg_mdd": dhdg["mdd"], "hdg_sh": dhdg["sharpe"], "hdg_cal": dhdg["calmar"],
        "t_turn": t_pa, "s_turn": s_pa,
    }


def main():
    D = Data()

    print("=== Stage 1: Portfolio Structure (N, min_adv, STAR control) on Design Set (<=2023-06-30) ===")
    struct_rows = []
    # Keep timing fixed at MA15 hyst=0.005 cut=0.2 during structure scan
    configs = [
        ("base_3C7_real", dict(n=7, min_adv=5e6, star_cap=None, board_norm=False)),
        ("3C7_bnorm", dict(n=7, min_adv=5e6, star_cap=None, board_norm=True)),
        ("3C7_starcap2", dict(n=7, min_adv=5e6, star_cap=2, board_norm=False)),
        ("3C12_real", dict(n=12, min_adv=5e6, star_cap=None, board_norm=False)),
        ("3C12_starcap4", dict(n=12, min_adv=5e6, star_cap=4, board_norm=False)),
        ("3C12_bnorm", dict(n=12, min_adv=5e6, star_cap=None, board_norm=True)),
        ("3C15_real", dict(n=15, min_adv=5e6, star_cap=None, board_norm=False)),
        ("3C15_starcap5", dict(n=15, min_adv=5e6, star_cap=5, board_norm=False)),
        ("3C15_bnorm", dict(n=15, min_adv=5e6, star_cap=None, board_norm=True)),
        ("3C15_adv8m", dict(n=15, min_adv=8e6, star_cap=5, board_norm=False)),
        ("3C15_adv10m", dict(n=15, min_adv=10e6, star_cap=5, board_norm=False)),
        ("3C20_adv8m", dict(n=20, min_adv=8e6, star_cap=6, board_norm=False)),
    ]
    cached_runs = {}
    for name, kw in configs:
        r, trn, dg = run_cohorts_realistic(
            D, offsets=(0, 20, 40), rebal=60, cost=0.005,
            st_filter=True, tradable=True, **kw
        )
        cached_runs[name] = (r, trn, dg)
        s = ma_scale(r, D.idx, ma=15, cut=0.2, hyst=0.005)
        m = eval_design(r, trn, s, D)
        m["name"] = name
        m["bare_ann"] = slice_stats(r, COMMON_START, DESIGN_END)["ann"]
        struct_rows.append(m)
        print(
            f"{name:16s} bare={m['bare_ann']*100:5.1f}% | "
            f"c05={m['c05_ann']*100:5.1f}%/{m['c05_mdd']*100:5.1f}%(Sh {m['c05_sh']:.2f}) | "
            f"c08={m['c08_ann']*100:5.1f}%/{m['c08_mdd']*100:5.1f}%(Sh {m['c08_sh']:.2f}) | "
            f"hdg={m['hdg_ann']*100:5.1f}%/{m['hdg_mdd']*100:5.1f}%(Sh {m['hdg_sh']:.2f})"
        )

    print("\n=== Stage 2: Timing Sweep (reducing cash-mode turnover) on 3C15_starcap5 & 3C12_starcap4 ===")
    timing_rows = []
    for base_name in ["3C7_starcap2", "3C12_starcap4", "3C15_starcap5", "3C15_adv8m"]:
        r, trn, _ = cached_runs[base_name]
        for ma in [15, 20, 30, 40]:
            for hyst in [0.005, 0.01, 0.015, 0.02]:
                for freq in [1, 5]:
                    for cut in [0.2, 0.35]:
                        s = ma_scale(r, D.idx, ma=ma, cut=cut, hyst=hyst, check_freq=freq)
                        m = eval_design(r, trn, s, D)
                        m.update(base=base_name, ma=ma, hyst=hyst, freq=freq, cut=cut)
                        timing_rows.append(m)
    tdf = pd.DataFrame(timing_rows)
    tdf.to_csv("results/f1_opt_v2_design.csv", index=False)

    print("\nTop 10 by Design Cash-0.8% Calmar (Sharpe >= 1.15):")
    top_c = tdf[tdf["c08_sh"] >= 1.15].sort_values("c08_cal", ascending=False).head(10)
    if len(top_c) == 0:
        top_c = tdf.sort_values("c08_cal", ascending=False).head(10)
    for _, x in top_c.iterrows():
        print(
            f"  {x['base']:14s} MA{int(x['ma']):2d} h={x['hyst']:.3f} f={int(x['freq'])} cut={x['cut']:.2f} | "
            f"c08={x['c08_ann']*100:5.1f}%/{x['c08_mdd']*100:5.1f}%(Sh {x['c08_sh']:.2f}, Cal {x['c08_cal']:.2f}) | "
            f"c05={x['c05_ann']*100:5.1f}% | hdg={x['hdg_ann']*100:5.1f}%/{x['hdg_mdd']*100:5.1f}% | t_turn={x['t_turn']:.1f}"
        )

    print("\nTop 10 by Design Hedge(5% basis) Calmar:")
    top_h = tdf.sort_values("hdg_cal", ascending=False).head(10)
    for _, x in top_h.iterrows():
        print(
            f"  {x['base']:14s} MA{int(x['ma']):2d} h={x['hyst']:.3f} f={int(x['freq'])} cut={x['cut']:.2f} | "
            f"hdg={x['hdg_ann']*100:5.1f}%/{x['hdg_mdd']*100:5.1f}%(Sh {x['hdg_sh']:.2f}, Cal {x['hdg_cal']:.2f}) | "
            f"c08={x['c08_ann']*100:5.1f}%/{x['c08_mdd']*100:5.1f}% | t_turn={x['t_turn']:.1f}"
        )


if __name__ == "__main__":
    main()
