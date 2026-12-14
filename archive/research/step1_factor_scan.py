#!/usr/bin/env python3
"""
Step 1: Orthogonal Alpha Factor Landscape Scan (Strict Design Set Only)
=======================================================================
Dataset: data/pivots_2020_clean.pkl (Tushare daily + EM dynamic shares)
Design Set: 2011-09-27 ~ 2023-06-30 (OOS >= 2023-07-01 is NOT touched here!)

Evaluates:
  1) Cross-sectional Rank IC / ICIR at 5d, 20d, 60d forward horizons
     within Microcap (0.02~0.15), Small-Mid (0.15~0.50), and Broad (0.02~1.00) pools.
  2) Realistic portfolio backtest on Design Set (T+1, tradable, ST filter,
     3 staggered cohorts, cost=0.5% one-way) for both Raw Return and Excess Alpha vs 000852.
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from research.f1_lab import Data, run_cohorts_realistic, stats, slice_stats

COMMON_START = "2011-09-27"
DESIGN_END = "2023-06-30"


def cs_rank(df: pd.DataFrame) -> pd.DataFrame:
    return df.rank(axis=1, pct=True)


def build_all_factors(D: Data) -> dict[str, pd.DataFrame]:
    p = D.p
    o, h, l, c, v, amt, mcap = (
        p["open"], p["high"], p["low"], p["close"], p["volume"], p["amount"], p["mktcap"]
    )
    ret = D.ret
    prev_c = c.shift(1)
    amt_pos = amt.replace(0, np.nan)
    turn = (amt / mcap.replace(0, np.nan)).clip(0, 1.0)
    log_amt_diff = np.log(amt_pos).diff()

    ret_ov = (o / prev_c - 1.0).clip(-0.22, 0.22)
    ret_in = (c / o - 1.0).clip(-0.22, 0.22)
    amp = ((h - l) / prev_c.replace(0, np.nan)).clip(0, 0.40)
    hl_rng = ((h - l) / l.replace(0, np.nan)).clip(0, 0.40)
    hl_span = (h - l).replace(0, np.nan)
    clv = ((c - l) - (h - c)) / hl_span
    upper_sh = ((h - np.maximum(o, c)) / prev_c.replace(0, np.nan)).clip(0, 0.40)
    lower_sh = ((np.minimum(o, c) - l) / prev_c.replace(0, np.nan)).clip(0, 0.40)

    # Market equal-weight return for idio vol (strictly causal row mean)
    mkt_ret = ret.mean(axis=1)
    cov60 = ret.rolling(60, min_periods=30).cov(mkt_ret)
    var60 = mkt_ret.rolling(60, min_periods=30).var().replace(0, np.nan)
    resid = ret.sub(cov60.div(var60, axis=0).mul(mkt_ret, axis=0), axis=0)

    amt_rel20 = (amt_pos / amt_pos.rolling(20, min_periods=10).mean()).clip(0, 10.0)
    ami_daily = ret.abs() / (amt_pos / 1e8)

    facs = {
        # 1. Liquidity / Size
        "amihud_60": D.fac,
        "amihud_20": ami_daily.rolling(20, min_periods=10).mean(),
        "amihud_5": ami_daily.rolling(5, min_periods=3).mean(),
        "amihud_std20": -ami_daily.rolling(20, min_periods=10).std(),
        "kyle_lambda_20": (ret.abs() / np.sqrt(amt_pos / 1e8)).rolling(20, min_periods=10).mean(),
        "illiq_hl_20": (hl_rng / (amt_pos / 1e8)).rolling(20, min_periods=10).mean(),
        "turn_20": -turn.rolling(20, min_periods=10).mean(),
        "abn_turn_5_60": -(turn.rolling(5, min_periods=3).mean() / turn.rolling(60, min_periods=20).mean().replace(0, np.nan)),
        "turn_std_20": -turn.rolling(20, min_periods=10).std(),
        "amt_level_20": -amt_pos.rolling(20, min_periods=10).mean(),
        "size": -mcap,

        # 2. Intraday / Overnight / Microstructure
        "ov_in_diff_20": (ret_ov - ret_in).rolling(20, min_periods=10).mean(),
        "intraday_rev_20": -ret_in.rolling(20, min_periods=10).mean(),
        "intraday_rev_5": -ret_in.rolling(5, min_periods=3).mean(),
        "overnight_20": ret_ov.rolling(20, min_periods=10).mean(),
        "clv_rev_20": -clv.rolling(20, min_periods=10).mean(),
        "upper_shadow_20": -upper_sh.rolling(20, min_periods=10).mean(),
        "lower_shadow_20": lower_sh.rolling(20, min_periods=10).mean(),
        "vol_w_rev_20": -(ret * amt_rel20).rolling(20, min_periods=10).mean(),
        "in_vol_w_rev_20": -(ret_in * amt_rel20).rolling(20, min_periods=10).mean(),

        # 3. Price-Volume / Reversal / Momentum
        "pv_corr_20": -ret.rolling(20, min_periods=12).corr(log_amt_diff),
        "pv_corr_60": -ret.rolling(60, min_periods=30).corr(log_amt_diff),
        "trend_er_20": (c - c.shift(20)) / c.diff().abs().rolling(20, min_periods=10).sum().replace(0, np.nan),
        "mom_120_20": c.shift(20) / c.shift(120) - 1.0,
        "mom_60": c / c.shift(60) - 1.0,
        "rev_20": -(c / c.shift(20) - 1.0),
        "rev_5": -(c / c.shift(5) - 1.0),
        "lag_rev_5_25": -(c.shift(5) / c.shift(25) - 1.0),
        "high52_dist": -(c / c.rolling(250, min_periods=120).max() - 1.0),
        "bias_20": -(c / c.rolling(20, min_periods=10).mean() - 1.0),

        # 4. Volatility / Tail / Lottery
        "lowvol_20": -ret.rolling(20, min_periods=10).std(),
        "downvol_20": -ret.clip(upper=0.0).rolling(20, min_periods=10).std(),
        "idio_vol_60": -resid.rolling(60, min_periods=30).std(),
        "nomax_20": -ret.rolling(20, min_periods=10).max(),
        "nomax_40": -ret.rolling(40, min_periods=20).max(),
        "lowamp_20": -amp.rolling(20, min_periods=10).mean(),
        "skew_20": -ret.rolling(20, min_periods=12).skew(),
        "kurt_20": -ret.rolling(20, min_periods=12).kurt(),
    }
    return facs


def _fast_spearman_rows(x_df: pd.DataFrame, y_df: pd.DataFrame) -> pd.Series:
    """Vectorized row-wise Spearman rank correlation across aligned DataFrames."""
    mask = x_df.notna() & y_df.notna()
    cnt = mask.sum(axis=1)
    xr = x_df.where(mask).rank(axis=1)
    yr = y_df.where(mask).rank(axis=1)
    xm = xr.sub(xr.mean(axis=1), axis=0)
    ym = yr.sub(yr.mean(axis=1), axis=0)
    denom = np.sqrt((xm * xm).sum(axis=1) * (ym * ym).sum(axis=1))
    corr = (xm * ym).sum(axis=1) / denom.replace(0, np.nan)
    return corr.where(cnt >= 30)


def compute_ic_table(D: Data, facs: dict[str, pd.DataFrame], size_band=(0.02, 0.15), label="micro"):
    dates = D.dates
    # Design set indices: 2011-09-27 ~ 2023-06-30, sampled every 5 trading days
    mask_d = (dates >= pd.Timestamp(COMMON_START)) & (dates <= pd.Timestamp(DESIGN_END))
    idxs = np.where(mask_d)[0][::5]
    sample_dates = dates[idxs]

    # Forward returns (t+1 to t+1+H)
    fwd = {}
    for h in (5, 20, 60):
        fwd[h] = (D.c.shift(-(h + 1)) / D.c.shift(-1) - 1.0).loc[sample_dates]

    # Base eligibility mask on sample dates
    base_ok = (
        D.seasoned.loc[sample_dates]
        & (D.adv20.loc[sample_dates] > 5e6)
        & D.c.loc[sample_dates].notna()
        & (~D.st.loc[sample_dates]).fillna(False)
    )
    cp = D.mktcap.loc[sample_dates]
    lo = cp.quantile(size_band[0], axis=1)
    hi = cp.quantile(size_band[1], axis=1)
    base_ok &= cp.ge(lo, axis=0) & cp.le(hi, axis=0)

    rows = []
    for fname, fdf in facs.items():
        f_sub = fdf.loc[sample_dates].where(base_ok)
        res = {"factor": fname, "pool": label}
        for h in (5, 20, 60):
            max_sig_dt = pd.Timestamp(DESIGN_END) - pd.Timedelta(days=int(h * 1.6))
            valid_dts = sample_dates[sample_dates <= max_sig_dt]
            y = fwd[h].loc[valid_dts].where(base_ok.loc[valid_dts])
            x = f_sub.loc[valid_dts]
            ic = _fast_spearman_rows(x, y).dropna()
            if len(ic) > 10:
                res[f"ic_{h}d"] = float(ic.mean())
                res[f"icir_{h}d"] = float(ic.mean() / ic.std()) if ic.std() > 0 else 0.0
                res[f"pos_{h}d"] = float((ic > 0).mean())
            else:
                res[f"ic_{h}d"] = np.nan
                res[f"icir_{h}d"] = np.nan
                res[f"pos_{h}d"] = np.nan
        rows.append(res)
    return pd.DataFrame(rows)


def run_design_backtests(D: Data, facs: dict[str, pd.DataFrame], selected_names: list[str]):
    """Run realistic 3-cohort backtest strictly on Design Set for selected factors."""
    idx_ret = D.idx_ret
    orig_fac = D.fac
    rows = []
    series_map = {}

    # Test at R=20 (offsets 0,7,14) and R=60 (offsets 0,20,40), size (0.02, 0.15)
    configs = []
    for fname in selected_names:
        configs.append((fname, 60, (0, 20, 40), (0.02, 0.15)))
        configs.append((fname, 20, (0, 7, 14), (0.02, 0.15)))

    try:
        for fname, rebal, offs, sz in configs:
            D.fac = facs[fname]
            r, trn, _ = run_cohorts_realistic(
                D, offsets=offs, n=15, rebal=rebal, size=sz, cost=0.005,
                star_cap=5, st_filter=True, tradable=True,
            )
            r = r[(r.index >= pd.Timestamp(COMMON_START)) & (r.index <= pd.Timestamp(DESIGN_END))]
            if len(r) < 252:
                continue
            ir = idx_ret.reindex(r.index).fillna(0.0)
            # Pure excess alpha (100% stock - 100% 000852, before basis, to measure pure alpha quality)
            ex = r - ir
            st_raw = stats(r)
            st_ex = stats(ex)
            yrs = len(r) / 252.0
            turn_pa = float(trn.reindex(r.index).fillna(0.0).sum() / yrs)
            tag = f"{fname}_R{rebal}"
            series_map[tag] = {"raw": r, "ex": ex}
            rows.append({
                "tag": tag, "factor": fname, "rebal": rebal,
                "raw_ann": st_raw["ann"], "raw_mdd": st_raw["mdd"], "raw_sh": st_raw["sharpe"],
                "ex_ann": st_ex["ann"], "ex_mdd": st_ex["mdd"], "ex_sh": st_ex["sharpe"], "ex_cal": st_ex["calmar"],
                "turn_pa": turn_pa,
            })
    finally:
        D.fac = orig_fac
    return pd.DataFrame(rows), series_map


def main():
    t0 = time.time()
    D = Data()
    print(f"Loaded data in {time.time()-t0:.1f}s: {D.dates[0].date()} ~ {D.dates[-1].date()}", flush=True)

    print("Building 38 candidate factors...", flush=True)
    facs = build_all_factors(D)

    print("\n=== 1. IC Scan on Design Set (2011-09-27 ~ 2023-06-30) ===", flush=True)
    ic_micro = compute_ic_table(D, facs, size_band=(0.02, 0.15), label="micro_02_15")
    ic_mid = compute_ic_table(D, facs, size_band=(0.15, 0.50), label="smallmid_15_50")
    ic_large = compute_ic_table(D, facs, size_band=(0.50, 1.00), label="large_50_100")

    for label, df in [("MICRO (2-15%)", ic_micro), ("SMALL-MID (15-50%)", ic_mid), ("LARGE (50-100%)", ic_large)]:
        print(f"\n--- Top factors in {label} by |IC_20d| ---")
        df_s = df.assign(abs_ic=df["ic_20d"].abs()).sort_values("abs_ic", ascending=False).head(15)
        for _, r in df_s.iterrows():
            print(f"  {r['factor']:18s} | 5d: IC={r['ic_5d']:+.4f} IR={r['icir_5d']:+.2f} | "
                  f"20d: IC={r['ic_20d']:+.4f} IR={r['icir_20d']:+.2f} | "
                  f"60d: IC={r['ic_60d']:+.4f} IR={r['icir_60d']:+.2f}")

    # Select top positive-IC and negative-IC factors for microcap portfolio test (plus flipped sign if negative!)
    # Check both positive and negative IC factors in microcap
    top_pos = list(ic_micro.sort_values("icir_20d", ascending=False).head(10)["factor"])
    top_5d = list(ic_micro.sort_values("icir_5d", ascending=False).head(5)["factor"])
    top_neg = list(ic_micro.sort_values("icir_20d", ascending=True).head(4)["factor"])
    for nf in top_neg:
        facs[f"neg_{nf}"] = -facs[nf]
    sel = list(dict.fromkeys(top_pos + top_5d + [f"neg_{nf}" for nf in top_neg]))

    print(f"\n=== 2. Design Set Realistic Portfolio Backtest ({len(sel)} factors x R20/R60) ===", flush=True)
    bt_df, smap = run_design_backtests(D, facs, sel)
    bt_df = bt_df.sort_values("ex_sh", ascending=False)
    for _, r in bt_df.head(20).iterrows():
        print(f"  {r['tag']:24s} | raw={r['raw_ann']*100:5.1f}%/{r['raw_mdd']*100:6.1f}% (Sh {r['raw_sh']:.2f}) | "
              f"excess={r['ex_ann']*100:5.1f}%/{r['ex_mdd']*100:6.1f}% (Sh {r['ex_sh']:.2f}, Cal {r['ex_cal']:.2f}) | turn={r['turn_pa']:.1f}x")

    # Correlation matrix of daily excess returns among top 10 distinct factors
    top_tags = list(bt_df.drop_duplicates("factor").head(10)["tag"])
    ex_df = pd.DataFrame({t: smap[t]["ex"] for t in top_tags})
    print("\n=== 3. Design Set Excess-Alpha Daily Return Correlation (Top 10) ===")
    print(ex_df.corr().round(2).to_string())

    out = {
        "ic_micro": ic_micro.to_dict(orient="records"),
        "ic_mid": ic_mid.to_dict(orient="records"),
        "ic_large": ic_large.to_dict(orient="records"),
        "design_backtests": bt_df.to_dict(orient="records"),
    }
    Path("results/step1_factor_scan_design.json").write_text(json.dumps(out, indent=2))
    print(f"\nSaved results/step1_factor_scan_design.json ({time.time()-t0:.1f}s)")


if __name__ == "__main__":
    main()
