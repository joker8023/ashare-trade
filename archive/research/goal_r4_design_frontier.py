#!/usr/bin/env python3
"""
Goal Round 4: Clean Multi-Sleeve Equity + Cross-Asset Frontier (Strict Design Set)
==================================================================================
Strictly evaluates on Design Set (<= 2023-06-30) only!
Fixes financing & cost accounting explicitly:
  - Stock trades: 0.8% one-way (0.5% inside cohort rebalance + 0.8% on gross exposure changes)
  - Equity futures (IM/IF): 0.02% one-way + 5%/yr short IM basis
  - ETF trades: 0.05% one-way; if total ETF + Stock gross > 1.0, excess capital pays sh511880 financing rate!
  - Treasury Bond Futures (TF proxy via sh511010): excess return = (r_511010 - r_511880) * lev - |Δlev| * 0.0002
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
from research.step1_factor_scan import build_all_factors, DESIGN_END, COMMON_START
from research.step2_alpha_architecture import load_industry_dict, run_buffered_cohorts
from research.step3_regime_and_hedge import build_causal_market_signals
from research.step4_breakthrough_search import eval_multi_index_hedge
from research.f1_v3_hedge_guard import eval_hedge_with_gross, spread_dd_gross, spread_ret_gross

ETF_START = "2014-01-02"


def build_clean_cross_asset_cta(etfs: dict[str, pd.Series], dates: pd.DatetimeIndex):
    """
    Build strictly causal (t-1) Cross-Asset Trend & Bond sleeves with explicit financing:
      1) Global/A-Share ETF Trend Portfolio (Gold 518880, Nasdaq 513100, SP500 513500, Dividend 510880, CSI300 510300, ChiNext 159915)
         - Volatility-normalized trend weights (long-only ETFs or futures-equivalent excess return above sh511880!)
      2) 5Y Treasury Trend/Carry (excess above sh511880)
      3) Combined Cross-Asset CTA (excess return stream, zero net capital needed when funded via futures margin, or 100% funded via cash!)
    """
    syms = ["sh518880", "sh513100", "sh513500", "sh510880", "sh510300", "sz159915", "sh511010", "sh511880"]
    px = pd.DataFrame({s: etfs[s].reindex(dates).ffill() for s in syms})
    ret = px.pct_change().fillna(0.0)
    r_cash = ret["sh511880"]

    # Bond TF futures excess return proxy (long when > MA20/MA60, short -0.5 when < MA20 & < MA60)
    p_b = px["sh511010"]
    sig_b = np.where((p_b > p_b.rolling(20).mean()) & (p_b > p_b.rolling(60).mean()), 1.0,
                     np.where((p_b > p_b.rolling(20).mean()) | (p_b > p_b.rolling(60).mean()), 0.5, -0.5))
    w_b = pd.Series(sig_b, index=dates).shift(1).fillna(0.0)
    turn_b = w_b.diff().abs().fillna(0.0)
    # Excess return of 5Y treasury over financing rate (r_cash)
    r_bond_ex = w_b * (ret["sh511010"] - r_cash) - turn_b * 0.0002

    # Global & A-Share ETF Trend (excess over r_cash if financed, or total return if cash-funded)
    risky = ["sh518880", "sh513100", "sh513500", "sh510880", "sh510300", "sz159915"]
    # Multi-horizon trend signal (MA10, MA20, MA60, MA120 average) strictly shifted t-1
    sigs = []
    for w in (10, 20, 60, 120):
        sigs.append((px[risky] > px[risky].rolling(w).mean()).astype(float))
    trend_score = (sum(sigs) / 4.0).shift(1).fillna(0.0)
    # Inverse vol scaling (target 12% ann vol per asset, capped at 1.5x)
    rv20 = (ret[risky].rolling(20).std() * np.sqrt(252)).shift(1).replace(0, np.nan)
    vol_w = (0.12 / rv20).clip(0.2, 1.5).fillna(0.6)
    raw_w = (trend_score * vol_w) / len(risky)  # average weight per asset

    turn_r = raw_w.diff().abs().sum(axis=1).fillna(0.0)
    # Excess return over cash financing (for portable alpha / margin overlay)
    r_risky_ex = (raw_w * ret[risky].sub(r_cash, axis=0)).sum(axis=1) - turn_r * 0.0005
    # Funded return (if allocated from 100% cash pool, remainder earns r_cash)
    w_sum = raw_w.sum(axis=1).clip(0.0, 1.5)
    r_risky_funded = (raw_w * ret[risky]).sum(axis=1) + (1.0 - w_sum) * r_cash - turn_r * 0.0005

    # Pure Global (Gold + Nasdaq + SP500 + Bond) uncorrelated to A-share!
    glob = ["sh518880", "sh513100", "sh513500"]
    raw_wg = (trend_score[glob] * vol_w[glob]) / len(glob)
    turn_g = raw_wg.diff().abs().sum(axis=1).fillna(0.0)
    r_glob_ex = (raw_wg * ret[glob].sub(r_cash, axis=0)).sum(axis=1) - turn_g * 0.0005
    r_glob_funded = (raw_wg * ret[glob]).sum(axis=1) + (1.0 - raw_wg.sum(axis=1)) * r_cash - turn_g * 0.0005

    return {
        "r_cash": r_cash,
        "r_bond_ex": r_bond_ex,
        "r_risky_ex": r_risky_ex,
        "r_risky_funded": r_risky_funded,
        "r_glob_ex": r_glob_ex,
        "r_glob_funded": r_glob_funded,
        "w_risky_sum": w_sum,
        "w_glob_sum": raw_wg.sum(axis=1),
    }


def main():
    t0 = time.time()
    D = Data()
    assets = pd.read_pickle(ROOT / "data/research_assets.pkl")
    ind_map = load_industry_dict()
    facs = build_all_factors(D)
    mkt = build_causal_market_signals(D)
    g_nomax = facs["nomax_40"].rank(axis=1, pct=True) >= 0.20

    # Pure Amihud60+Nomax 3-Sleeve Ensemble (0110 + 0212 + R20_buf35 — NO decaying C7!)
    r_0110, _ = run_buffered_cohorts(
        D, offsets=(0, 20, 40), fac_df=facs["amihud_60"], gate_mask_df=g_nomax,
        n=15, k_hold=15, rebal=60, size=(0.01, 0.10), min_adv=5e6, cost=0.005,
        star_cap=5, ind_cap=None, st_filter=True, tradable=True, end_date=DESIGN_END,
    )
    r_0212, _ = run_buffered_cohorts(
        D, offsets=(0, 20, 40), fac_df=facs["amihud_60"], gate_mask_df=g_nomax,
        n=15, k_hold=15, rebal=60, size=(0.02, 0.12), min_adv=5e6, cost=0.005,
        star_cap=5, ind_cap=None, st_filter=True, tradable=True, end_date=DESIGN_END,
    )
    r_r20, _ = run_buffered_cohorts(
        D, offsets=(0, 7, 14), fac_df=facs["amihud_60"], gate_mask_df=g_nomax,
        n=15, k_hold=35, rebal=20, size=(0.02, 0.12), min_adv=5e6, cost=0.005,
        star_cap=5, ind_cap=3, ind_map=ind_map, st_filter=True, tradable=True, end_date=DESIGN_END,
    )

    r_stk = (0.40 * r_0110 + 0.40 * r_0212 + 0.20 * r_r20).loc[COMMON_START:DESIGN_END]
    idx_d = r_stk.index
    ir_d = D.idx_ret.reindex(idx_d).fillna(0.0)
    rl_d = mkt["r_large"].reindex(idx_d).fillna(0.0)
    mkt_d = mkt.reindex(idx_d)

    # Equity Hedge Variants on r_stk
    s15 = ma_scale(r_stk, D.idx, ma=15, cut=0.20, hyst=0.020)
    s15_0 = ma_scale(r_stk, D.idx, ma=15, cut=0.00, hyst=0.020)
    gs_sp5 = spread_ret_gross(r_stk, ir_d, win=5, trigger=-0.05, recover=0.0, cut=0.30)
    gs_dd8 = spread_dd_gross(r_stk, ir_d, trigger=-0.08, recover=-0.03, cut=0.40)
    g_guard = np.minimum(gs_dd8, spread_ret_gross(r_stk, ir_d, win=5, trigger=-0.04, recover=0.0, cut=0.30))

    smb = mkt_d["smb_ratio"]
    smb_slow = (smb > smb.rolling(60).mean()).shift(1).fillna(True)
    eq_l = (1.0 + rl_d).cumprod()
    l_gt_ma20 = (eq_l > eq_l.rolling(20).mean()).shift(1).fillna(False)
    l_gt_ma60 = (eq_l > eq_l.rolling(60).mean()).shift(1).fillna(False)

    net_dual = pd.Series(0.0, index=idx_d)
    bull_full = (s15_0 > 0.5) & (mkt_d["idx_gt_ma60"] | smb_slow)
    net_dual[bull_full] = 1.0
    net_dual[(s15_0 > 0.5) & (~bull_full)] = 0.25
    ps_dual = np.minimum(net_dual, g_guard) - g_guard
    pl_80 = pd.Series(np.where((~smb_slow) & l_gt_ma20 & l_gt_ma60, 0.80, 0.0), index=idx_d)

    eq_sp5, _, _ = eval_hedge_with_gross(r_stk, s15, gs_sp5, ir_d, stock_cost=0.008)
    eq_dual = eval_multi_index_hedge(r_stk, ir_d, rl_d, g_guard, ps_dual, pd.Series(0.0, index=idx_d), stock_cost=0.008)
    eq_lrot = eval_multi_index_hedge(r_stk, ir_d, rl_d, g_guard, ps_dual, pl_80, stock_cost=0.008)
    eq_neut, _, _ = eval_hedge_with_gross(r_stk, pd.Series(0.0, index=idx_d), g_guard, ir_d, stock_cost=0.008)

    # Cross-Asset sleeves
    ca = build_clean_cross_asset_cta(assets["etfs"], D.dates)

    print("=== 1. Equity + Cross-Asset Sleeves (2014-01-02 ~ 2023-06-30 Design) ===", flush=True)
    for nm, ser in [
        ("EQ_SP5", eq_sp5), ("EQ_DUAL", eq_dual), ("EQ_LROT80", eq_lrot), ("EQ_NEUT", eq_neut),
        ("CA_RISKY_FUNDED", ca["r_risky_funded"]), ("CA_GLOB_FUNDED", ca["r_glob_funded"]),
        ("CA_GLOB_EX", ca["r_glob_ex"]), ("CA_BOND_EX_4X", 4.0 * ca["r_bond_ex"]),
    ]:
        s = ser.loc[ETF_START:DESIGN_END]
        st = stats(s)
        print(f"  {nm:18s} | ann={st['ann']*100:5.1f}% mdd={st['mdd']*100:6.1f}% Sh={st['sharpe']:4.2f} Cal={st['calmar']:4.2f} | corr_dual={s.corr(eq_dual.loc[ETF_START:DESIGN_END]):+.2f}", flush=True)

    # Now test combinations in 2014-01-02 ~ 2023-06-30 Design Set
    print("\n=== 2. Multi-Asset Portfolio Frontier (2014-01-02 ~ 2023-06-30 Design) ===", flush=True)
    ed = eq_dual.loc[ETF_START:DESIGN_END]
    el = eq_lrot.loc[ETF_START:DESIGN_END]
    es = eq_sp5.loc[ETF_START:DESIGN_END]
    en = eq_neut.loc[ETF_START:DESIGN_END]
    cg = ca["r_glob_ex"].loc[ETF_START:DESIGN_END]
    cr = ca["r_risky_ex"].loc[ETF_START:DESIGN_END]
    cb = ca["r_bond_ex"].loc[ETF_START:DESIGN_END]
    cg_f = ca["r_glob_funded"].loc[ETF_START:DESIGN_END]

    # Note: ed/el/es have average gross stock weight ~0.85; idle cash can earn r_cash, or we stack excess returns cg/cb!
    # Also test exact Portable Alpha: 1.0x EQ + k_glob * cg + k_bond * cb (using futures/margin)
    cands = [
        # Unleveraged (sum w = 1.0)
        ("U_65LROT_35GLOB", 0.65 * el + 0.35 * cg_f),
        ("U_75DUAL_25GLOB", 0.75 * ed + 0.25 * cg_f),
        # Portable Alpha (1.0x EQ + Cross-Asset Excess Overlay, zero extra stock churn)
        ("PA1_DUAL_100GLOB_300B", ed + 1.0 * cg + 3.0 * cb),
        ("PA2_DUAL_150GLOB_400B", ed + 1.5 * cg + 4.0 * cb),
        ("PA3_LROT_100GLOB_300B", el + 1.0 * cg + 3.0 * cb),
        ("PA4_LROT_150GLOB_400B", el + 1.5 * cg + 4.0 * cb),
        ("PA5_SP5_100GLOB_300B", es + 1.0 * cg + 3.0 * cb),
        ("PA6_SP5_150GLOB_400B", es + 1.5 * cg + 4.0 * cb),
        ("PA7_120DUAL_150GLOB_400B", 1.2 * ed + 1.5 * cg + 4.0 * cb),
        ("PA8_120LROT_120GLOB_300B", 1.2 * el + 1.2 * cg + 3.0 * cb),
        ("PA9_130DUAL_150RISK_400B", 1.3 * ed + 1.5 * cr + 4.0 * cb),
        ("PA10_150NEUT_150GLOB_400B", 1.5 * en + 1.5 * cg + 4.0 * cb),
        ("PA11_200NEUT_150GLOB_400B", 2.0 * en + 1.5 * cg + 4.0 * cb),
    ]
    for nm, ser in cands:
        st = stats(ser)
        p1 = slice_stats(ser, ETF_START, "2017-12-31")
        p2 = slice_stats(ser, "2018-01-01", DESIGN_END)
        yrs = [float((1 + ser[ser.index.year == y]).cumprod().iloc[-1] - 1) for y in range(2014, 2024) if len(ser[ser.index.year == y]) > 10]
        print(f"  {nm:26s} | ann={st['ann']*100:5.1f}% mdd={st['mdd']*100:6.1f}% Sh={st['sharpe']:4.2f} Cal={st['calmar']:4.2f} | "
              f"14-17:{p1['ann']*100:4.1f}%/{p1['mdd']*100:5.1f}% | 18-23:{p2['ann']*100:4.1f}%/{p2['mdd']*100:5.1f}% | minY={min(yrs)*100:+5.1f}%", flush=True)

    print(f"\nDone in {time.time()-t0:.1f}s")


if __name__ == "__main__":
    main()
