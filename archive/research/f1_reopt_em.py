"""
Re-optimize F1 on Tushare + Eastmoney F10 Event Shares Dataset
=============================================================
Canonical dataset: data/pivots_2020_clean.pkl (Tushare daily + EM event shares)
Strict out-of-sample discipline:
  - ALL parameter screening & ranking runs ONLY on Design Set: 2011-09-27 ~ 2023-06-30.
  - Realistic constraints always ON: st_filter=True, tradable=True, independent sleeves.
  - Evaluates both Cash-0.8% (realistic microcap impact) and Hedge-5%-basis.
"""
import sys
from pathlib import Path
import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from research.f1_lab import (
    Data, run_cohorts_realistic, ma_scale, evaluate, slice_stats
)

COMMON_START = "2011-09-27"
DESIGN_END = "2023-06-30"


def eval_design(r, trn, s, D):
    r_d = r[r.index >= pd.Timestamp(COMMON_START)]
    s_d = s.reindex(r_d.index)
    trn_d = trn.reindex(r_d.index).fillna(0.0)

    _, n_c05, t_turn = evaluate(r_d, s_d, timing_cost=0.005, mode="cash")
    _, n_c08, _ = evaluate(r_d, s_d, timing_cost=0.008, mode="cash")
    _, n_hdg, _ = evaluate(r_d, s_d, timing_cost=0.0002, mode="hedge", idx_ret=D.idx_ret, basis_ann=0.05)

    bare = slice_stats(r_d, COMMON_START, DESIGN_END)
    dc05 = slice_stats(n_c05, COMMON_START, DESIGN_END)
    dc08 = slice_stats(n_c08, COMMON_START, DESIGN_END)
    dhdg = slice_stats(n_hdg, COMMON_START, DESIGN_END)
    yrs = len(r_d.loc[:DESIGN_END]) / 252.0
    return {
        "bare_ann": bare["ann"], "bare_sh": bare["sharpe"],
        "c05_ann": dc05["ann"], "c05_mdd": dc05["mdd"], "c05_sh": dc05["sharpe"], "c05_cal": dc05["calmar"],
        "c08_ann": dc08["ann"], "c08_mdd": dc08["mdd"], "c08_sh": dc08["sharpe"], "c08_cal": dc08["calmar"],
        "hdg_ann": dhdg["ann"], "hdg_mdd": dhdg["mdd"], "hdg_sh": dhdg["sharpe"], "hdg_cal": dhdg["calmar"],
        "t_turn": float(t_turn.loc[:DESIGN_END].sum() / yrs),
        "s_turn": float((trn_d * s_d).loc[:DESIGN_END].sum() / yrs),
    }


