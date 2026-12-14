#!/usr/bin/env python3
"""
Champion Portable Alpha Strategy Runner (Target: Ann > 40%, MDD < 20%)
=====================================================================
Canonical Dataset: data/pivots_2020_clean.pkl (Tushare qfq + EM F10 dynamic shares)
Cross-Asset Data : data/research_assets.pkl (Gold 518880, Nasdaq 513100, SP500 513500, 5Y Bond 511010, MMF 511880)

Architecture (all parameters frozen strictly on Design Set <= 2023-06-30):
  1) A-Share Equity Alpha Base (B):
     - 35% F0_0110      (amihud_60 + drop top20% max40, size 0.01~0.10, N=15, R=60, 3 cohorts)
     - 25% F0_0212      (amihud_60 + drop top20% max40, size 0.02~0.12, N=15, R=60, 3 cohorts)
     - 25% C2_hl_tstd   (0.6*illiq_hl_20 + 0.4*turn_std_20 + nomax40, 0.02~0.12, N=15, R=60, ind<=3)
     - 15% F0_R20_buf35 (amihud_60 + nomax40, size 0.02~0.12, N=15, R=20, hold_buf=35, ind<=3)
  2) Dynamic Hedge + Large-Cap Style Rotation (LROT80):
     - Dual Net Beta: 1.0 if 000852>MA15(±2%) & (000852>MA60 | SMB>MA60); 0.25 if >MA15 only; 0.0 else
     - Microcap Spread Guard: min(SPDD_8_3_c40, SPRET_w5_4_c30)
     - LROT80: +0.80 IF (000300) long when SMB<MA60 & large_cap>MA20 & MA60
  3) Uncorrelated Cross-Asset Risk-Parity Trend (GLOB18 / Capped):
     - Multi-MA(10,20,60,120) trend x inverse-vol weight across {518880, 513100, 513500, 511010}
     - Excess return above 511880 financing rate, rebalanced every 5 trading days
  4) Causal Overlay Vol/DD Control (VT18):
     - 20d realized vol target 18% + DD -9%/-3% brake adjusting only low-cost futures/ETF overlay
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from research.f1_lab import Data, _select_picks, board_of, ma_scale, stats, slice_stats
from research.step1_factor_scan import build_all_factors, cs_rank, DESIGN_END
from research.step2_alpha_architecture import load_industry_dict, run_buffered_cohorts
from research.step3_regime_and_hedge import build_causal_market_signals
from research.step4_breakthrough_search import eval_multi_index_hedge
from research.f1_v3_hedge_guard import spread_dd_gross, spread_ret_gross
from research.goal_r5_sharpe2_optimization import build_rp_cross_asset_excess
from research.goal_r6_final_oos_verify import apply_overlay_weekly_check, full_pack

ETF_START = "2014-01-02"


def main():
    D = Data()
    asof = str(D.dates.max().date())
    assets = pd.read_pickle(ROOT / "data/research_assets.pkl")
    ind_map = load_industry_dict()
    facs = build_all_factors(D)
    mkt = build_causal_market_signals(D)

    r_hl20 = cs_rank(facs["illiq_hl_20"])
    r_tstd = cs_rank(facs["turn_std_20"])
    g_nomax = facs["nomax_40"].rank(axis=1, pct=True) >= 0.20

    r_0110, _ = run_buffered_cohorts(D, offsets=(0, 20, 40), fac_df=facs["amihud_60"], gate_mask_df=g_nomax, n=15, k_hold=15, rebal=60, size=(0.01, 0.10), cost=0.005, star_cap=5, st_filter=True, tradable=True, end_date=None)
    r_0212, _ = run_buffered_cohorts(D, offsets=(0, 20, 40), fac_df=facs["amihud_60"], gate_mask_df=g_nomax, n=15, k_hold=15, rebal=60, size=(0.02, 0.12), cost=0.005, star_cap=5, st_filter=True, tradable=True, end_date=None)
    r_c2, _ = run_buffered_cohorts(D, offsets=(0, 20, 40), fac_df=0.60 * r_hl20 + 0.40 * r_tstd, gate_mask_df=g_nomax, n=15, k_hold=15, rebal=60, size=(0.02, 0.12), cost=0.005, star_cap=5, ind_cap=3, ind_map=ind_map, st_filter=True, tradable=True, end_date=None)
    r_r20, _ = run_buffered_cohorts(D, offsets=(0, 7, 14), fac_df=facs["amihud_60"], gate_mask_df=g_nomax, n=15, k_hold=35, rebal=20, size=(0.02, 0.12), cost=0.005, star_cap=5, ind_cap=3, ind_map=ind_map, st_filter=True, tradable=True, end_date=None)

    r_stk_B = (0.35 * r_0110 + 0.25 * r_0212 + 0.25 * r_c2 + 0.15 * r_r20).loc[ETF_START:]
    idx_d = r_stk_B.index
    ir_d = D.idx_ret.reindex(idx_d).fillna(0.0)
    rl_d = mkt["r_large"].reindex(idx_d).fillna(0.0)
    mkt_d = mkt.reindex(idx_d)

    smb = mkt_d["smb_ratio"]
    smb_slow = (smb > smb.rolling(60).mean()).shift(1).fillna(True)
    eq_l = (1.0 + rl_d).cumprod()
    l_gt_ma20 = (eq_l > eq_l.rolling(20).mean()).shift(1).fillna(False)
    l_gt_ma60 = (eq_l > eq_l.rolling(60).mean()).shift(1).fillna(False)

    s15_0 = ma_scale(r_stk_B, D.idx, ma=15, cut=0.0, hyst=0.020)
    sp_dd8 = spread_dd_gross(r_stk_B, ir_d, trigger=-0.08, recover=-0.03, cut=0.40)
    sp_ret5 = spread_ret_gross(r_stk_B, ir_d, win=5, trigger=-0.04, recover=0.0, cut=0.30)
    g_guard = np.minimum(sp_dd8, sp_ret5)

    net_dual = pd.Series(0.0, index=idx_d)
    bull_full = (s15_0 > 0.5) & (mkt_d["idx_gt_ma60"] | smb_slow)
    net_dual[bull_full] = 1.0
    net_dual[(s15_0 > 0.5) & (~bull_full)] = 0.25
    ps_dual = np.minimum(net_dual, g_guard) - g_guard
    pl_80 = pd.Series(np.where((~smb_slow) & l_gt_ma20 & l_gt_ma60, 0.80, 0.0), index=idx_d)

    eq_lrot = eval_multi_index_hedge(r_stk_B, ir_d, rl_d, g_guard, ps_dual, pl_80, stock_cost=0.008)
    _, ca_glob_18 = build_rp_cross_asset_excess(assets["etfs"], D.dates, target_vol=0.18)
    cg18 = ca_glob_18.reindex(idx_d).fillna(0.0)

    champ_daily, log_d = apply_overlay_weekly_check(eq_lrot, cg18, ir_d, vol_target=0.18, step_days=1)
    champ_wk5, log_w = apply_overlay_weekly_check(eq_lrot, cg18, ir_d, vol_target=0.18, step_days=5)

    rep_d = full_pack("CHAMPION_DAILY_VT18", champ_daily, asof)
    rep_w = full_pack("CHAMPION_WK5_VT18", champ_wk5, asof)

    # Latest signals as of `asof`
    last_dt = idx_d[-1]
    latest_state = {
        "asof": asof,
        "stock_gross_exposure": round(float(g_guard.iloc[-1]), 3),
        "im_000852_futures_pos": round(float(ps_dual.iloc[-1] - log_d["extra_short_im"].iloc[-1]), 3),
        "if_000300_lrot_pos": round(float(pl_80.iloc[-1]), 3),
        "ca_overlay_scalar": round(float(log_d["m_ca"].iloc[-1]), 3),
    }

    # Save daily equity & summary
    out_df = pd.DataFrame({
        "eq_lrot": eq_lrot,
        "ca_glob18": cg18,
        "champ_daily": champ_daily,
        "champ_wk5": champ_wk5,
        "nav_daily": (1.0 + champ_daily).cumprod(),
        "nav_wk5": (1.0 + champ_wk5).cumprod(),
    })
    out_df.to_csv(ROOT / "results" / f"champion_portable_alpha_daily_{asof.replace('-', '')}.csv")
    (ROOT / "results" / f"champion_portable_alpha_{asof.replace('-', '')}.json").write_text(
        json.dumps({"asof": asof, "latest_state": latest_state, "daily_vt18": rep_d, "weekly_vt18": rep_w}, indent=2)
    )

    print("CHAMPION_DAILY_VT18:", {k: rep_d[k] for k in ("full", "design", "oos_2307", "p22_26")})
    print("CHAMPION_WK5_VT18:  ", {k: rep_w[k] for k in ("full", "design", "oos_2307", "p22_26")})
    print("Latest state as of", asof, ":", latest_state)


if __name__ == "__main__":
    main()
