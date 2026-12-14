#!/usr/bin/env python3
"""
Goal Round 6: Strict One-Shot OOS & Stress Verification of Locked Champion
==========================================================================
Locked purely from Design Set (2014-01-02 ~ 2023-06-30) in Round 5:
  - Equity Alpha Base (B):
      35% F0_0110 (amihud_60 + nomax40, 0.01~0.10, N=15, R=60)
      25% F0_0212 (amihud_60 + nomax40, 0.02~0.12, N=15, R=60)
      25% C2_hl_tstd (0.6*illiq_hl_20 + 0.4*turn_std_20 + nomax40, 0.02~0.12, N=15, R=60, ind<=3)
      15% F0_R20_buf35 (amihud_60 + nomax40, 0.02~0.12, N=15, R=20, k_hold=35, ind<=3)
  - Equity Hedge & Style Rotation (LROT80):
      Dual Net Beta: 1.0 if 000852 > MA15(±2%) AND (000852 > MA60 OR smb_ratio > MA60);
                     0.25 if 000852 > MA15(±2%) only; 0.0 otherwise (short IM 000852 futures, 5%/yr basis)
      Gross Guard: min(SPDD_8_3_c40, SPRET_w5_4_c30)
      Style Rotation: +0.80 IF (000300) long when smb_ratio < MA60 & top300 > MA20 & MA60
  - Cross-Asset Uncorrelated Risk-Parity Trend (GLOB18 / GLOB14 / ALL18):
      Inverse-vol trend across {Gold 518880, Nasdaq 513100, SP500 513500, 5Y Treasury 511010}
      (excess over sh511880 financing rate, rebalanced every 5 days, 0.03% cost)
  - Overlay Vol/DD Control (VT18):
      Causal 20d vol target 18% + DD -9%/-3% brake on CA scalar & extra IM defensive hedge ONLY
      (zero extra stock churn). Also checks weekly (5-day) VT18 execution & margin financing stress!

Evaluated ONCE on:
  - Full (2014-01-02 ~ 2026-12-09)
  - Design (2014-01-02 ~ 2023-06-30)
  - Strict OOS (2023-07-01 ~ 2026-12-09)
  - Sub-periods (2014-17, 2018-23.06, 2020-26, 2022-26)
  - Yearly (2014 ~ 2026), Trailing (1m/3m/6m/1y/2y/3y)
  - Cost, financing (+2.5% extra margin rate), real 000300 check, and 3%/5% delisting stress tests.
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

from research.f1_lab import Data, ma_scale, stats, slice_stats, survivorship_stress
from research.step1_factor_scan import build_all_factors, cs_rank, DESIGN_END, COMMON_START
from research.step2_alpha_architecture import load_industry_dict, run_buffered_cohorts
from research.step3_regime_and_hedge import build_causal_market_signals
from research.step4_breakthrough_search import eval_multi_index_hedge
from research.f1_v3_hedge_guard import spread_dd_gross, spread_ret_gross
from research.goal_r5_sharpe2_optimization import build_rp_cross_asset_excess, apply_overlay_vol_dd_control

ETF_START = "2014-01-02"
WINDOWS = [("1m", 21), ("3m", 63), ("6m", 126), ("1y", 252), ("2y", 504), ("3y", 756)]


def apply_overlay_weekly_check(
    eq_ret: pd.Series,
    ca_ret: pd.Series,
    idx_ret: pd.Series,
    vol_target: float = 0.18,
    dd_trig: float = -0.09,
    dd_rec: float = -0.03,
    dd_cut: float = 0.45,
    step_days: int = 5,
    extra_margin_rate: float = 0.0,
) -> tuple[pd.Series, pd.DataFrame]:
    """Same causal overlay as Round 5, with optional step_days (e.g. 5-day check) & extra financing stress."""
    base = eq_ret + ca_ret
    rv20 = (base.rolling(20, min_periods=10).std() * np.sqrt(252)).shift(1).fillna(vol_target)
    vals_eq = eq_ret.to_numpy(dtype=np.float64)
    vals_ca = ca_ret.to_numpy(dtype=np.float64)
    vals_ir = idx_ret.reindex(eq_ret.index).fillna(0.0).to_numpy(dtype=np.float64)
    rv_arr = rv20.to_numpy(dtype=np.float64)

    eq = peak = 1.0
    state = 1.0
    prev_m = 1.0
    prev_h = 0.0
    m_cur = 1.0
    h_cur = 0.0
    out = np.empty(len(vals_eq))
    logs = []

    for i in range(len(vals_eq)):
        if i % step_days == 0:
            v_sc = min(1.3, max(0.35, vol_target / max(rv_arr[i], 0.05)))
            m_cur = v_sc * state
            h_cur = 0.0
            if state < 1.0:
                h_cur = 0.40
            elif rv_arr[i] > vol_target * 1.25:
                h_cur = min(0.40, (rv_arr[i] - vol_target) / vol_target * 0.4)

        cost_ca = abs(m_cur - prev_m) * 0.0003
        cost_im = abs(h_cur - prev_h) * 0.0002 + h_cur * (0.05 / 252.0)
        fin_drag = m_cur * (extra_margin_rate / 252.0)
        prev_m = m_cur
        prev_h = h_cur

        r_day = vals_eq[i] + m_cur * vals_ca[i] - h_cur * vals_ir[i] - cost_ca - cost_im - fin_drag
        out[i] = r_day
        logs.append((m_cur, h_cur))
        eq *= (1.0 + r_day)
        if eq > peak:
            peak = eq
        dd = eq / peak - 1.0
        if state >= 1.0 and dd <= dd_trig:
            state = dd_cut
        elif state < 1.0 and dd >= dd_rec:
            state = 1.0

    log_df = pd.DataFrame(logs, index=eq_ret.index, columns=["m_ca", "extra_short_im"])
    return pd.Series(out, index=eq_ret.index), log_df


def full_pack(name: str, ser: pd.Series, asof: str) -> dict:
    periods = {
        "full": (ETF_START, asof),
        "design": (ETF_START, DESIGN_END),
        "oos_2307": ("2023-07-01", asof),
        "p14_17": (ETF_START, "2017-12-31"),
        "p18_23": ("2018-01-01", DESIGN_END),
        "p20_26": ("2020-01-01", asof),
        "p22_26": ("2022-01-01", asof),
    }
    res = {"name": name}
    for k, (a, b) in periods.items():
        res[k] = slice_stats(ser, a, b)

    yr_rows = []
    for y in range(2014, 2027):
        x = ser[ser.index.year == y]
        if len(x) < 10:
            continue
        eq = (1.0 + x).cumprod()
        mdd = float((eq / eq.cummax() - 1.0).min())
        yr_rows.append({"year": y, "ret": float(eq.iloc[-1] - 1.0), "mdd": mdd})
    res["yearly"] = yr_rows

    tr_rows = []
    for lab, nd in WINDOWS:
        x = ser.iloc[-nd:] if len(ser) >= nd else ser
        st = stats(x)
        eq = (1.0 + x).cumprod()
        tr_rows.append({"window": lab, "ret": float(eq.iloc[-1] - 1.0), "ann": st["ann"], "mdd": st["mdd"], "sharpe": st["sharpe"]})
    res["trailing"] = tr_rows
    return res


def main():
    t0 = time.time()
    D = Data()
    asof = str(D.dates.max().date())
    assets = pd.read_pickle(ROOT / "data/research_assets.pkl")
    ind_map = load_industry_dict()
    facs = build_all_factors(D)
    mkt = build_causal_market_signals(D)

    r_hl20 = cs_rank(facs["illiq_hl_20"])
    r_tstd = cs_rank(facs["turn_std_20"])
    g_nomax = facs["nomax_40"].rank(axis=1, pct=True) >= 0.20

    # Full-history sleeves (2010 ~ 2026-12-09)
    r_0110, _ = run_buffered_cohorts(D, offsets=(0, 20, 40), fac_df=facs["amihud_60"], gate_mask_df=g_nomax, n=15, k_hold=15, rebal=60, size=(0.01, 0.10), cost=0.005, star_cap=5, st_filter=True, tradable=True, end_date=None)
    r_0212, _ = run_buffered_cohorts(D, offsets=(0, 20, 40), fac_df=facs["amihud_60"], gate_mask_df=g_nomax, n=15, k_hold=15, rebal=60, size=(0.02, 0.12), cost=0.005, star_cap=5, st_filter=True, tradable=True, end_date=None)
    r_c2, _ = run_buffered_cohorts(D, offsets=(0, 20, 40), fac_df=0.60 * r_hl20 + 0.40 * r_tstd, gate_mask_df=g_nomax, n=15, k_hold=15, rebal=60, size=(0.02, 0.12), cost=0.005, star_cap=5, ind_cap=3, ind_map=ind_map, st_filter=True, tradable=True, end_date=None)
    r_r20, _ = run_buffered_cohorts(D, offsets=(0, 7, 14), fac_df=facs["amihud_60"], gate_mask_df=g_nomax, n=15, k_hold=35, rebal=20, size=(0.02, 0.12), cost=0.005, star_cap=5, ind_cap=3, ind_map=ind_map, st_filter=True, tradable=True, end_date=None)

    r_stk_B = (0.35 * r_0110 + 0.25 * r_0212 + 0.25 * r_c2 + 0.15 * r_r20).loc[ETF_START:]
    idx_d = r_stk_B.index
    ir_d = D.idx_ret.reindex(idx_d).fillna(0.0)
    rl_d = mkt["r_large"].reindex(idx_d).fillna(0.0)
    r300_real = assets["indices"]["000300"].pct_change().reindex(idx_d).fillna(0.0)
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

    eq_dual = eval_multi_index_hedge(r_stk_B, ir_d, rl_d, g_guard, ps_dual, pd.Series(0.0, index=idx_d), stock_cost=0.008)
    eq_lrot = eval_multi_index_hedge(r_stk_B, ir_d, rl_d, g_guard, ps_dual, pl_80, stock_cost=0.008)
    eq_lrot_real300 = eval_multi_index_hedge(r_stk_B, ir_d, r300_real, g_guard, ps_dual, pl_80, stock_cost=0.008)
    eq_lrot_c10 = eval_multi_index_hedge(r_stk_B, ir_d, rl_d, g_guard, ps_dual, pl_80, stock_cost=0.010)

    ca_all_18, ca_glob_18 = build_rp_cross_asset_excess(assets["etfs"], D.dates, target_vol=0.18)
    _, ca_glob_14 = build_rp_cross_asset_excess(assets["etfs"], D.dates, target_vol=0.14)
    cg18 = ca_glob_18.reindex(idx_d).fillna(0.0)
    cg14 = ca_glob_14.reindex(idx_d).fillna(0.0)
    ca18 = ca_all_18.reindex(idx_d).fillna(0.0)

    # Candidate Champions + Stress Variants
    champ_raw14 = eq_lrot + cg14
    champ_vt18_g18 = apply_overlay_vol_dd_control(eq_lrot, cg18, ir_d, vol_target=0.18, dd_trig=-0.09, dd_rec=-0.03, dd_cut=0.45)
    champ_vt18_g14 = apply_overlay_vol_dd_control(eq_lrot, cg14, ir_d, vol_target=0.18, dd_trig=-0.09, dd_rec=-0.03, dd_cut=0.45)
    champ_vt18_a18 = apply_overlay_vol_dd_control(eq_lrot, ca18, ir_d, vol_target=0.18, dd_trig=-0.09, dd_rec=-0.03, dd_cut=0.45)
    champ_vt16_g18 = apply_overlay_vol_dd_control(eq_lrot, cg18, ir_d, vol_target=0.16, dd_trig=-0.07, dd_rec=-0.02, dd_cut=0.40)

    champ_wk5, log_wk5 = apply_overlay_weekly_check(eq_lrot, cg18, ir_d, vol_target=0.18, step_days=5)
    champ_real300, _ = apply_overlay_weekly_check(eq_lrot_real300, cg18, ir_d, vol_target=0.18, step_days=1)
    champ_stress_fin, _ = apply_overlay_weekly_check(eq_lrot_c10, cg18, ir_d, vol_target=0.18, step_days=1, extra_margin_rate=0.025)

    models = [
        ("EQ_B_DUAL_ONLY", eq_dual),
        ("EQ_B_LROT80_ONLY", eq_lrot),
        ("CA_GLOB18_ONLY", cg18),
        ("B_LROT80+GLOB14_RAW", champ_raw14),
        ("B_LROT80+GLOB14_VT18", champ_vt18_g14),
        ("B_LROT80+GLOB18_VT18", champ_vt18_g18),
        ("B_LROT80+GLOB18_VT16", champ_vt16_g18),
        ("B_LROT80+ALL18_VT18", champ_vt18_a18),
        ("CHAMP_WK5_CHECK", champ_wk5),
        ("CHAMP_REAL300_CHECK", champ_real300),
        ("CHAMP_STRESS_C10_FIN", champ_stress_fin),
    ]

    print("=== 1. STRICT OOS & FULL PERFORMANCE (2014-01-02 ~ " + asof + ") ===", flush=True)
    reps = []
    for nm, ser in models:
        rep = full_pack(nm, ser, asof)
        reps.append(rep)
        f_, d_, o_, p22 = rep["full"], rep["design"], rep["oos_2307"], rep["p22_26"]
        print(
            f"  {nm:22s} | Full {f_['ann']*100:5.1f}%/{f_['mdd']*100:5.1f}%/Sh{f_['sharpe']:4.2f}/C{f_['calmar']:4.2f} | "
            f"Des {d_['ann']*100:5.1f}%/{d_['mdd']*100:5.1f}% | "
            f"OOS {o_['ann']*100:5.1f}%/{o_['mdd']*100:5.1f}%/Sh{o_['sharpe']:4.2f}/C{o_['calmar']:4.2f} | "
            f"22-26 {p22['ann']*100:5.1f}%/{p22['mdd']*100:5.1f}%",
            flush=True,
        )

    print("\n=== 2. YEARLY BREAKDOWN (2014 ~ 2026) ===", flush=True)
    for kn in ["EQ_B_LROT80_ONLY", "CA_GLOB18_ONLY", "B_LROT80+GLOB18_VT18", "B_LROT80+GLOB14_VT18", "CHAMP_WK5_CHECK", "CHAMP_STRESS_C10_FIN"]:
        rep = next(x for x in reps if x["name"] == kn)
        yr_str = " ".join(f"{y['year']%100:02d}:{y['ret']*100:+.0f}%/{y['mdd']*100:.0f}%" for y in rep["yearly"])
        print(f"  {kn:22s}: {yr_str}", flush=True)

    print("\n=== 3. TRAILING WINDOWS (as of " + asof + ") ===", flush=True)
    for kn in ["EQ_B_LROT80_ONLY", "B_LROT80+GLOB18_VT18", "B_LROT80+GLOB14_VT18", "CHAMP_WK5_CHECK"]:
        rep = next(x for x in reps if x["name"] == kn)
        tr_str = " | ".join(f"{t['window']}:{t['ret']*100:+.1f}%/{t['mdd']*100:.1f}%" for t in rep["trailing"])
        print(f"  {kn:22s}: {tr_str}", flush=True)

    print("\n=== 4. SURVIVORSHIP BIAS STRESS TEST (3% & 5% Annual Delist Rate x -60%) ===", flush=True)
    surv_out = {}
    for kn, ser in [("B_LROT80+GLOB18_VT18", champ_vt18_g18), ("B_LROT80+GLOB14_VT18", champ_vt18_g14), ("CHAMP_STRESS_C10_FIN", champ_stress_fin)]:
        s3 = survivorship_stress(ser, n_slots=45, annual_delist_prob=0.03, delist_loss=-0.60)
        s5 = survivorship_stress(ser, n_slots=45, annual_delist_prob=0.05, delist_loss=-0.60)
        surv_out[kn] = {"delist3": s3, "delist5": s5}
        print(f"  {kn:22s} | 3%: {s3['ann_median']*100:5.1f}%/{s3['mdd_median']*100:5.1f}%/Sh{s3['sharpe_median']:.2f} | "
              f"5%: {s5['ann_median']*100:5.1f}%/{s5['mdd_median']*100:5.1f}%/Sh{s5['sharpe_median']:.2f}", flush=True)

    # Leverage / Margin Footprint Diagnostics
    print("\n=== 5. CAPITAL / MARGIN EXPOSURE DIAGNOSTICS ===", flush=True)
    print(f"  Stock gross exposure: mean={g_guard.mean():.2f}, max={g_guard.max():.2f}")
    print(f"  IM futures pos: mean={ps_dual.mean():.2f}, min={ps_dual.min():.2f}, max={ps_dual.max():.2f}")
    print(f"  IF (LROT) pos: mean={pl_80.mean():.2f}, max={pl_80.max():.2f}")
    print(f"  Overlay CA scalar (m_ca): mean={log_wk5['m_ca'].mean():.2f}, max={log_wk5['m_ca'].max():.2f}; extra IM short mean={log_wk5['extra_short_im'].mean():.2f}")

    out_path = ROOT / "results" / f"goal_r6_final_oos_{asof.replace('-', '')}.json"
    out_path.write_text(json.dumps({"asof": asof, "reports": reps, "survivorship": surv_out}, indent=2))
    print(f"\nSaved {out_path} ({time.time()-t0:.1f}s)")


if __name__ == "__main__":
    main()