def main():
    D = Data()
    print("=== Stage 1: Size Band / Rebal / N / STAR Control (Design Set <=2023-06-30) ===", flush=True)
    candidates = [
        # Current v2 baseline
        ("3C15S_02_15_R60", dict(offsets=(0, 20, 40), n=15, rebal=60, size=(0.02, 0.15), star_cap=5, min_adv=5e6, board_norm=False)),
        ("3C15_02_15_R60", dict(offsets=(0, 20, 40), n=15, rebal=60, size=(0.02, 0.15), star_cap=None, min_adv=5e6, board_norm=False)),
        ("3C15B_02_15_R60", dict(offsets=(0, 20, 40), n=15, rebal=60, size=(0.02, 0.15), star_cap=None, min_adv=5e6, board_norm=True)),
        # Size band variations (now with accurate EM event shares)
        ("3C15S_02_10_R60", dict(offsets=(0, 20, 40), n=15, rebal=60, size=(0.02, 0.10), star_cap=5, min_adv=5e6, board_norm=False)),
        ("3C15S_02_20_R60", dict(offsets=(0, 20, 40), n=15, rebal=60, size=(0.02, 0.20), star_cap=5, min_adv=5e6, board_norm=False)),
        ("3C15S_03_20_R60", dict(offsets=(0, 20, 40), n=15, rebal=60, size=(0.03, 0.20), star_cap=5, min_adv=5e6, board_norm=False)),
        ("3C15S_05_20_R60", dict(offsets=(0, 20, 40), n=15, rebal=60, size=(0.05, 0.20), star_cap=5, min_adv=5e6, board_norm=False)),
        ("3C15S_05_25_R60", dict(offsets=(0, 20, 40), n=15, rebal=60, size=(0.05, 0.25), star_cap=5, min_adv=5e6, board_norm=False)),
        ("3C20S_02_20_R60", dict(offsets=(0, 20, 40), n=20, rebal=60, size=(0.02, 0.20), star_cap=6, min_adv=5e6, board_norm=False)),
        ("3C12S_02_15_R60", dict(offsets=(0, 20, 40), n=12, rebal=60, size=(0.02, 0.15), star_cap=4, min_adv=5e6, board_norm=False)),
        # Rebalance horizon variations
        ("3C15S_02_15_R45", dict(offsets=(0, 15, 30), n=15, rebal=45, size=(0.02, 0.15), star_cap=5, min_adv=5e6, board_norm=False)),
        ("3C15S_02_15_R75", dict(offsets=(0, 25, 50), n=15, rebal=75, size=(0.02, 0.15), star_cap=5, min_adv=5e6, board_norm=False)),
        ("3C15S_02_15_R90", dict(offsets=(0, 30, 60), n=15, rebal=90, size=(0.02, 0.15), star_cap=5, min_adv=5e6, board_norm=False)),
        # Liquidity floor
        ("3C15S_02_15_adv8m", dict(offsets=(0, 20, 40), n=15, rebal=60, size=(0.02, 0.15), star_cap=5, min_adv=8e6, board_norm=False)),
        ("3C15S_02_20_adv8m", dict(offsets=(0, 20, 40), n=15, rebal=60, size=(0.02, 0.20), star_cap=5, min_adv=8e6, board_norm=False)),
    ]

    cached = {}
    s1_rows = []
    for name, kw in candidates:
        r, trn, _ = run_cohorts_realistic(
            D, cost=0.005, st_filter=True, tradable=True, **kw
        )
        cached[name] = (r, trn)
        s = ma_scale(r, D.idx, ma=15, cut=0.2, hyst=0.020)
        m = eval_design(r, trn, s, D)
        m["name"] = name
        s1_rows.append(m)
        print(
            f"  {name:18s} bare={m['bare_ann']*100:5.1f}%(Sh {m['bare_sh']:.2f}) | "
            f"c08={m['c08_ann']*100:5.1f}%/{m['c08_mdd']*100:5.1f}%(Sh {m['c08_sh']:.2f},Cal {m['c08_cal']:.2f}) | "
            f"hdg={m['hdg_ann']*100:5.1f}%/{m['hdg_mdd']*100:5.1f}%(Sh {m['hdg_sh']:.2f}) | s_turn={m['s_turn']:.2f}",
            flush=True,
        )

    s1_df = pd.DataFrame(s1_rows).sort_values("c08_cal", ascending=False)
    s1_df.to_csv("results/f1_reopt_em_stage1.csv", index=False)

    # Pick top 4 structural candidates + baseline for Stage 2 timing sweep
    top_names = list(dict.fromkeys(["3C15S_02_15_R60"] + list(s1_df["name"].head(4))))
    print("\n=== Stage 2: Timing Sweep on Top Structural Candidates (Design Set <=2023-06-30) ===", flush=True)
    s2_rows = []
    for bname in top_names:
        r, trn = cached[bname]
        for ma in [12, 15, 20, 30]:
            for hyst in [0.010, 0.015, 0.020, 0.025, 0.030]:
                for cut in [0.15, 0.20, 0.30]:
                    s = ma_scale(r, D.idx, ma=ma, cut=cut, hyst=hyst)
                    m = eval_design(r, trn, s, D)
                    m.update(base=bname, ma=ma, hyst=hyst, cut=cut)
                    s2_rows.append(m)
    s2_df = pd.DataFrame(s2_rows)
    s2_df.to_csv("results/f1_reopt_em_stage2.csv", index=False)

    print("\nTop 10 by Design Cash-0.8% Calmar:")
    for _, x in s2_df.sort_values("c08_cal", ascending=False).head(10).iterrows():
        print(
            f"  {x['base']:18s} MA{int(x['ma']):2d} h={x['hyst']:.3f} cut={x['cut']:.2f} | "
            f"c08={x['c08_ann']*100:5.1f}%/{x['c08_mdd']*100:5.1f}%(Sh {x['c08_sh']:.2f}, Cal {x['c08_cal']:.2f}) | "
            f"c05={x['c05_ann']*100:5.1f}% | hdg={x['hdg_ann']*100:5.1f}%/{x['hdg_mdd']*100:5.1f}%(Sh {x['hdg_sh']:.2f}) | t={x['t_turn']:.1f}"
        )

    print("\nTop 10 by Design Hedge(5% basis) Calmar:")
    for _, x in s2_df.sort_values("hdg_cal", ascending=False).head(10).iterrows():
        print(
            f"  {x['base']:18s} MA{int(x['ma']):2d} h={x['hyst']:.3f} cut={x['cut']:.2f} | "
            f"hdg={x['hdg_ann']*100:5.1f}%/{x['hdg_mdd']*100:5.1f}%(Sh {x['hdg_sh']:.2f}, Cal {x['hdg_cal']:.2f}) | "
            f"c08={x['c08_ann']*100:5.1f}%/{x['c08_mdd']*100:5.1f}% | t={x['t_turn']:.1f}"
        )


if __name__ == "__main__":
    main()
