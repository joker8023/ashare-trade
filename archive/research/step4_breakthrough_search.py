#!/usr/bin/env python3
"""
Step 4: Breakthrough Search on Design Set (2011-09-27 ~ 2023-06-30)
====================================================================
Tests 4 unexplored avenues to see if we can break past 30%/-20% towards >40%/<20%:
  1) Concentrated N (N=5, 8, 10 across 3 staggered cohorts) & tighter size bands (0.01~0.08, 0.02~0.10)
  2) Style-Adaptive Rotation: when Small/Large (smb_ratio) breaks down & Large-cap > MA20,
     rotate futures/equity beta from 000852 to Large-Cap (top-300 proxy / 000300) OR pair-trade (Long IF / Short IM)
  3) Futures-only Vol-Targeted Overlay (adjusting futures beta/leverage at 0.02% cost, NOT daily stock churn!)
  4) Stock-level Trailing Stop / Take-Profit inside run_buffered_realistic (tested multi-cohort on Design Set)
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
from research.step3_regime_and_hedge import build_causal_market_signals, report_design
from research.f1_v3_hedge_guard import eval_hedge_with_gross, spread_dd_gross, spread_ret_gross


def eval_multi_index_hedge(
    r_stock: pd.Series,
    r_idx_small: pd.Series,
    r_idx_large: pd.Series,
    gross_s: pd.Series,
    fut_small_pos: pd.Series,
    fut_large_pos: pd.Series,
    stock_cost: float = 0.008,
    fut_cost: float = 0.0002,
    basis_small_short: float = 0.05,
    basis_large_short: float = 0.015,
) -> pd.Series:
    """
    General portfolio accounting:
      ret = g * r_stock + pos_small * r_small + pos_large * r_large
            - |Δg|*stock_cost - (|Δpos_small|+|Δpos_large|)*fut_cost - basis_cost
    Note: shorting IM (000852) pays 5%/yr basis; longing IM earns 0% (conservative);
          shorting IF (000300) pays 1.5%/yr basis; longing IF earns 0% (conservative).
    """
    idx = r_stock.index
    g = gross_s.reindex(idx).fillna(1.0).clip(0.0, 1.5)
    ps = fut_small_pos.reindex(idx).fillna(0.0)
    pl = fut_large_pos.reindex(idx).fillna(0.0)
    rs = r_idx_small.reindex(idx).fillna(0.0)
    rl = r_idx_large.reindex(idx).fillna(0.0)

    g_turn = g.diff().abs().fillna(0.0)
    s_turn = ps.diff().abs().fillna(0.0)
    l_turn = pl.diff().abs().fillna(0.0)

    basis_cost = (-ps).clip(lower=0.0) * (basis_small_short / 252.0) + (-pl).clip(lower=0.0) * (basis_large_short / 252.0)
    return g * r_stock + ps * rs + pl * rl - g_turn * stock_cost - (s_turn + l_turn) * fut_cost - basis_cost


def main():
    t0 = time.time()
    D = Data()
    ind_map = load_industry_dict()
    facs = build_all_factors(D)
    mkt = build_causal_market_signals(D)

    r_ami60 = cs_rank(facs["amihud_60"])
    r_ami20 = cs_rank(facs["amihud_20"])
    r_ami5 = cs_rank(facs["amihud_5"])
    r_hl20 = cs_rank(facs["illiq_hl_20"])
    r_tstd = cs_rank(facs["turn_std_20"])
    r_inrev = cs_rank(facs["in_vol_w_rev_20"])
    r_pv60 = cs_rank(facs["pv_corr_60"])
    g_nomax = facs["nomax_40"].rank(axis=1, pct=True) >= 0.20

    # Composite A: F0_nomax (amihud_60 + nomax)
    # Composite B: High-conviction AlphaBlend = 0.35*ami60 + 0.25*hl20 + 0.20*tstd + 0.20*inrev
    f_blend = 0.35 * r_ami60 + 0.25 * r_hl20 + 0.20 * r_tstd + 0.20 * r_inrev
    # Composite C: 0.40*ami5 + 0.30*tstd + 0.30*inrev (highest Design ex_Sh 1.61)
    f_c7 = 0.40 * r_ami5 + 0.30 * r_tstd + 0.30 * r_inrev

    print("=== 1. Concentrated N & Tight Size Bands (Design <= 2023-06-30) ===", flush=True)
    sleeves = {}
    configs = [
        ("F0_N15_0212", facs["amihud_60"], g_nomax, 15, 15, 60, (0, 20, 40), (0.02, 0.12), None),
        ("F0_N8_0212", facs["amihud_60"], g_nomax, 8, 8, 60, (0, 20, 40), (0.02, 0.12), 2),
        ("F0_N5_0212", facs["amihud_60"], g_nomax, 5, 5, 60, (0, 20, 40), (0.02, 0.12), 2),
        ("F0_N8_0110", facs["amihud_60"], g_nomax, 8, 8, 60, (0, 20, 40), (0.01, 0.10), 2),
        ("BLEND_N15_0212", f_blend, g_nomax, 15, 15, 60, (0, 20, 40), (0.02, 0.12), 3),
        ("BLEND_N8_0212", f_blend, g_nomax, 8, 8, 60, (0, 20, 40), (0.02, 0.12), 2),
        ("BLEND_N8_0110", f_blend, g_nomax, 8, 8, 60, (0, 20, 40), (0.01, 0.10), 2),
        ("BLEND_N5_0110", f_blend, g_nomax, 5, 5, 60, (0, 20, 40), (0.01, 0.10), 2),
        ("C7_N8_0212", f_c7, g_nomax, 8, 8, 60, (0, 20, 40), (0.02, 0.12), 2),
        ("BLEND_R30_N8_buf24", f_blend, g_nomax, 8, 24, 30, (0, 10, 20), (0.02, 0.12), 2),
        ("BLEND_R20_N8_buf24", f_blend, g_nomax, 8, 24, 20, (0, 7, 14), (0.02, 0.12), 2),
    ]
    for name, fdf, gate, n_stk, k_h, reb, offs, sz, icap in configs:
        r, trn = run_buffered_cohorts(
            D, offsets=offs, fac_df=fdf, gate_mask_df=gate, n=n_stk, k_hold=k_h,
            rebal=reb, size=sz, cost=0.005, star_cap=max(1, n_stk // 3), ind_cap=icap, ind_map=ind_map,
            st_filter=True, tradable=True, end_date=DESIGN_END,
        )
        r = r[(r.index >= pd.Timestamp(COMMON_START)) & (r.index <= pd.Timestamp(DESIGN_END))]
        sleeves[name] = r
        ir = D.idx_ret.reindex(r.index).fillna(0.0)
        ex = r - ir
        s_ma15 = ma_scale(r, D.idx, ma=15, cut=0.20, hyst=0.020)
        hdg, _, _ = eval_hedge_with_gross(r, s_ma15, pd.Series(1.0, index=r.index), ir)
        st_r, st_ex, st_h = stats(r), stats(ex), stats(hdg)
        print(f"  {name:20s} | raw={st_r['ann']*100:5.1f}%/{st_r['mdd']*100:5.1f}% | ex={st_ex['ann']*100:5.1f}%/{st_ex['mdd']*100:5.1f}%/Sh{st_ex['sharpe']:.2f} | hdg={st_h['ann']*100:5.1f}%/{st_h['mdd']*100:5.1f}%/C{st_h['calmar']:.2f}", flush=True)

    # Ensemble of best concentrated sleeves (F0_N8_0110 + BLEND_N8_0212 + C7_N8_0212 + BLEND_R30_N8_buf24)
    idx_d = sleeves["F0_N15_0212"].index
    r_conc = (
        0.30 * sleeves["F0_N8_0110"].reindex(idx_d)
        + 0.30 * sleeves["BLEND_N8_0212"].reindex(idx_d)
        + 0.25 * sleeves["C7_N8_0212"].reindex(idx_d)
        + 0.15 * sleeves["BLEND_R30_N8_buf24"].reindex(idx_d)
    )
    r_base = sleeves["F0_N15_0212"]
    ir_d = D.idx_ret.reindex(idx_d).fillna(0.0)
    rl_d = mkt["r_large"].reindex(idx_d).fillna(0.0)
    mkt_d = mkt.reindex(idx_d)

    print(f"\n  CONC_4SLEEVE         | raw={stats(r_conc)['ann']*100:5.1f}%/{stats(r_conc)['mdd']*100:5.1f}% | ex={stats(r_conc-ir_d)['ann']*100:5.1f}%/{stats(r_conc-ir_d)['mdd']*100:5.1f}%/Sh{stats(r_conc-ir_d)['sharpe']:.2f}", flush=True)

    # === 2. Style-Adaptive Rotation & Cross-Index Pair CTA + Dynamic Futures Scaling ===
    print("\n=== 2. Style-Adaptive Hedge + Futures Trend/Style Overlay (Design) ===", flush=True)
    # Causal signals
    s_ma15 = ma_scale(r_conc, D.idx, ma=15, cut=0.0, hyst=0.020)
    s_ma30 = ma_scale(r_conc, D.idx, ma=30, cut=0.0, hyst=0.025)
    eq_l = (1.0 + rl_d).cumprod()
    l_gt_ma20 = (eq_l > eq_l.rolling(20).mean()).shift(1).fillna(False)
    l_gt_ma60 = (eq_l > eq_l.rolling(60).mean()).shift(1).fillna(False)
    smb = mkt_d["smb_ratio"]
    smb_fast = (smb > smb.rolling(20).mean()).shift(1).fillna(True)
    smb_slow = (smb > smb.rolling(60).mean()).shift(1).fillna(True)

    # Alpha spread guards on r_conc
    sp_dd8 = spread_dd_gross(r_conc, ir_d, trigger=-0.08, recover=-0.03, cut=0.40)
    sp_ret5 = spread_ret_gross(r_conc, ir_d, win=5, trigger=-0.04, recover=0.0, cut=0.30)
    g_guard = np.minimum(sp_dd8, sp_ret5)

    # Dual net beta: 1.0 when 000852>MA15 AND (smb_slow OR idx_gt_ma60), 0.25 when idx>MA15 only, 0.0 when bear
    net_dual = pd.Series(0.0, index=idx_d)
    bull_full = (s_ma15 > 0.5) & (mkt_d["idx_gt_ma60"] | smb_slow)
    net_dual[bull_full] = 1.0
    net_dual[(s_ma15 > 0.5) & (~bull_full)] = 0.25

    # Strategy 1: Pure Stock + 000852 Dual Guard (1.0x unleveraged gross)
    ps_1 = (np.minimum(net_dual, g_guard) - g_guard)
    ser_1 = eval_multi_index_hedge(r_conc, ir_d, rl_d, g_guard, ps_1, pd.Series(0.0, index=idx_d))

    # Strategy 2: Stock + 000852 Guard + Large-Cap Rotation when Small<Large & Large>MA20
    # When SMB is down and Large-cap is uptrending, add +0.5~0.8 Large-cap futures (IF) while keeping stock hedged!
    pl_rot = pd.Series(0.0, index=idx_d)
    pl_rot[(~smb_slow) & l_gt_ma20 & l_gt_ma60] = 0.80
    ser_2 = eval_multi_index_hedge(r_conc, ir_d, rl_d, g_guard, ps_1, pl_rot)

    # Strategy 3: Stock Alpha + Cross-Index Style Pair (IF vs IM) + IM Trend CTA
    # Pair: +w_pair*(r_small - r_large) if smb_fast & smb_slow, else -w_pair*(r_small - r_large) if ~smb_fast & ~smb_slow
    pair_dir = pd.Series(0.0, index=idx_d)
    pair_dir[smb_fast & smb_slow] = 1.0
    pair_dir[(~smb_fast) & (~smb_slow)] = -1.0
    # IM Trend CTA: +1 if idx > MA20 & idx > MA60, -0.5 if idx < MA20 & idx < MA60 (conservative short because of basis)
    im_cta = pd.Series(0.0, index=idx_d)
    im_cta[(s_ma15 > 0.5) & mkt_d["idx_gt_ma60"]] = 1.0
    im_cta[(s_ma15 < 0.5) & (~mkt_d["idx_gt_ma60"])] = -0.5

    for label, g_s, ps_base, pl_base, w_pair, w_cta in [
        ("S1_CONC_DUAL_GUARD", g_guard, ps_1, pd.Series(0.0, index=idx_d), 0.0, 0.0),
        ("S2_CONC_GUARD_LROT80", g_guard, ps_1, pl_rot, 0.0, 0.0),
        ("S3_CONC_GUARD_PAIR30", g_guard, ps_1 + 0.30 * pair_dir, -0.30 * pair_dir, 0.30, 0.0),
        ("S4_CONC_GUARD_PAIR40_CTA30", g_guard, ps_1 + 0.40 * pair_dir + 0.30 * im_cta, -0.40 * pair_dir, 0.40, 0.30),
        ("S5_CONC_NEUT_150_CTA50", g_guard * 1.3, -g_guard * 1.3 + 0.50 * im_cta + 0.30 * pair_dir, -0.30 * pair_dir, 0.30, 0.50),
        ("S6_CONC_130_DUAL_CTA40", g_guard * 1.3, (np.minimum(net_dual, g_guard) - g_guard) * 1.3 + 0.40 * im_cta, pl_rot * 0.5, 0.0, 0.40),
    ]:
        ser = eval_multi_index_hedge(r_conc, ir_d, rl_d, g_s, ps_base, pl_base)
        rep = report_design(label, ser)
        print(f"  {label:28s} | ann={rep['ann']*100:5.1f}% mdd={rep['mdd']*100:6.1f}% Sh={rep['sh']:4.2f} Cal={rep['cal']:4.2f} | 11-16:{rep['p1_ann']*100:4.1f}%/{rep['p1_mdd']*100:5.1f}% | 17-23:{rep['p2_ann']*100:4.1f}%/{rep['p2_mdd']*100:5.1f}% | minY={rep['min_yr']*100:+5.1f}%", flush=True)

    # Strategy 7: Futures-only dynamic beta scaling & drawdown brake (adjusts ONLY futures at 0.02% cost!)
    print("\n=== 3. Futures-Only Vol/DD Brake on S2/S4 (0.02% futures cost, zero extra stock churn) ===", flush=True)
    for bname, g_s, ps_b, pl_b in [
        ("S2", g_guard, ps_1, pl_rot),
        ("S4", g_guard, ps_1 + 0.40 * pair_dir + 0.30 * im_cta, -0.40 * pair_dir),
    ]:
        base_ser = eval_multi_index_hedge(r_conc, ir_d, rl_d, g_s, ps_b, pl_b)
        # Causal rolling vol & DD of portfolio -> dynamically adjust futures net beta (shift(1))!
        rv20 = (base_ser.rolling(20, min_periods=10).std() * np.sqrt(252)).shift(1).fillna(0.18)
        # If portfolio vol > 20%, add defensive short 000852 / cut long futures exposure (0.02% cost!)
        extra_hedge = -((rv20 - 0.18) / 0.18).clip(0.0, 0.50)
        # Also if portfolio DD <= -8%, add -0.35 short 000852 until DD >= -3%
        eq = 1.0; peak = 1.0; dd_h = 0.0; dd_arr = []
        for x in base_ser.to_numpy():
            dd_arr.append(dd_h)
            eq *= (1.0 + x)
            peak = max(peak, eq)
            dd = eq / peak - 1.0
            if dd <= -0.08:
                dd_h = -0.35
            elif dd >= -0.03:
                dd_h = 0.0
        dd_hedge = pd.Series(dd_arr, index=idx_d)
        ser_adj = eval_multi_index_hedge(r_conc, ir_d, rl_d, g_s, ps_b + extra_hedge + dd_hedge, pl_b)
        rep = report_design(f"{bname}_FUT_VD_BRAKE", ser_adj)
        print(f"  {rep['name']:28s} | ann={rep['ann']*100:5.1f}% mdd={rep['mdd']*100:6.1f}% Sh={rep['sh']:4.2f} Cal={rep['cal']:4.2f} | 11-16:{rep['p1_ann']*100:4.1f}%/{rep['p1_mdd']*100:5.1f}% | 17-23:{rep['p2_ann']*100:4.1f}%/{rep['p2_mdd']*100:5.1f}% | minY={rep['min_yr']*100:+5.1f}%", flush=True)

    print(f"\nDone in {time.time()-t0:.1f}s")


if __name__ == "__main__":
    main()
