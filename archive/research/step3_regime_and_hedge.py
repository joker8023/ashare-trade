#!/usr/bin/env python3
"""
Step 3: Regime Timing, Style Rotation & Dynamic Hedging (Strict Design Set Only)
================================================================================
Tests ONLY on Design Set (2011-09-27 ~ 2023-06-30):
  1. Ensemble of Step 2 top orthogonal stock sleeves:
     - F0_nomax (amihud_60 + drop top20% max40, R60)
     - C2_hl20_tstd (0.6*illiq_hl_20 + 0.4*turn_std_20 + nomax, R60, ind<=3)
     - C7_ami5_tstd_inrev (0.4*amihud_5 + 0.3*turn_std_20 + 0.3*in_vol_w_rev_20 + nomax, R60, ind<=3)
     - F0_R20_buf35 (amihud_60 + nomax, R20 buffer k_hold=35)
  2. Causal Regime Signals (all shifted t-1, zero lookahead):
     - Market trend: 000852 MA15/MA30/MA60 hysteresis
     - Style spread trend: micro_ew / large_cw (top-300 cap-weighted) MA40/MA60
     - Alpha health: alpha_eq (r_stk - idx_ret) MA/DD/rolling return
     - Breadth / panic: limit-down ratio & % stocks > MA20
     - Portfolio vol-targeting & DD brake
  3. Three Architecture Modes:
     - Track A: Pure Long-Only (stocks + cash, no futures, cost=0.5% one-way)
     - Track B: Hedged / Dynamic-Beta (long stocks <= 1.0, short 000852 futures, 0.8% stock / 0.02% fut + 5% basis)
     - Track C: Portable Alpha / Margin-scaled (1.0x~1.5x gross or long/short index style overlay)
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

from research.f1_lab import Data, ma_scale, stats, slice_stats
from research.step1_factor_scan import build_all_factors, cs_rank, COMMON_START, DESIGN_END
from research.step2_alpha_architecture import load_industry_dict, run_buffered_cohorts
from research.f1_v3_hedge_guard import eval_hedge_with_gross, spread_dd_gross, spread_ret_gross, breadth_gross


def build_causal_market_signals(D: Data) -> pd.DataFrame:
    """Construct strictly causal (t-1) market, style, and breadth signals up to full dates."""
    c, ret, mcap, adv20 = D.c, D.ret, D.mktcap, D.adv20
    # Valid liquid universe
    liq = D.seasoned & (adv20 > 5e6) & c.notna() & (~D.st).fillna(False)

    # 1. Cap-weighted Large-cap proxy (top 300 by lagged mktcap)
    w_lag = mcap.shift(1).where(liq.shift(1).fillna(False))
    rk_desc = w_lag.rank(axis=1, ascending=False)
    w_top300 = w_lag.where(rk_desc <= 300)
    r_large = (ret * w_top300).sum(axis=1) / w_top300.sum(axis=1).replace(0, np.nan)
    r_large = r_large.fillna(0.0)

    # 2. Equal-weight Microcap proxy (0.02 ~ 0.15 mktcap quantile, lagged)
    lo = w_lag.quantile(0.02, axis=1)
    hi = w_lag.quantile(0.15, axis=1)
    micro_mask = w_lag.ge(lo, axis=0) & w_lag.le(hi, axis=0)
    r_micro = ret.where(micro_mask).mean(axis=1).fillna(0.0)

    # 3. Relative style ratio: micro / large
    eq_micro = (1.0 + r_micro).cumprod()
    eq_large = (1.0 + r_large).cumprod()
    smb_ratio = eq_micro / eq_large.replace(0, np.nan)

    # 4. Breadth: % liquid stocks above MA20, and limit-down ratio
    ma20_stk = c.rolling(20, min_periods=10).mean()
    above_ma20 = ((c > ma20_stk) & liq).sum(axis=1) / liq.sum(axis=1).replace(0, np.nan)
    ld_ratio = ((ret <= -D.lim) & c.notna()).sum(axis=1) / c.notna().sum(axis=1).replace(0, np.nan)

    # 5. Index 000852 features (all shifted by 1 for t-1 decision!)
    idx = D.idx.reindex(D.dates).ffill()
    idx_r = D.idx_ret.reindex(D.dates).fillna(0.0)

    df = pd.DataFrame({
        "r_large": r_large,
        "r_micro": r_micro,
        "smb_ratio": smb_ratio,
        "smb_gt_ma20": (smb_ratio > smb_ratio.rolling(20).mean()).shift(1).fillna(True),
        "smb_gt_ma40": (smb_ratio > smb_ratio.rolling(40).mean()).shift(1).fillna(True),
        "smb_gt_ma60": (smb_ratio > smb_ratio.rolling(60).mean()).shift(1).fillna(True),
        "above_ma20": above_ma20.shift(1).fillna(0.5),
        "ld_ratio": ld_ratio.shift(1).fillna(0.0),
        "idx_gt_ma15": (idx > idx.rolling(15).mean()).shift(1).fillna(True),
        "idx_gt_ma30": (idx > idx.rolling(30).mean()).shift(1).fillna(True),
        "idx_gt_ma60": (idx > idx.rolling(60).mean()).shift(1).fillna(True),
        "idx_rv20": (idx_r.rolling(20).std() * np.sqrt(252)).shift(1).fillna(0.20),
    }, index=D.dates)
    return df


def eval_cash_with_scale(r_stock: pd.Series, scale: pd.Series, cost: float = 0.005) -> tuple[pd.Series, float]:
    s = scale.reindex(r_stock.index).fillna(1.0).clip(0.0, 1.0)
    turn = s.diff().abs().fillna(0.0)
    net = s * r_stock - turn * cost
    yrs = len(r_stock) / 252.0
    return net, float(turn.sum() / yrs)


def apply_vol_and_dd_causal(
    ret_ser: pd.Series,
    vol_target: float | None = None,
    vol_win: int = 20,
    min_mult: float = 0.3,
    max_mult: float = 1.0,
    dd_trig: float | None = None,
    dd_rec: float = -0.04,
    dd_cut: float = 0.4,
    rebal_cost: float = 0.005,
) -> pd.Series:
    """Strictly causal post-sizing overlay on a return series (with realistic cost on exposure delta)."""
    mult = pd.Series(1.0, index=ret_ser.index)
    if vol_target is not None:
        rv = (ret_ser.rolling(vol_win, min_periods=10).std() * np.sqrt(252)).shift(1)
        vm = (vol_target / rv.replace(0, np.nan)).clip(min_mult, max_mult).fillna(1.0)
        mult = vm

    if dd_trig is not None:
        vals = ret_ser.to_numpy(dtype=np.float64)
        m_arr = mult.to_numpy(dtype=np.float64)
        eq = peak = 1.0
        state = 1.0
        out_m = np.empty(len(vals))
        prev_m = m_arr[0]
        for i, r in enumerate(vals):
            eff = m_arr[i] * state
            out_m[i] = eff
            cost_hit = abs(eff - prev_m) * rebal_cost
            prev_m = eff
            eq *= (1.0 + eff * r - cost_hit)
            if eq > peak:
                peak = eq
            dd = eq / peak - 1.0
            if state >= 1.0 and dd <= dd_trig:
                state = dd_cut
            elif state < 1.0 and dd >= dd_rec:
                state = 1.0
        mult = pd.Series(out_m, index=ret_ser.index)

    turn = mult.diff().abs().fillna(0.0)
    return mult * ret_ser - turn * rebal_cost


def report_design(name: str, ser: pd.Series):
    s_all = slice_stats(ser, COMMON_START, DESIGN_END)
    s_1 = slice_stats(ser, COMMON_START, "2016-12-31")
    s_2 = slice_stats(ser, "2017-01-01", DESIGN_END)
    yrs = []
    for y in range(2012, 2024):
        x = ser[(ser.index.year == y) & (ser.index <= pd.Timestamp(DESIGN_END))]
        if len(x) > 10:
            eq = (1.0 + x).cumprod()
            yrs.append(float(eq.iloc[-1] - 1.0))
    min_yr = min(yrs) if yrs else np.nan
    return {
        "name": name,
        "ann": s_all["ann"], "mdd": s_all["mdd"], "sh": s_all["sharpe"], "cal": s_all["calmar"],
        "p1_ann": s_1["ann"], "p1_mdd": s_1["mdd"],
        "p2_ann": s_2["ann"], "p2_mdd": s_2["mdd"],
        "min_yr": min_yr,
    }


def main():
    t0 = time.time()
    D = Data()
    ind_map = load_industry_dict()
    facs = build_all_factors(D)
    mkt = build_causal_market_signals(D)

    r_ami60 = cs_rank(facs["amihud_60"])
    r_ami5 = cs_rank(facs["amihud_5"])
    r_hl20 = cs_rank(facs["illiq_hl_20"])
    r_tstd = cs_rank(facs["turn_std_20"])
    r_inrev = cs_rank(facs["in_vol_w_rev_20"])
    g_nomax = facs["nomax_40"].rank(axis=1, pct=True) >= 0.20

    # Step 2 winners (strictly Design Set)
    sleeve_specs = {
        "F0_nomax": dict(fac_df=facs["amihud_60"], gate_mask_df=g_nomax, n=15, k_hold=15, rebal=60, offsets=(0, 20, 40), size=(0.02, 0.12), ind_cap=None),
        "C2_hl_tstd": dict(fac_df=0.60 * r_hl20 + 0.40 * r_tstd, gate_mask_df=g_nomax, n=15, k_hold=15, rebal=60, offsets=(0, 20, 40), size=(0.02, 0.12), ind_cap=3),
        "C7_ami5_inrev": dict(fac_df=0.40 * r_ami5 + 0.30 * r_tstd + 0.30 * r_inrev, gate_mask_df=g_nomax, n=15, k_hold=15, rebal=60, offsets=(0, 20, 40), size=(0.02, 0.12), ind_cap=3),
        "F0_R20_buf35": dict(fac_df=facs["amihud_60"], gate_mask_df=g_nomax, n=15, k_hold=35, rebal=20, offsets=(0, 7, 14), size=(0.02, 0.12), ind_cap=3),
    }

    sleeves = {}
    for sname, kw in sleeve_specs.items():
        r, trn = run_buffered_cohorts(
            D, cost=0.005, star_cap=5, ind_map=ind_map, st_filter=True, tradable=True, end_date=DESIGN_END, **kw
        )
        r = r[(r.index >= pd.Timestamp(COMMON_START)) & (r.index <= pd.Timestamp(DESIGN_END))]
        sleeves[sname] = r
        ex = r - D.idx_ret.reindex(r.index).fillna(0.0)
        st_ex = stats(ex)
        print(f"Sleeve {sname:16s} | ex={st_ex['ann']*100:5.1f}%/{st_ex['mdd']*100:5.1f}%/Sh{st_ex['sharpe']:.2f}", flush=True)

    # Multi-sleeve orthogonal ensemble
    ens_df = pd.DataFrame(sleeves).dropna()
    r_ens = 0.35 * ens_df["F0_nomax"] + 0.25 * ens_df["C2_hl_tstd"] + 0.25 * ens_df["C7_ami5_inrev"] + 0.15 * ens_df["F0_R20_buf35"]
    ex_ens = r_ens - D.idx_ret.reindex(r_ens.index).fillna(0.0)
    st_ex_e = stats(ex_ens)
    print(f"ENSEMBLE 4-SLEEVE    | ex={st_ex_e['ann']*100:5.1f}%/{st_ex_e['mdd']*100:5.1f}%/Sh{st_ex_e['sharpe']:.2f}/Cal{st_ex_e['calmar']:.2f}", flush=True)

    idx_d = r_ens.index
    ir_d = D.idx_ret.reindex(idx_d).fillna(0.0)
    mkt_d = mkt.reindex(idx_d)

    # Build causal timing & gross signals
    s_ma15 = ma_scale(r_ens, D.idx, ma=15, cut=0.20, hyst=0.020)
    s_ma15_0 = ma_scale(r_ens, D.idx, ma=15, cut=0.00, hyst=0.020)
    s_ma30 = ma_scale(r_ens, D.idx, ma=30, cut=0.20, hyst=0.025)
    s_ma60 = ma_scale(r_ens, D.idx, ma=60, cut=0.00, hyst=0.020)

    # Dual trend + style signal for net beta
    # Bullish only when 000852 > MA15 AND (000852 > MA60 or SMB > MA40)
    s_dual_net = pd.Series(0.0, index=idx_d)
    bull_full = (s_ma15 > 0.5) & (mkt_d["idx_gt_ma60"] | mkt_d["smb_gt_ma40"])
    bull_half = (s_ma15 > 0.5) & (~bull_full)
    s_dual_net[bull_full] = 1.0
    s_dual_net[bull_half] = 0.30
    s_dual_net[s_ma15 <= 0.5] = 0.0

    # Pure SMB-filtered MA15
    s_smb_net = s_ma15_0.copy()
    s_smb_net[(s_ma15_0 > 0.5) & (~mkt_d["smb_gt_ma60"])] = 0.25

    # Alpha-spread trend (causal rolling excess return & drawdown)
    sp_daily = (r_ens - ir_d).fillna(0.0)
    sp_eq = (1.0 + sp_daily).cumprod()
    sp_gt_ma40 = (sp_eq > sp_eq.rolling(40).mean()).shift(1).fillna(True)
    sp_gt_ma60 = (sp_eq > sp_eq.rolling(60).mean()).shift(1).fillna(True)
    sp_dd8 = spread_dd_gross(r_ens, ir_d, trigger=-0.08, recover=-0.03, cut=0.40)
    sp_dd6 = spread_dd_gross(r_ens, ir_d, trigger=-0.06, recover=-0.02, cut=0.35)
    sp_ret5 = spread_ret_gross(r_ens, ir_d, win=5, trigger=-0.04, recover=0.0, cut=0.30)
    br_ld = breadth_gross(mkt_d["ld_ratio"].shift(-1).fillna(0.0), idx_d, trigger=0.04, cool_days=10, cut=0.30)  # breadth_gross already shifts internally

    # Combined gross brake
    g_alpha_guard = np.minimum(sp_dd8, sp_ret5)
    g_alpha_ma = pd.Series(np.where(sp_gt_ma60, 1.0, 0.50), index=idx_d)
    g_full_guard = np.minimum(g_alpha_guard, np.where(sp_gt_ma40 | (mkt_d["smb_gt_ma60"]), 1.0, 0.60))

    reports = []

    # === TRACK A: PURE LONG-ONLY ===
    print("\n=== TRACK A: PURE LONG-ONLY (Design <= 2023-06-30, cost=0.5%) ===", flush=True)
    cash_configs = [
        ("A0_BASE_F0_MA30", *eval_cash_with_scale(sleeves["F0_nomax"].reindex(idx_d), s_ma30, 0.005)),
        ("A1_ENS_MA30", *eval_cash_with_scale(r_ens, s_ma30, 0.005)),
        ("A2_ENS_MA15", *eval_cash_with_scale(r_ens, s_ma15, 0.005)),
        ("A3_ENS_DUAL_NET", *eval_cash_with_scale(r_ens, s_dual_net, 0.005)),
        ("A4_ENS_DUAL_SPDD", *eval_cash_with_scale(r_ens, np.minimum(s_dual_net, g_alpha_guard), 0.005)),
        ("A5_ENS_MA15_SPDD", *eval_cash_with_scale(r_ens, np.minimum(s_ma15_0, g_alpha_guard), 0.005)),
    ]
    for name, ser, trn_t in cash_configs:
        rep = report_design(name, ser)
        reports.append(rep)
        print(f"  {name:22s} t={trn_t:4.1f} | ann={rep['ann']*100:5.1f}% mdd={rep['mdd']*100:6.1f}% Sh={rep['sh']:4.2f} Cal={rep['cal']:4.2f} | 11-16:{rep['p1_ann']*100:4.1f}%/{rep['p1_mdd']*100:5.1f}% | 17-23:{rep['p2_ann']*100:4.1f}%/{rep['p2_mdd']*100:5.1f}% | minY={rep['min_yr']*100:+5.1f}%", flush=True)

    # Plus vol-target & DD brake on A2/A3
    for base_name, ser_b in [("A2", cash_configs[2][1]), ("A3", cash_configs[3][1])]:
        s_vd = apply_vol_and_dd_causal(ser_b, vol_target=0.16, vol_win=20, min_mult=0.30, max_mult=1.0, dd_trig=-0.08, dd_rec=-0.03, dd_cut=0.40, rebal_cost=0.005)
        rep = report_design(f"{base_name}_VT16_DD8", s_vd)
        reports.append(rep)
        print(f"  {rep['name']:22s}        | ann={rep['ann']*100:5.1f}% mdd={rep['mdd']*100:6.1f}% Sh={rep['sh']:4.2f} Cal={rep['cal']:4.2f} | 11-16:{rep['p1_ann']*100:4.1f}%/{rep['p1_mdd']*100:5.1f}% | 17-23:{rep['p2_ann']*100:4.1f}%/{rep['p2_mdd']*100:5.1f}% | minY={rep['min_yr']*100:+5.1f}%", flush=True)

    # === TRACK B: HEDGED (Stock <= 1.0, Short 000852 Futures, 0.8% stock / 0.02% fut + 5% basis) ===
    print("\n=== TRACK B: DYNAMIC HEDGED (Design <= 2023-06-30, 0.8% stock / 5% basis) ===", flush=True)
    hedge_configs = [
        ("B0_BASE_F0_MA15", sleeves["F0_nomax"].reindex(idx_d), s_ma15, pd.Series(1.0, index=idx_d)),
        ("B1_ENS_MA15_FULLG", r_ens, s_ma15, pd.Series(1.0, index=idx_d)),
        ("B2_ENS_MA15_0_SPDD8", r_ens, s_ma15_0, sp_dd8),
        ("B3_ENS_MA15_0_GUARD", r_ens, s_ma15_0, g_alpha_guard),
        ("B4_ENS_DUAL_GUARD", r_ens, s_dual_net, g_alpha_guard),
        ("B5_ENS_SMB_GUARD", r_ens, s_smb_net, g_full_guard),
        ("B6_ENS_ALWAYS_NEUT", r_ens, pd.Series(0.0, index=idx_d), g_alpha_guard),
        ("B7_ENS_DUAL_ALPHAMA", r_ens, s_dual_net, np.minimum(g_alpha_guard, g_alpha_ma)),
        ("B8_C7_DUAL_GUARD", sleeves["C7_ami5_inrev"].reindex(idx_d), s_dual_net, g_alpha_guard),
    ]
    hdg_series = {}
    for name, r_s, net_s, gross_s in hedge_configs:
        ser, g_t, h_t = eval_hedge_with_gross(r_s, net_s, gross_s, ir_d, stock_cost=0.008, hedge_cost=0.0002, basis_ann=0.05)
        hdg_series[name] = ser
        rep = report_design(name, ser)
        reports.append(rep)
        print(f"  {name:22s} g={g_t:4.1f} | ann={rep['ann']*100:5.1f}% mdd={rep['mdd']*100:6.1f}% Sh={rep['sh']:4.2f} Cal={rep['cal']:4.2f} | 11-16:{rep['p1_ann']*100:4.1f}%/{rep['p1_mdd']*100:5.1f}% | 17-23:{rep['p2_ann']*100:4.1f}%/{rep['p2_mdd']*100:5.1f}% | minY={rep['min_yr']*100:+5.1f}%", flush=True)

    # === TRACK C: DYNAMIC LEVERAGE / PORTABLE ALPHA (1.2x~1.5x or Vol-Targeted up to 1.5x) ===
    print("\n=== TRACK C: VOL-TARGETED / LEVERAGED OVERLAY ON TOP HEDGED ENGINES (Design) ===", flush=True)
    for bname in ["B3_ENS_MA15_0_GUARD", "B4_ENS_DUAL_GUARD", "B5_ENS_SMB_GUARD", "B7_ENS_DUAL_ALPHAMA"]:
        ser_b = hdg_series[bname]
        for vt, mx_l, dd_t in [(0.22, 1.4, -0.09), (0.25, 1.5, -0.10), (0.20, 1.6, -0.08)]:
            # Note: scaling a hedged portfolio adjusts stock + futures simultaneously
            s_lev = apply_vol_and_dd_causal(ser_b, vol_target=vt, vol_win=20, min_mult=0.35, max_mult=mx_l, dd_trig=dd_t, dd_rec=-0.03, dd_cut=0.45, rebal_cost=0.005)
            rep = report_design(f"{bname[:2]}_VT{int(vt*100)}_L{int(mx_l*10)}_DD{int(-dd_t*100)}", s_lev)
            reports.append(rep)
            print(f"  {rep['name']:22s}        | ann={rep['ann']*100:5.1f}% mdd={rep['mdd']*100:6.1f}% Sh={rep['sh']:4.2f} Cal={rep['cal']:4.2f} | 11-16:{rep['p1_ann']*100:4.1f}%/{rep['p1_mdd']*100:5.1f}% | 17-23:{rep['p2_ann']*100:4.1f}%/{rep['p2_mdd']*100:5.1f}% | minY={rep['min_yr']*100:+5.1f}%", flush=True)

    Path("results/step3_regime_hedge_design.json").write_text(json.dumps(reports, indent=2))
    print(f"\nDone in {time.time()-t0:.1f}s")


if __name__ == "__main__":
    main()
