#!/usr/bin/env python3
"""
Goal Round 3: A-Share Microcap Alpha + Cross-Asset ETF Trend (Strict Design Set)
================================================================================
Uses ONLY clean, zero-roll-gap, zero-survivorship-bias assets:
  1) A-Share Equity Alpha Leg (from pivots_2020_clean.pkl, Tushare + EM F10 shares):
     - F0_0110: amihud_60 + drop top20% max40, size 0.01~0.10, N=15, R=60
     - F0_0212: amihud_60 + drop top20% max40, size 0.02~0.12, N=15, R=60
     - F0_R20_buf35: amihud_60 + nomax, size 0.02~0.12, N=15, R=20, buffer=35
  2) Cross-Asset Uncorrelated ETFs (from data/research_assets.pkl, 0.05% ETF cost):
     - sh518880 (Gold ETF), sh513100 (Nasdaq-100 ETF), sh511010 (5Y Treasury ETF),
       sh510880 (Dividend ETF), sh510300 (CSI300), sz159915 (ChiNext), sh511880 (Money Market)
  3) A-Share Index Futures Hedge / CTA (000852 / 000300, 0.02% cost + 5%/yr short IM basis)

Evaluated strictly on Design Set (2014-01-02 ~ 2023-06-30) and Full Design (2011-09-27 ~ 2023-06-30).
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
from research.step1_factor_scan import build_all_factors, DESIGN_END
from research.step2_alpha_architecture import load_industry_dict, run_buffered_cohorts
from research.f1_v3_hedge_guard import eval_hedge_with_gross, spread_dd_gross, spread_ret_gross

ETF_START = "2014-01-02"


def build_etf_trend_sleeves(etfs: dict[str, pd.Series], dates: pd.DatetimeIndex, cost: float = 0.0005):
    """
    Strictly causal (t-1) Cross-Asset ETF sleeves (no lookahead, 0.05% one-way ETF cost):
      - Cash fallback: sh511880 Money Market ETF (~2.5%/yr) when risk-off
      - ETF_TREND_4: Equal-vol-weighted trend across {Gold 518880, Nasdaq 513100, Dividend 510880, ChiNext 159915};
                     each asset is 100% in when price > MA60 & mom20 > 0, else rotated into 5Y Treasury 511010 / Cash!
      - ETF_TOP2_MOM: Cross-sectional momentum (top 2 of {518880, 513100, 510880, 159915, 510300, 511010} by 60d Sharpe),
                      with absolute trend filter (> MA60, else 511010/511880). Rebalanced every 10 days.
      - ETF_RP_TREND: Risk-parity across {518880, 513100, 511010, 510880} with MA20/MA60 trend filter.
    """
    syms = ["sh518880", "sh513100", "sh511010", "sh510880", "sh510300", "sz159915", "sh511880"]
    px_df = pd.DataFrame({s: etfs[s].reindex(dates).ffill() for s in syms})
    ret_df = px_df.pct_change().fillna(0.0)
    r_cash = ret_df["sh511880"]
    r_bond = ret_df["sh511010"]

    # 1. Individual Trend (price > MA(20,60) average -> asset, else cash/bond)
    indiv = {}
    for s in ["sh518880", "sh513100", "sh511010", "sh510880", "sz159915"]:
        p = px_df[s]
        sig20 = (p > p.rolling(20).mean()).astype(float)
        sig60 = (p > p.rolling(60).mean()).astype(float)
        w = (0.5 * sig20 + 0.5 * sig60).shift(1).fillna(0.0)
        turn = w.diff().abs().fillna(0.0)
        r_s = w * ret_df[s] + (1.0 - w) * r_cash - turn * cost
        indiv[f"TREND_{s}"] = r_s

    # 2. Cross-Asset Top-K Momentum + Trend (rebalanced every 10 trading days, strictly t-1)
    risky = ["sh518880", "sh513100", "sh510880", "sz159915", "sh510300", "sh511010"]
    mom60 = px_df[risky] / px_df[risky].shift(60) - 1.0
    mom20 = px_df[risky] / px_df[risky].shift(20) - 1.0
    vol60 = (ret_df[risky].rolling(60).std() * np.sqrt(252)).replace(0, np.nan)
    score = (0.5 * mom60 + 0.5 * mom20) / vol60
    gt_ma60 = px_df[risky] > px_df[risky].rolling(60).mean()

    w_top2 = pd.DataFrame(0.0, index=dates, columns=risky + ["sh511880"])
    cur_w = pd.Series(0.0, index=risky + ["sh511880"])
    cur_w["sh511880"] = 1.0
    start_i = 100
    for i in range(start_i, len(dates)):
        if (i - start_i) % 10 == 0:
            # Signal at i-1
            sc = score.iloc[i - 1].dropna()
            ok = gt_ma60.iloc[i - 1]
            sc = sc[ok.reindex(sc.index).fillna(False)]
            new_w = pd.Series(0.0, index=risky + ["sh511880"])
            if len(sc) >= 2:
                picks = sc.nlargest(2).index
                new_w[picks] = 0.50
            elif len(sc) == 1:
                new_w[sc.index[0]] = 0.50
                new_w["sh511010"] = 0.50
            else:
                new_w["sh511010"] = 0.50
                new_w["sh511880"] = 0.50
            cur_w = new_w
        w_top2.iloc[i] = cur_w

    turn_top2 = w_top2.diff().abs().sum(axis=1).fillna(0.0) * 0.5
    r_top2 = (w_top2 * ret_df[risky + ["sh511880"]]).sum(axis=1) - turn_top2 * 2 * cost

    # 3. Risk-Parity + Trend across Gold / Nasdaq / 5Y Treasury / Dividend (rebalanced every 10 days)
    rp_assets = ["sh518880", "sh513100", "sh511010", "sh510880"]
    w_rp = pd.DataFrame(0.0, index=dates, columns=rp_assets + ["sh511880"])
    cur_rp = pd.Series(0.0, index=rp_assets + ["sh511880"])
    cur_rp["sh511880"] = 1.0
    for i in range(start_i, len(dates)):
        if (i - start_i) % 10 == 0:
            rv = (ret_df[rp_assets].iloc[max(0, i - 21):i].std() * np.sqrt(252)).replace(0, np.nan)
            inv_v = (1.0 / rv).fillna(0.0)
            if inv_v.sum() > 0:
                inv_v /= inv_v.sum()
            # Apply trend scaling (1.0 if > MA20 & MA60, 0.5 if one, 0.0 if none)
            sig = 0.5 * (px_df[rp_assets].iloc[i - 1] > px_df[rp_assets].iloc[max(0, i - 20):i].mean()) + \
                  0.5 * (px_df[rp_assets].iloc[i - 1] > px_df[rp_assets].iloc[max(0, i - 60):i].mean())
            alloc = inv_v * sig
            cash_w = max(0.0, 1.0 - alloc.sum())
            new_rp = pd.Series(0.0, index=rp_assets + ["sh511880"])
            new_rp[rp_assets] = alloc
            new_rp["sh511880"] = cash_w
            cur_rp = new_rp
        w_rp.iloc[i] = cur_rp
    turn_rp = w_rp.diff().abs().sum(axis=1).fillna(0.0) * 0.5
    r_rp = (w_rp * ret_df[rp_assets + ["sh511880"]]).sum(axis=1) - turn_rp * 2 * cost

    # 4. Leveraged/Vol-Targeted Global Momentum (Gold + Nasdaq + Treasury, 1.5x cap via futures/margin)
    # Using pure vol-targeted Trend of Gold + Nasdaq + 10Y/5Y Treasury (cost 0.05%)
    r_gn_trend = 0.5 * indiv["TREND_sh518880"] + 0.5 * indiv["TREND_sh513100"]

    return {
        **indiv,
        "ETF_TOP2_MOM": r_top2,
        "ETF_RP_TREND": r_rp,
        "ETF_GOLD_NAS_TREND": r_gn_trend,
        "ETF_BUYHOLD_GNB": (ret_df["sh518880"] + ret_df["sh513100"] + ret_df["sh511010"]) / 3.0,
    }


def main():
    t0 = time.time()
    D = Data()
    assets = pd.read_pickle(ROOT / "data/research_assets.pkl")
    ind_map = load_industry_dict()
    facs = build_all_factors(D)
    g_nomax = facs["nomax_40"].rank(axis=1, pct=True) >= 0.20

    # A-Share Microcap Alpha Leg (strictly Design <= 2023-06-30)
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
    r_stk = (0.5 * r_0110 + 0.5 * r_0212).loc[ETF_START:DESIGN_END]
    ir = D.idx_ret.reindex(r_stk.index).fillna(0.0)

    s15 = ma_scale(r_stk, D.idx, ma=15, cut=0.20, hyst=0.020)
    s15_0 = ma_scale(r_stk, D.idx, ma=15, cut=0.00, hyst=0.020)
    gs_sp5 = spread_ret_gross(r_stk, ir, win=5, trigger=-0.05, recover=0.0, cut=0.30)
    gs_dd8 = spread_dd_gross(r_stk, ir, trigger=-0.08, recover=-0.03, cut=0.40)

    r_eq_sp5, _, _ = eval_hedge_with_gross(r_stk, s15, gs_sp5, ir, stock_cost=0.008)
    r_eq_neut, _, _ = eval_hedge_with_gross(r_stk, pd.Series(0.0, index=r_stk.index), np.minimum(gs_sp5, gs_dd8), ir, stock_cost=0.008)
    r_eq_guard, _, _ = eval_hedge_with_gross(r_stk, s15_0, np.minimum(gs_sp5, gs_dd8), ir, stock_cost=0.008)

    # Cross-Asset ETF Sleeves (Design 2014-01-02 ~ 2023-06-30)
    etf_sleeves = build_etf_trend_sleeves(assets["etfs"], D.dates, cost=0.0005)

    print("=== 1. Individual Sleeves on Design Set (2014-01-02 ~ 2023-06-30) ===", flush=True)
    for nm, ser in [("EQ_F0_SP5", r_eq_sp5), ("EQ_GUARD", r_eq_guard), ("EQ_NEUT", r_eq_neut)] + list(etf_sleeves.items()):
        s = ser.loc[ETF_START:DESIGN_END]
        st = stats(s)
        corr = float(s.corr(r_eq_sp5))
        corr_n = float(s.corr(r_eq_neut))
        print(f"  {nm:20s} | ann={st['ann']*100:5.1f}% mdd={st['mdd']*100:6.1f}% Sh={st['sharpe']:4.2f} Cal={st['calmar']:4.2f} | corr_sp5={corr:+.2f} corr_neut={corr_n:+.2f}", flush=True)

    # Test Unleveraged (w_sum = 1.0) AND Portable Alpha (1.0x EQ + w_etf ETF/Futures Overlay)
    print("\n=== 2. Combined Portfolios on Design Set (2014-01-02 ~ 2023-06-30) ===", flush=True)
    r_top2 = etf_sleeves["ETF_TOP2_MOM"].loc[ETF_START:DESIGN_END]
    r_gn = etf_sleeves["ETF_GOLD_NAS_TREND"].loc[ETF_START:DESIGN_END]
    r_rp = etf_sleeves["ETF_RP_TREND"].loc[ETF_START:DESIGN_END]
    r_cash = etf_sleeves["TREND_sh511010"].loc[ETF_START:DESIGN_END]

    combos = [
        # Unleveraged (capital = 100%)
        ("U1_60EQSP5_40TOP2", 0.60 * r_eq_sp5 + 0.40 * r_top2),
        ("U2_70EQSP5_30TOP2", 0.70 * r_eq_sp5 + 0.30 * r_top2),
        ("U3_70EQSP5_30GN", 0.70 * r_eq_sp5 + 0.30 * r_gn),
        ("U4_65EQGRD_35TOP2", 0.65 * r_eq_guard + 0.35 * r_top2),
        # Portable Alpha (1.0x Hedged Equity + 0.5x~1.0x Uncorrelated Cross-Asset Trend, or 1.2x~1.5x Scaled Combo)
        ("P1_100EQSP5_50TOP2", 1.00 * r_eq_sp5 + 0.50 * r_top2),
        ("P2_100EQSP5_80TOP2", 1.00 * r_eq_sp5 + 0.80 * r_top2),
        ("P3_100EQSP5_100GN", 1.00 * r_eq_sp5 + 1.00 * r_gn),
        ("P4_100EQGRD_80TOP2", 1.00 * r_eq_guard + 0.80 * r_top2),
        ("P5_100EQGRD_100GN", 1.00 * r_eq_guard + 1.00 * r_gn),
        ("P6_140_U2", 1.40 * (0.70 * r_eq_sp5 + 0.30 * r_top2)),
        ("P7_160_U1", 1.60 * (0.60 * r_eq_sp5 + 0.40 * r_top2)),
        ("P8_180_U4", 1.80 * (0.65 * r_eq_guard + 0.35 * r_top2)),
    ]
    for nm, ser in combos:
        st = stats(ser)
        p1 = slice_stats(ser, ETF_START, "2017-12-31")
        p2 = slice_stats(ser, "2018-01-01", DESIGN_END)
        yrs = [float((1 + ser[ser.index.year == y]).cumprod().iloc[-1] - 1) for y in range(2014, 2024) if len(ser[ser.index.year == y]) > 10]
        print(f"  {nm:22s} | ann={st['ann']*100:5.1f}% mdd={st['mdd']*100:6.1f}% Sh={st['sharpe']:4.2f} Cal={st['calmar']:4.2f} | "
              f"14-17:{p1['ann']*100:4.1f}%/{p1['mdd']*100:5.1f}% | 18-23:{p2['ann']*100:4.1f}%/{p2['mdd']*100:5.1f}% | minY={min(yrs)*100:+5.1f}%", flush=True)

    print(f"\nDone in {time.time()-t0:.1f}s")


if __name__ == "__main__":
    main()
