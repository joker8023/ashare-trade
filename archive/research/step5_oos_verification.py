#!/usr/bin/env python3
"""
Step 5: Strict One-Shot Out-of-Sample & Full-Sample Verification
================================================================
Locked parameters from Design Set (2011-09-27 ~ 2023-06-30):
  - 4-Sleeve Orthogonal Ensemble (ENS):
      35% F0_nomax       (amihud_60 + drop top20% max40, N15, R60, 0.02~0.12)
      25% C2_hl_tstd     (0.6*illiq_hl_20 + 0.4*turn_std_20 + nomax, N15, R60, ind<=3)
      25% C7_ami5_inrev  (0.4*amihud_5 + 0.3*turn_std_20 + 0.3*in_vol_w_rev_20 + nomax, N15, R60, ind<=3)
      15% F0_R20_buf35   (amihud_60 + nomax, N15, R20 buffer k_hold=35, ind<=3)
  - Guard (g_guard): min(SPDD_8_3_c40, SPRET_w5_4_c30)
  - Dual Net Beta (net_dual):
      1.00 if 000852 > MA15(±2%) AND (000852 > MA60 OR smb_ratio > MA60)
      0.25 if 000852 > MA15(±2%) AND NOT above
      0.00 if 000852 < MA15(±2%)
  - Large-Cap Style Rotation (LROT):
      When smb_ratio < MA60 AND large_cap > MA20 AND large_cap > MA60:
        Add +0.80 IF (000300) long futures (E3), or +0.50 (E2)

Evaluated strictly once across Full (2011-09-27 ~ 2026-12-09), Design, OOS (2023-07-01 ~ 2026-12-09),
2020-2026, 2022-2026, Yearly (2012-2026), Trailing windows, Cost sensitivity, Neighborhood sensitivity,
and Survivorship stress test.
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
from research.step1_factor_scan import build_all_factors, cs_rank, COMMON_START, DESIGN_END
from research.step2_alpha_architecture import load_industry_dict, run_buffered_cohorts
from research.step3_regime_and_hedge import build_causal_market_signals, eval_cash_with_scale
from research.step4_breakthrough_search import eval_multi_index_hedge
from research.f1_v3_hedge_guard import eval_hedge_with_gross, spread_dd_gross, spread_ret_gross

WINDOWS = [("1m", 21), ("3m", 63), ("6m", 126), ("1y", 252), ("2y", 504), ("3y", 756)]


def full_report(name: str, ser: pd.Series, asof: str) -> dict:
    periods = {
        "full": (COMMON_START, asof),
        "design": (COMMON_START, DESIGN_END),
        "oos_2307": ("2023-07-01", asof),
        "p20_26": ("2020-01-01", asof),
        "p22_26": ("2022-01-01", asof),
        "p17_23": ("2017-01-01", DESIGN_END),
    }
    res = {"name": name}
    for k, (a, b) in periods.items():
        res[k] = slice_stats(ser, a, b)

    yr_rows = []
    for y in range(2012, 2027):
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


def build_e3_components(r_ens: pd.Series, D: Data, mkt: pd.DataFrame, smb_ma: int = 60, sp_dd_trig: float = -0.08):
    idx_d = r_ens.index
    ir_d = D.idx_ret.reindex(idx_d).fillna(0.0)
    rl_d = mkt["r_large"].reindex(idx_d).fillna(0.0)
    mkt_d = mkt.reindex(idx_d)

    s_ma15 = ma_scale(r_ens, D.idx, ma=15, cut=0.0, hyst=0.020)
    eq_l = (1.0 + rl_d).cumprod()
    l_gt_ma20 = (eq_l > eq_l.rolling(20).mean()).shift(1).fillna(False)
    l_gt_ma60 = (eq_l > eq_l.rolling(60).mean()).shift(1).fillna(False)
    smb = mkt_d["smb_ratio"]
    smb_slow = (smb > smb.rolling(smb_ma).mean()).shift(1).fillna(True)

    sp_dd = spread_dd_gross(r_ens, ir_d, trigger=sp_dd_trig, recover=-0.03, cut=0.40)
    sp_ret5 = spread_ret_gross(r_ens, ir_d, win=5, trigger=-0.04, recover=0.0, cut=0.30)
    g_guard = np.minimum(sp_dd, sp_ret5)

    net_dual = pd.Series(0.0, index=idx_d)
    bull_full = (s_ma15 > 0.5) & (mkt_d["idx_gt_ma60"] | smb_slow)
    net_dual[bull_full] = 1.0
    net_dual[(s_ma15 > 0.5) & (~bull_full)] = 0.25

    ps_dual = np.minimum(net_dual, g_guard) - g_guard
    lrot_mask = (~smb_slow) & l_gt_ma20 & l_gt_ma60
    return ir_d, rl_d, g_guard, ps_dual, lrot_mask


def main():
    t0 = time.time()
    D = Data()
    asof = str(D.dates.max().date())
    ind_map = load_industry_dict()
    facs = build_all_factors(D)
    mkt = build_causal_market_signals(D)

    r_ami60 = cs_rank(facs["amihud_60"])
    r_ami5 = cs_rank(facs["amihud_5"])
    r_hl20 = cs_rank(facs["illiq_hl_20"])
    r_tstd = cs_rank(facs["turn_std_20"])
    r_inrev = cs_rank(facs["in_vol_w_rev_20"])
    g_nomax = facs["nomax_40"].rank(axis=1, pct=True) >= 0.20

    # Full-period sleeve runs (locked parameters from Design!)
    sleeve_specs = {
        "BASE_F0": dict(fac_df=facs["amihud_60"], gate_mask_df=None, n=15, k_hold=15, rebal=60, offsets=(0, 20, 40), size=(0.02, 0.12), ind_cap=None),
        "F0_nomax": dict(fac_df=facs["amihud_60"], gate_mask_df=g_nomax, n=15, k_hold=15, rebal=60, offsets=(0, 20, 40), size=(0.02, 0.12), ind_cap=None),
        "C2_hl_tstd": dict(fac_df=0.60 * r_hl20 + 0.40 * r_tstd, gate_mask_df=g_nomax, n=15, k_hold=15, rebal=60, offsets=(0, 20, 40), size=(0.02, 0.12), ind_cap=3),
        "C7_ami5_inrev": dict(fac_df=0.40 * r_ami5 + 0.30 * r_tstd + 0.30 * r_inrev, gate_mask_df=g_nomax, n=15, k_hold=15, rebal=60, offsets=(0, 20, 40), size=(0.02, 0.12), ind_cap=3),
        "F0_R20_buf35": dict(fac_df=facs["amihud_60"], gate_mask_df=g_nomax, n=15, k_hold=35, rebal=20, offsets=(0, 7, 14), size=(0.02, 0.12), ind_cap=3),
    }

    sleeves = {}
    turns = {}
    print("=== 1. Individual Sleeve Performance (Design vs OOS vs Full) ===", flush=True)
    for sname, kw in sleeve_specs.items():
        r, trn = run_buffered_cohorts(
            D, cost=0.005, star_cap=5, ind_map=ind_map, st_filter=True, tradable=True, end_date=None, **kw
        )
        r = r[r.index >= pd.Timestamp(COMMON_START)]
        sleeves[sname] = r
        turns[sname] = trn.reindex(r.index).fillna(0.0)
        ex = r - D.idx_ret.reindex(r.index).fillna(0.0)
        sd = slice_stats(ex, COMMON_START, DESIGN_END)
        so = slice_stats(ex, "2023-07-01", asof)
        sf = slice_stats(ex, COMMON_START, asof)
        t_pa = float(turns[sname].sum() / (len(r) / 252.0))
        print(f"  {sname:15s} turn={t_pa:.1f}x | ex_Design={sd['ann']*100:5.1f}%/{sd['mdd']*100:5.1f}%/Sh{sd['sharpe']:.2f} | "
              f"ex_OOS={so['ann']*100:5.1f}%/{so['mdd']*100:5.1f}%/Sh{so['sharpe']:.2f} | "
              f"ex_Full={sf['ann']*100:5.1f}%/{sf['mdd']*100:5.1f}%/Sh{sf['sharpe']:.2f}", flush=True)

    ens_df = pd.DataFrame({k: sleeves[k] for k in ["F0_nomax", "C2_hl_tstd", "C7_ami5_inrev", "F0_R20_buf35"]}).dropna()
    r_ens = 0.35 * ens_df["F0_nomax"] + 0.25 * ens_df["C2_hl_tstd"] + 0.25 * ens_df["C7_ami5_inrev"] + 0.15 * ens_df["F0_R20_buf35"]
    idx_d = r_ens.index

    # Baselines & Locked Candidates
    r_base = sleeves["BASE_F0"].reindex(idx_d)
    s_ma30_b = ma_scale(r_base, D.idx, ma=30, cut=0.20, hyst=0.025)
    s_ma15_b = ma_scale(r_base, D.idx, ma=15, cut=0.20, hyst=0.020)
    base_cash05, _ = eval_cash_with_scale(r_base, s_ma30_b, 0.005)
    base_cash08, _ = eval_cash_with_scale(r_base, s_ma30_b, 0.008)
    gs_sp5_b = spread_ret_gross(r_base, D.idx_ret.reindex(idx_d).fillna(0.0), win=5, trigger=-0.05, recover=0.0, cut=0.30)
    base_hdg, _, _ = eval_hedge_with_gross(r_base, s_ma15_b, gs_sp5_b, D.idx_ret.reindex(idx_d).fillna(0.0), stock_cost=0.008)

    s_ma30_e = ma_scale(r_ens, D.idx, ma=30, cut=0.20, hyst=0.025)
    ens_cash05, _ = eval_cash_with_scale(r_ens, s_ma30_e, 0.005)
    ens_cash08, _ = eval_cash_with_scale(r_ens, s_ma30_e, 0.008)

    ir_d, rl_d, g_guard, ps_dual, lrot_mask = build_e3_components(r_ens, D, mkt, smb_ma=60, sp_dd_trig=-0.08)
    pl_80 = pd.Series(np.where(lrot_mask, 0.80, 0.0), index=idx_d)
    pl_50 = pd.Series(np.where(lrot_mask, 0.50, 0.0), index=idx_d)

    e1_ser = eval_multi_index_hedge(r_ens, ir_d, rl_d, g_guard, ps_dual, pd.Series(0.0, index=idx_d), stock_cost=0.008)
    e2_ser = eval_multi_index_hedge(r_ens, ir_d, rl_d, g_guard, ps_dual, pl_50, stock_cost=0.008)
    e3_ser = eval_multi_index_hedge(r_ens, ir_d, rl_d, g_guard, ps_dual, pl_80, stock_cost=0.008)
    e8_pa140 = eval_multi_index_hedge(r_ens, ir_d, rl_d, g_guard * 1.4, ps_dual * 1.4, pl_50 * 1.4, stock_cost=0.008)
    e3_pa135 = eval_multi_index_hedge(r_ens, ir_d, rl_d, g_guard * 1.35, ps_dual * 1.35, pl_80 * 1.35, stock_cost=0.008)

    # Also test E3 using REAL 000300 index up to 2026-11-04 to verify top-300 cap-weighted proxy!
    idx300 = pd.read_pickle(ROOT / "results/_cache/index_000300.pkl")
    r300_real = idx300.pct_change().reindex(idx_d)
    r300_hybrid = r300_real.combine_first(rl_d)
    e3_real300 = eval_multi_index_hedge(r_ens, ir_d, r300_hybrid, g_guard, ps_dual, pl_80, stock_cost=0.008)

    models = [
        ("BASE_V3_MA30_c05", base_cash05),
        ("BASE_V3_MA30_c08", base_cash08),
        ("BASE_HEDGE_SP5_c08", base_hdg),
        ("ENS_CASH_MA30_c05", ens_cash05),
        ("ENS_CASH_MA30_c08", ens_cash08),
        ("E1_ENS_DUAL_GUARD", e1_ser),
        ("E2_ENS_DUAL_LROT50", e2_ser),
        ("E3_ENS_DUAL_LROT80", e3_ser),
        ("E3_REAL300_CHECK", e3_real300),
        ("E8_PA140_LROT50", e8_pa140),
        ("E3_PA135_LROT80", e3_pa135),
    ]

    print("\n=== 2. Strategy Comparison: Design vs OOS vs Full vs 2022-2026 ===", flush=True)
    reps = []
    for mname, mser in models:
        rep = full_report(mname, mser, asof)
        reps.append(rep)
        f_, d_, o_, p22 = rep["full"], rep["design"], rep["oos_2307"], rep["p22_26"]
        print(
            f"  {mname:20s} | Full {f_['ann']*100:5.1f}%/{f_['mdd']*100:5.1f}%/C{f_['calmar']:4.2f} | "
            f"Des {d_['ann']*100:5.1f}%/{d_['mdd']*100:5.1f}% | "
            f"OOS {o_['ann']*100:5.1f}%/{o_['mdd']*100:5.1f}%/C{o_['calmar']:4.2f} | "
            f"22-26 {p22['ann']*100:5.1f}%/{p22['mdd']*100:5.1f}%",
            flush=True,
        )

    # Yearly breakdown for key strategies
    print("\n=== 3. Yearly Returns & MDD (2012 ~ 2026) ===", flush=True)
    key_names = ["BASE_V3_MA30_c08", "BASE_HEDGE_SP5_c08", "ENS_CASH_MA30_c08", "E1_ENS_DUAL_GUARD", "E3_ENS_DUAL_LROT80", "E8_PA140_LROT50"]
    for kn in key_names:
        rep = next(x for x in reps if x["name"] == kn)
        yr_str = " ".join(f"{y['year']%100:02d}:{y['ret']*100:+.0f}%/{y['mdd']*100:.0f}%" for y in rep["yearly"])
        print(f"  {kn:20s}: {yr_str}", flush=True)

    # Trailing windows for key strategies
    print("\n=== 4. Trailing Windows (as of " + asof + ") ===", flush=True)
    for kn in key_names:
        rep = next(x for x in reps if x["name"] == kn)
        tr_str = " | ".join(f"{t['window']}:{t['ret']*100:+.1f}%/{t['mdd']*100:.1f}%" for t in rep["trailing"])
        print(f"  {kn:20s}: {tr_str}", flush=True)

    # Cost & Parameter Neighborhood Sensitivity on E3_ENS_DUAL_LROT80
    print("\n=== 5. E3 Cost & Neighborhood Sensitivity (Full / Design / OOS) ===", flush=True)
    sens_rows = []
    for sc in (0.005, 0.008, 0.010):
        s_c = eval_multi_index_hedge(r_ens, ir_d, rl_d, g_guard, ps_dual, pl_80, stock_cost=sc)
        sens_rows.append((f"stock_cost={sc*100:.1f}%", s_c))
    for lrot_w in (0.50, 0.65, 0.80, 1.00):
        s_l = eval_multi_index_hedge(r_ens, ir_d, rl_d, g_guard, ps_dual, pd.Series(np.where(lrot_mask, lrot_w, 0.0), index=idx_d), stock_cost=0.008)
        sens_rows.append((f"LROT_w={lrot_w:.2f}", s_l))
    for smb_w in (40, 60, 80):
        for dd_t in (-0.06, -0.08, -0.10):
            ir_x, rl_x, gg_x, ps_x, lm_x = build_e3_components(r_ens, D, mkt, smb_ma=smb_w, sp_dd_trig=dd_t)
            s_p = eval_multi_index_hedge(r_ens, ir_x, rl_x, gg_x, ps_x, pd.Series(np.where(lm_x, 0.80, 0.0), index=idx_d), stock_cost=0.008)
            sens_rows.append((f"smb{smb_w}_dd{int(-dd_t*100)}", s_p))

    for label, s_x in sens_rows:
        f_ = slice_stats(s_x, COMMON_START, asof)
        d_ = slice_stats(s_x, COMMON_START, DESIGN_END)
        o_ = slice_stats(s_x, "2023-07-01", asof)
        print(f"  {label:18s} | Full {f_['ann']*100:5.1f}%/{f_['mdd']*100:5.1f}%/C{f_['calmar']:4.2f} | "
              f"Des {d_['ann']*100:5.1f}%/{d_['mdd']*100:5.1f}% | OOS {o_['ann']*100:5.1f}%/{o_['mdd']*100:5.1f}%", flush=True)

    # Survivorship Stress Test on E3_ENS_DUAL_LROT80 & ENS_CASH_MA30_c08
    print("\n=== 6. Survivorship Bias Stress Test (3% & 5% Annual Delist Rate x -60%) ===", flush=True)
    surv_res = {}
    for label, ser in [("E3_ENS_DUAL_LROT80", e3_ser), ("E1_ENS_DUAL_GUARD", e1_ser), ("ENS_CASH_MA30_c08", ens_cash08)]:
        s3 = survivorship_stress(ser, n_slots=45, annual_delist_prob=0.03, delist_loss=-0.60)
        s5 = survivorship_stress(ser, n_slots=45, annual_delist_prob=0.05, delist_loss=-0.60)
        surv_res[label] = {"delist3": s3, "delist5": s5}
        print(f"  {label:20s} | 3%: {s3['ann_median']*100:5.1f}%/{s3['mdd_median']*100:5.1f}%/Sh{s3['sharpe_median']:.2f} | "
              f"5%: {s5['ann_median']*100:5.1f}%/{s5['mdd_median']*100:5.1f}%/Sh{s5['sharpe_median']:.2f}", flush=True)

    out = {
        "asof": asof,
        "design_end": DESIGN_END,
        "reports": reps,
        "survivorship": surv_res,
    }
    Path(f"results/step5_oos_verification_{asof.replace('-', '')}.json").write_text(json.dumps(out, indent=2))
    print(f"\nSaved results/step5_oos_verification_{asof.replace('-', '')}.json ({time.time()-t0:.1f}s)")


if __name__ == "__main__":
    main()
