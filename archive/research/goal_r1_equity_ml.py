#!/usr/bin/env python3
"""
Goal Round 1: Microcap Size Bands + Mid/Large vs IC/IF + Walk-Forward XGBoost
===============================================================================
Strictly evaluates on Design Set (<= 2023-06-30) first!
NO OOS data (>= 2023-07-01) is inspected in this script.
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.linear_model import Ridge
import xgboost as xgb

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from research.f1_lab import Data, ma_scale, stats, slice_stats
from research.step1_factor_scan import build_all_factors, cs_rank, COMMON_START, DESIGN_END
from research.step2_alpha_architecture import load_industry_dict, run_buffered_cohorts
from research.f1_v3_hedge_guard import eval_hedge_with_gross, spread_ret_gross


def run_size_band_scan(D: Data, facs: dict[str, pd.DataFrame], ind_map: dict[str, str]):
    print("=== 1. Size Band & Liquidity Floor Scan on F0_nomax (Design <= 2023-06-30) ===", flush=True)
    g_nomax = facs["nomax_40"].rank(axis=1, pct=True) >= 0.20
    r_ami60 = cs_rank(facs["amihud_60"])
    r_amt20 = cs_rank(facs["amt_level_20"])
    r_t20 = cs_rank(facs["turn_20"])
    r_size = cs_rank(facs["size"])

    f_ami_amt = 0.70 * r_ami60 + 0.30 * r_amt20
    f_ami_sz = 0.70 * r_ami60 + 0.30 * r_size

    specs = [
        ("F0_0212_adv5_N15", facs["amihud_60"], (0.02, 0.12), 5e6, 15, None),
        ("F0_0110_adv5_N15", facs["amihud_60"], (0.01, 0.10), 5e6, 15, None),
        ("F0_005_08_adv5_N15", facs["amihud_60"], (0.005, 0.08), 5e6, 15, None),
        ("F0_00_08_adv5_N15", facs["amihud_60"], (0.00, 0.08), 5e6, 15, None),
        ("F0_00_10_adv3_N15", facs["amihud_60"], (0.00, 0.10), 3e6, 15, None),
        ("F0_01_08_adv3_N10", facs["amihud_60"], (0.01, 0.08), 3e6, 10, 2),
        ("F0_02_10_adv5_N10", facs["amihud_60"], (0.02, 0.10), 5e6, 10, 2),
        ("F0_02_12_adv5_N20", facs["amihud_60"], (0.02, 0.12), 5e6, 20, None),
        ("AMI_AMT_0110_N15", f_ami_amt, (0.01, 0.10), 5e6, 15, None),
        ("AMI_SZ_0110_N15", f_ami_sz, (0.01, 0.10), 5e6, 15, None),
        ("AMI_SZ_005_08_N15", f_ami_sz, (0.005, 0.08), 5e6, 15, None),
    ]
    rows = []
    for name, fdf, sz, adv, n_stk, icap in specs:
        r, trn = run_buffered_cohorts(
            D, offsets=(0, 20, 40), fac_df=fdf, gate_mask_df=g_nomax, n=n_stk, k_hold=n_stk,
            rebal=60, size=sz, min_adv=adv, cost=0.005, star_cap=max(1, n_stk // 3),
            ind_cap=icap, ind_map=ind_map, st_filter=True, tradable=True, end_date=DESIGN_END,
        )
        r = r[(r.index >= pd.Timestamp(COMMON_START)) & (r.index <= pd.Timestamp(DESIGN_END))]
        ir = D.idx_ret.reindex(r.index).fillna(0.0)
        ex = r - ir
        s15 = ma_scale(r, D.idx, ma=15, cut=0.20, hyst=0.020)
        gs_sp5 = spread_ret_gross(r, ir, win=5, trigger=-0.05, recover=0.0, cut=0.30)
        hdg, _, _ = eval_hedge_with_gross(r, s15, gs_sp5, ir, stock_cost=0.008)
        st_r, st_ex, st_h = stats(r), stats(ex), stats(hdg)
        rows.append({"name": name, "raw_ann": st_r["ann"], "ex_ann": st_ex["ann"], "ex_mdd": st_ex["mdd"], "ex_sh": st_ex["sharpe"], "hdg_ann": st_h["ann"], "hdg_mdd": st_h["mdd"], "hdg_cal": st_h["calmar"]})
        print(f"  {name:20s} | raw={st_r['ann']*100:5.1f}% | ex={st_ex['ann']*100:5.1f}%/{st_ex['mdd']*100:5.1f}%/Sh{st_ex['sharpe']:.2f} | hdg={st_h['ann']*100:5.1f}%/{st_h['mdd']*100:5.1f}%/C{st_h['calmar']:.2f}", flush=True)
    return rows


def run_mid_large_benchmark_test(D: Data, facs: dict[str, pd.DataFrame], ind_map: dict[str, str]):
    print("\n=== 2. Mid-Cap vs 000905 (IC) & Large-Cap vs 000300 (IF) (Design <= 2023-06-30) ===", flush=True)
    idx905 = pd.read_pickle(ROOT / "results/_cache/index_000905.pkl")
    idx300 = pd.read_pickle(ROOT / "results/_cache/index_000300.pkl")
    r905 = idx905.pct_change().fillna(0.0)
    r300 = idx300.pct_change().fillna(0.0)

    g_nomax = facs["nomax_40"].rank(axis=1, pct=True) >= 0.20
    c_ml = 0.35 * cs_rank(facs["turn_std_20"]) + 0.30 * cs_rank(facs["idio_vol_60"]) + 0.20 * cs_rank(facs["pv_corr_60"]) + 0.15 * cs_rank(facs["nomax_40"])
    c_mid_ami = 0.40 * cs_rank(facs["amihud_60"]) + 0.30 * cs_rank(facs["turn_std_20"]) + 0.30 * cs_rank(facs["idio_vol_60"])

    tests = [
        ("MID_15_50_ml_R60", c_ml, (0.15, 0.50), 60, (0, 20, 40), r905, idx905, 0.03),
        ("MID_15_50_ami_R60", c_mid_ami, (0.15, 0.50), 60, (0, 20, 40), r905, idx905, 0.03),
        ("MID_15_50_ml_R20b45", c_ml, (0.15, 0.50), 20, (0, 7, 14), r905, idx905, 0.03),
        ("LARGE_50_100_ml_R60", c_ml, (0.50, 1.00), 60, (0, 20, 40), r300, idx300, 0.015),
        ("LARGE_50_100_ml_R20b45", c_ml, (0.50, 1.00), 20, (0, 7, 14), r300, idx300, 0.015),
    ]
    for name, fdf, sz, reb, offs, bench_r, bench_px, basis in tests:
        r, trn = run_buffered_cohorts(
            D, offsets=offs, fac_df=fdf, gate_mask_df=g_nomax, n=15, k_hold=15 if reb == 60 else 45,
            rebal=reb, size=sz, min_adv=1e7, cost=0.005, star_cap=5, ind_cap=3, ind_map=ind_map,
            st_filter=True, tradable=True, end_date=DESIGN_END,
        )
        r = r[(r.index >= pd.Timestamp(COMMON_START)) & (r.index <= pd.Timestamp(DESIGN_END))]
        br = bench_r.reindex(r.index).fillna(0.0)
        ex = r - br
        ex_net = ex - basis / 252.0  # 100% hedged market neutral
        s15 = ma_scale(r, bench_px, ma=15, cut=0.20, hyst=0.020)
        hdg, _, _ = eval_hedge_with_gross(r, s15, pd.Series(1.0, index=r.index), br, stock_cost=0.008, basis_ann=basis)
        print(f"  {name:24s} | raw={stats(r)['ann']*100:4.1f}%/{stats(r)['mdd']*100:5.1f}% | "
              f"ex_gross={stats(ex)['ann']*100:+5.1f}%/Sh{stats(ex)['sharpe']:+.2f} | "
              f"neut_net={stats(ex_net)['ann']*100:+5.1f}%/{stats(ex_net)['mdd']*100:5.1f}% | "
              f"hdg={stats(hdg)['ann']*100:5.1f}%/{stats(hdg)['mdd']*100:5.1f}%/C{stats(hdg)['calmar']:.2f}", flush=True)


def run_walkforward_xgb_design(D: Data, facs: dict[str, pd.DataFrame], ind_map: dict[str, str]):
    """
    Strictly causal Expanding-Window Walk-Forward XGBoost & Ridge ranker.
    First predicts starting 2016-01-04 (trained on <= 2015-12-31 with 25-day embargo),
    retrained every 120 trading days up to 2023-06-30.
    """
    print("\n=== 3. Walk-Forward Expanding-Window ML Alpha (2016-01 ~ 2023-06-30 Design) ===", flush=True)
    feat_names = [
        "amihud_60", "amihud_20", "amihud_5", "illiq_hl_20", "turn_20", "turn_std_20",
        "abn_turn_5_60", "amt_level_20", "size", "ov_in_diff_20", "in_vol_w_rev_20",
        "pv_corr_20", "pv_corr_60", "rev_5", "rev_20", "mom_60", "mom_120_20",
        "lowvol_20", "idio_vol_60", "nomax_40", "upper_shadow_20", "trend_er_20",
    ]
    # Rank-normalize features cross-sectionally every day (strictly causal)
    ranked_feats = {fn: cs_rank(facs[fn]) for fn in feat_names}
    dates = D.dates
    design_end_idx = int(dates.searchsorted(pd.Timestamp(DESIGN_END), side="right"))

    # 20-day forward return (t+1 to t+21)
    fwd20 = (D.c.shift(-21) / D.c.shift(-1) - 1.0)
    # Universe mask: seasoned, adv20 > 5M, not ST, mktcap in 0.02~0.30 (train on broad small-cap, predict on 0.02~0.15)
    liq = D.seasoned & (D.adv20 > 5e6) & D.c.notna() & (~D.st).fillna(False)
    lo_tr = D.mktcap.quantile(0.02, axis=1)
    hi_tr = D.mktcap.quantile(0.30, axis=1)
    train_mask = liq & D.mktcap.ge(lo_tr, axis=0) & D.mktcap.le(hi_tr, axis=0)

    # Sample training dates every 10 days to keep training crisp & low-autocorrelation
    start_2016 = int(dates.searchsorted(pd.Timestamp("2016-01-04")))
    retrain_anchors = list(range(start_2016, design_end_idx, 120))

    xgb_pred = pd.DataFrame(np.nan, index=dates[:design_end_idx], columns=D.c.columns, dtype=np.float32)
    ridge_pred = pd.DataFrame(np.nan, index=dates[:design_end_idx], columns=D.c.columns, dtype=np.float32)

    def gather_xy(d_indices):
        X_chunks, y_chunks = [], []
        for di in d_indices:
            dt = dates[di]
            m = train_mask.loc[dt] & fwd20.loc[dt].notna()
            cols = m[m].index
            if len(cols) < 50:
                continue
            X_d = np.column_stack([ranked_feats[fn].loc[dt, cols].to_numpy(dtype=np.float32) for fn in feat_names])
            y_d = fwd20.loc[dt, cols].rank(pct=True).to_numpy(dtype=np.float32) - 0.5
            # Impute any missing feature with 0.5 (median rank)
            X_d = np.where(np.isfinite(X_d), X_d, 0.5)
            X_chunks.append(X_d)
            y_chunks.append(y_d)
        return np.vstack(X_chunks), np.concatenate(y_chunks)

    for k, anc in enumerate(retrain_anchors):
        next_anc = retrain_anchors[k + 1] if k + 1 < len(retrain_anchors) else design_end_idx
        # Embargo 25 days before anc so target fwd20 never touches test window!
        tr_end = anc - 25
        tr_idxs = list(range(300, tr_end, 10))
        X_tr, y_tr = gather_xy(tr_idxs)

        mdl_xgb = xgb.XGBRegressor(
            n_estimators=120, max_depth=3, learning_rate=0.05,
            subsample=0.7, colsample_bytree=0.7, reg_lambda=10.0,
            random_state=42, n_jobs=4, tree_method="hist",
        )
        mdl_xgb.fit(X_tr, y_tr)

        mdl_rdg = Ridge(alpha=500.0)
        mdl_rdg.fit(X_tr, y_tr)

        # Predict daily on [anc, next_anc)
        for di in range(anc, next_anc):
            dt = dates[di]
            m = liq.loc[dt]
            cols = m[m].index
            if len(cols) == 0:
                continue
            X_te = np.column_stack([ranked_feats[fn].loc[dt, cols].to_numpy(dtype=np.float32) for fn in feat_names])
            X_te = np.where(np.isfinite(X_te), X_te, 0.5)
            xgb_pred.loc[dt, cols] = mdl_xgb.predict(X_te)
            ridge_pred.loc[dt, cols] = mdl_rdg.predict(X_te)

    # Evaluate ML predictions in 2016-01 ~ 2023-06-30 Design window vs F0_nomax baseline
    g_nomax = facs["nomax_40"].rank(axis=1, pct=True) >= 0.20
    eval_start = "2016-02-01"
    for label, fdf, reb, offs in [
        ("XGB_R20_0215", xgb_pred, 20, (0, 7, 14)),
        ("XGB_R60_0212", xgb_pred, 60, (0, 20, 40)),
        ("RIDGE_R20_0215", ridge_pred, 20, (0, 7, 14)),
        ("RIDGE_R60_0212", ridge_pred, 60, (0, 20, 40)),
        ("F0_nomax_R60_ref", facs["amihud_60"], 60, (0, 20, 40)),
    ]:
        sz = (0.02, 0.15) if "0215" in label else (0.02, 0.12)
        r, trn = run_buffered_cohorts(
            D, offsets=offs, fac_df=fdf, gate_mask_df=g_nomax, n=15, k_hold=15,
            rebal=reb, size=sz, cost=0.005, star_cap=5, ind_cap=3, ind_map=ind_map,
            st_filter=True, tradable=True, end_date=DESIGN_END,
        )
        r = r[(r.index >= pd.Timestamp(eval_start)) & (r.index <= pd.Timestamp(DESIGN_END))]
        ir = D.idx_ret.reindex(r.index).fillna(0.0)
        ex = r - ir
        s15 = ma_scale(r, D.idx, ma=15, cut=0.20, hyst=0.020)
        gs_sp5 = spread_ret_gross(r, ir, win=5, trigger=-0.05, recover=0.0, cut=0.30)
        hdg, _, _ = eval_hedge_with_gross(r, s15, gs_sp5, ir, stock_cost=0.008)
        print(f"  {label:18s} (16-23) | raw={stats(r)['ann']*100:5.1f}%/{stats(r)['mdd']*100:5.1f}% | "
              f"ex={stats(ex)['ann']*100:5.1f}%/{stats(ex)['mdd']*100:5.1f}%/Sh{stats(ex)['sharpe']:.2f} | "
              f"hdg={stats(hdg)['ann']*100:5.1f}%/{stats(hdg)['mdd']*100:5.1f}%/C{stats(hdg)['calmar']:.2f}", flush=True)


def main():
    t0 = time.time()
    D = Data()
    ind_map = load_industry_dict()
    facs = build_all_factors(D)
    run_size_band_scan(D, facs, ind_map)
    run_mid_large_benchmark_test(D, facs, ind_map)
    run_walkforward_xgb_design(D, facs, ind_map)
    print(f"\nDone in {time.time()-t0:.1f}s")


if __name__ == "__main__":
    main()
