#!/usr/bin/env python3
"""
Goal Round 5: Sharpe >= 2.0 / Calmar >= 2.0 Optimization (Strict Design Set Only)
================================================================================
Tests ONLY on Design Set (2014-01-02 ~ 2023-06-30):
  1) Clean Risk-Parity Cross-Asset Trend CTA (Long-only trend on Gold, Nasdaq, SP500, 5Y Treasury, Dividend;
     excess returns over sh511880 financing rate; 0.03% avg transaction cost).
  2) Balanced Equity Alpha Leg combining F0_0110 + F0_0212 + C2_hl_tstd + F0_R20_buf35 (no C7)
     with Dual Net Beta + LROT + Microcap Spread Guard.
  3) Causal Portfolio-Level Vol-Targeting & DD-Brake implemented on the low-cost Futures/ETF overlay
     (no daily stock churn!).
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from research.f1_lab import Data, ma_scale, stats, slice_stats
from research.step1_factor_scan import build_all_factors, cs_rank, DESIGN_END, COMMON_START
from research.step2_alpha_architecture import load_industry_dict, run_buffered_cohorts
from research.step3_regime_and_hedge import build_causal_market_signals
from research.step4_breakthrough_search import eval_multi_index_hedge
from research.f1_v3_hedge_guard import spread_dd_gross, spread_ret_gross

ETF_START = "2014-01-02"


def build_rp_cross_asset_excess(etfs: dict[str, pd.Series], dates: pd.DatetimeIndex, target_vol: float = 0.14):
    """
    Causal Risk-Parity Trend Excess Return Stream (over sh511880 financing rate):
      - Assets: sh518880 (Gold), sh513100 (Nasdaq), sh513500 (SP500), sh511010 (5Y Treasury), sh510880 (Dividend)
      - Trend signal (strictly t-1): average of price > MA(10, 20, 60, 120), long-only [0, 1]
      - Inverse-vol weighting across assets (20d/60d vol), normalized to target_vol (rebalanced every 5 days to save cost)
      - Cost: 0.03% one-way (blend of 0.02% futures & 0.05% ETFs)
    """
    syms = ["sh518880", "sh513100", "sh513500", "sh511010", "sh510880"]
    px = pd.DataFrame({s: etfs[s].reindex(dates).ffill() for s in syms})
    ret = px.pct_change().fillna(0.0)
    r_cash = etfs["sh511880"].reindex(dates).ffill().pct_change().fillna(0.0)
    ex_ret = ret.sub(r_cash, axis=0)

    # Multi-MA trend score (0 to 1)
    sigs = [(px > px.rolling(w).mean()).astype(float) for w in (10, 20, 60, 120)]
    trend = (sum(sigs) / 4.0).shift(1).fillna(0.0)

    # Volatility estimate per asset (blend of 20d and 60d realized vol, shifted t-1)
    rv = (0.5 * ret.rolling(20).std() + 0.5 * ret.rolling(60).std()) * np.sqrt(252)
    rv = rv.shift(1).clip(lower=0.015).fillna(0.15)

    # Equal risk budget per active asset: weight_i = trend_i * (target_vol / len(syms)) / rv_i
    # (cap individual weight: 4.0x for 5Y treasury futures TF, 1.0x for equity/gold)
    raw_w = trend.div(rv) * (target_vol / len(syms))
    for s in syms:
        cap = 4.0 if s == "sh511010" else 1.2
        raw_w[s] = raw_w[s].clip(0.0, cap)

    # Rebalance weights every 5 trading days (or smooth) to avoid daily noise
    w_5d = raw_w.iloc[::5].reindex(dates).ffill().fillna(0.0)
    gross_ex = (w_5d * ex_ret).sum(axis=1)
    turn = w_5d.diff().abs().sum(axis=1).fillna(0.0)
    net_ex = gross_ex - turn * 0.0003

    # Also build Global-only (Gold + Nasdaq + SP500 + Treasury, ZERO A-share equity exposure!)
    glob_syms = ["sh518880", "sh513100", "sh513500", "sh511010"]
    wg_5d = raw_w[glob_syms].iloc[::5].reindex(dates).ffill().fillna(0.0) * (len(syms) / len(glob_syms))
    net_glob_ex = (wg_5d * ex_ret[glob_syms]).sum(axis=1) - wg_5d.diff().abs().sum(axis=1).fillna(0.0) * 0.0003

    return net_ex, net_glob_ex


def apply_overlay_vol_dd_control(
    eq_ret: pd.Series,
    ca_ret: pd.Series,
    idx_ret: pd.Series,
    vol_target: float = 0.18,
    dd_trig: float = -0.09,
    dd_rec: float = -0.03,
    dd_cut: float = 0.45,
) -> pd.Series:
    """
    Causal portfolio vol-target & DD-brake applied ONLY via low-cost futures/ETF overlay:
      - `ca_ret` scales dynamically by m_ca in [0.3, 1.5] based on portfolio 20d realized vol & DD.
      - Whenever portfolio DD <= dd_trig or portfolio vol > vol_target, we ALSO add defensive short 000852
        (or trim net equity beta via 000852 futures at 0.02% cost + 5%/yr basis), WITHOUT touching stock holdings!
    """
    base = eq_ret + ca_ret
    rv20 = (base.rolling(20, min_periods=10).std() * np.sqrt(252)).shift(1).fillna(vol_target)
    # Only adjust every 5 days or smooth? Smooth causal scalar on CA + defensive IM beta hedge
    vals_eq = eq_ret.to_numpy(dtype=np.float64)
    vals_ca = ca_ret.to_numpy(dtype=np.float64)
    vals_ir = idx_ret.reindex(eq_ret.index).fillna(0.0).to_numpy(dtype=np.float64)
    rv_arr = rv20.to_numpy(dtype=np.float64)

    eq = peak = 1.0
    state = 1.0
    prev_m = 1.0
    prev_h = 0.0
    out = np.empty(len(vals_eq))

    for i in range(len(vals_eq)):
        # Causal vol scalar
        v_sc = min(1.3, max(0.35, vol_target / max(rv_arr[i], 0.05)))
        m_ca = v_sc * state
        # If in DD brake or high vol, hedge extra equity beta with short 000852 futures
        extra_short = 0.0
        if state < 1.0:
            extra_short = 0.40
        elif rv_arr[i] > vol_target * 1.25:
            extra_short = min(0.40, (rv_arr[i] - vol_target) / vol_target * 0.4)

        cost_ca = abs(m_ca - prev_m) * 0.0003
        cost_im = abs(extra_short - prev_h) * 0.0002 + extra_short * (0.05 / 252.0)
        prev_m = m_ca
        prev_h = extra_short

        r_day = vals_eq[i] + m_ca * vals_ca[i] - extra_short * vals_ir[i] - cost_ca - cost_im
        out[i] = r_day
        eq *= (1.0 + r_day)
        if eq > peak:
            peak = eq
        dd = eq / peak - 1.0
        if state >= 1.0 and dd <= dd_trig:
            state = dd_cut
        elif state < 1.0 and dd >= dd_rec:
            state = 1.0

    return pd.Series(out, index=eq_ret.index)


def main():
    t0 = time.time()
    D = Data()
    assets = pd.read_pickle(ROOT / "data/research_assets.pkl")
    ind_map = load_industry_dict()
    facs = build_all_factors(D)
    mkt = build_causal_market_signals(D)

    r_hl20 = cs_rank(facs["illiq_hl_20"])
    r_tstd = cs_rank(facs["turn_std_20"])
    g_nomax = facs["nomax_40"].rank(axis=1, pct=True) >= 0.20

    # Sleeves (strictly Design <= 2023-06-30)
    r_0110, _ = run_buffered_cohorts(D, offsets=(0, 20, 40), fac_df=facs["amihud_60"], gate_mask_df=g_nomax, n=15, k_hold=15, rebal=60, size=(0.01, 0.10), cost=0.005, star_cap=5, st_filter=True, tradable=True, end_date=DESIGN_END)
    r_0212, _ = run_buffered_cohorts(D, offsets=(0, 20, 40), fac_df=facs["amihud_60"], gate_mask_df=g_nomax, n=15, k_hold=15, rebal=60, size=(0.02, 0.12), cost=0.005, star_cap=5, st_filter=True, tradable=True, end_date=DESIGN_END)
    r_c2, _ = run_buffered_cohorts(D, offsets=(0, 20, 40), fac_df=0.60 * r_hl20 + 0.40 * r_tstd, gate_mask_df=g_nomax, n=15, k_hold=15, rebal=60, size=(0.02, 0.12), cost=0.005, star_cap=5, ind_cap=3, ind_map=ind_map, st_filter=True, tradable=True, end_date=DESIGN_END)
    r_r20, _ = run_buffered_cohorts(D, offsets=(0, 7, 14), fac_df=facs["amihud_60"], gate_mask_df=g_nomax, n=15, k_hold=35, rebal=20, size=(0.02, 0.12), cost=0.005, star_cap=5, ind_cap=3, ind_map=ind_map, st_filter=True, tradable=True, end_date=DESIGN_END)

    # Blend A (Pure Amihud60) vs Blend B (Amihud60 + C2_hl_tstd)
    r_stk_A = (0.40 * r_0110 + 0.40 * r_0212 + 0.20 * r_r20).loc[ETF_START:DESIGN_END]
    r_stk_B = (0.35 * r_0110 + 0.25 * r_0212 + 0.25 * r_c2 + 0.15 * r_r20).loc[ETF_START:DESIGN_END]

    idx_d = r_stk_A.index
    ir_d = D.idx_ret.reindex(idx_d).fillna(0.0)
    rl_d = mkt["r_large"].reindex(idx_d).fillna(0.0)
    mkt_d = mkt.reindex(idx_d)

    smb = mkt_d["smb_ratio"]
    smb_slow = (smb > smb.rolling(60).mean()).shift(1).fillna(True)
    eq_l = (1.0 + rl_d).cumprod()
    l_gt_ma20 = (eq_l > eq_l.rolling(20).mean()).shift(1).fillna(False)
    l_gt_ma60 = (eq_l > eq_l.rolling(60).mean()).shift(1).fillna(False)

    def make_eq_variants(r_stk, tag):
        s15_0 = ma_scale(r_stk, D.idx, ma=15, cut=0.0, hyst=0.020)
        sp_dd8 = spread_dd_gross(r_stk, ir_d, trigger=-0.08, recover=-0.03, cut=0.40)
        sp_ret5 = spread_ret_gross(r_stk, ir_d, win=5, trigger=-0.04, recover=0.0, cut=0.30)
        g_guard = np.minimum(sp_dd8, sp_ret5)
        net_dual = pd.Series(0.0, index=idx_d)
        bull_full = (s15_0 > 0.5) & (mkt_d["idx_gt_ma60"] | smb_slow)
        net_dual[bull_full] = 1.0
        net_dual[(s15_0 > 0.5) & (~bull_full)] = 0.25
        ps_dual = np.minimum(net_dual, g_guard) - g_guard
        pl_80 = pd.Series(np.where((~smb_slow) & l_gt_ma20 & l_gt_ma60, 0.80, 0.0), index=idx_d)

        eq_dual = eval_multi_index_hedge(r_stk, ir_d, rl_d, g_guard, ps_dual, pd.Series(0.0, index=idx_d), stock_cost=0.008)
        eq_lrot = eval_multi_index_hedge(r_stk, ir_d, rl_d, g_guard, ps_dual, pl_80, stock_cost=0.008)
        return {f"{tag}_DUAL": eq_dual, f"{tag}_LROT80": eq_lrot}

    eq_vars = {**make_eq_variants(r_stk_A, "A"), **make_eq_variants(r_stk_B, "B")}

    ca_all_ex, ca_glob_ex = build_rp_cross_asset_excess(assets["etfs"], D.dates, target_vol=0.14)
    ca_all_18, ca_glob_18 = build_rp_cross_asset_excess(assets["etfs"], D.dates, target_vol=0.18)

    print("=== 1. Risk-Parity Cross-Asset Excess Sleeves (2014-01-02 ~ 2023-06-30 Design) ===", flush=True)
    for nm, ser in [("CA_RP_ALL_14", ca_all_ex), ("CA_RP_GLOB_14", ca_glob_ex), ("CA_RP_ALL_18", ca_all_18), ("CA_RP_GLOB_18", ca_glob_18)]:
        s = ser.loc[ETF_START:DESIGN_END]
        st = stats(s)
        print(f"  {nm:16s} | ann={st['ann']*100:5.1f}% mdd={st['mdd']*100:6.1f}% Sh={st['sharpe']:4.2f} Cal={st['calmar']:4.2f} | corr_B_DUAL={s.corr(eq_vars['B_DUAL']):+.2f}", flush=True)

    print("\n=== 2. Stacked Portable Alpha + Overlay Vol/DD Control (Design 2014-01-02 ~ 2023-06-30) ===", flush=True)
    for eq_nm, eq_s in eq_vars.items():
        for ca_nm, ca_s in [("GLOB14", ca_glob_ex), ("GLOB18", ca_glob_18), ("ALL18", ca_all_18)]:
            ca_d = ca_s.loc[ETF_START:DESIGN_END]
            # Raw stacked (1.0x EQ + 1.0x CA)
            raw_comb = eq_s + ca_d
            # With causal overlay Vol/DD control (vt=0.18, dd=-0.09)
            ctrl_18 = apply_overlay_vol_dd_control(eq_s, ca_d, ir_d, vol_target=0.18, dd_trig=-0.09, dd_rec=-0.03, dd_cut=0.45)
            # With slightly tighter vt=0.16, dd=-0.07
            ctrl_16 = apply_overlay_vol_dd_control(eq_s, ca_d, ir_d, vol_target=0.16, dd_trig=-0.07, dd_rec=-0.02, dd_cut=0.40)

            for tag, ser in [(f"{eq_nm}+{ca_nm}_RAW", raw_comb), (f"{eq_nm}+{ca_nm}_VT18", ctrl_18), (f"{eq_nm}+{ca_nm}_VT16", ctrl_16)]:
                st = stats(ser)
                p1 = slice_stats(ser, ETF_START, "2017-12-31")
                p2 = slice_stats(ser, "2018-01-01", DESIGN_END)
                yrs = [float((1 + ser[ser.index.year == y]).cumprod().iloc[-1] - 1) for y in range(2014, 2024) if len(ser[ser.index.year == y]) > 10]
                print(f"  {tag:24s} | ann={st['ann']*100:5.1f}% mdd={st['mdd']*100:6.1f}% Sh={st['sharpe']:4.2f} Cal={st['calmar']:4.2f} | "
                      f"14-17:{p1['ann']*100:4.1f}%/{p1['mdd']*100:5.1f}% | 18-23:{p2['ann']*100:4.1f}%/{p2['mdd']*100:5.1f}% | minY={min(yrs)*100:+5.1f}%", flush=True)

    print(f"\nDone in {time.time()-t0:.1f}s")


if __name__ == "__main__":
    main()
