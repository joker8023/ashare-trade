#!/usr/bin/env python3
"""
Step 4c: Quick Design-Set Check on E3_ENS_DUAL_LROT80 Risk Guards (<= 2023-06-30)
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from research.f1_lab import Data, ma_scale, stats
from research.step1_factor_scan import build_all_factors, cs_rank, COMMON_START, DESIGN_END
from research.step2_alpha_architecture import load_industry_dict, run_buffered_cohorts
from research.step3_regime_and_hedge import build_causal_market_signals, report_design
from research.step4_breakthrough_search import eval_multi_index_hedge
from research.f1_v3_hedge_guard import spread_dd_gross, spread_ret_gross, breadth_gross


def main():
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

    sleeve_specs = {
        "F0_nomax": dict(fac_df=facs["amihud_60"], gate_mask_df=g_nomax, n=15, k_hold=15, rebal=60, offsets=(0, 20, 40), size=(0.02, 0.12), ind_cap=None),
        "C2_hl_tstd": dict(fac_df=0.60 * r_hl20 + 0.40 * r_tstd, gate_mask_df=g_nomax, n=15, k_hold=15, rebal=60, offsets=(0, 20, 40), size=(0.02, 0.12), ind_cap=3),
        "C7_ami5_inrev": dict(fac_df=0.40 * r_ami5 + 0.30 * r_tstd + 0.30 * r_inrev, gate_mask_df=g_nomax, n=15, k_hold=15, rebal=60, offsets=(0, 20, 40), size=(0.02, 0.12), ind_cap=3),
        "F0_R20_buf35": dict(fac_df=facs["amihud_60"], gate_mask_df=g_nomax, n=15, k_hold=35, rebal=20, offsets=(0, 7, 14), size=(0.02, 0.12), ind_cap=3),
    }
    sleeves = {}
    for sname, kw in sleeve_specs.items():
        r, _ = run_buffered_cohorts(D, cost=0.005, star_cap=5, ind_map=ind_map, st_filter=True, tradable=True, end_date=DESIGN_END, **kw)
        sleeves[sname] = r[(r.index >= pd.Timestamp(COMMON_START)) & (r.index <= pd.Timestamp(DESIGN_END))]
    ens_df = pd.DataFrame(sleeves).dropna()
    r_ens = 0.35 * ens_df["F0_nomax"] + 0.25 * ens_df["C2_hl_tstd"] + 0.25 * ens_df["C7_ami5_inrev"] + 0.15 * ens_df["F0_R20_buf35"]

    idx_d = r_ens.index
    ir_d = D.idx_ret.reindex(idx_d).fillna(0.0)
    rl_d = mkt["r_large"].reindex(idx_d).fillna(0.0)
    mkt_d = mkt.reindex(idx_d)

    s_ma15 = ma_scale(r_ens, D.idx, ma=15, cut=0.0, hyst=0.020)
    eq_l = (1.0 + rl_d).cumprod()
    l_gt_ma20 = (eq_l > eq_l.rolling(20).mean()).shift(1).fillna(False)
    l_gt_ma60 = (eq_l > eq_l.rolling(60).mean()).shift(1).fillna(False)
    smb = mkt_d["smb_ratio"]
    smb_slow = (smb > smb.rolling(60).mean()).shift(1).fillna(True)

    sp_dd8 = spread_dd_gross(r_ens, ir_d, trigger=-0.08, recover=-0.03, cut=0.40)
    sp_ret5 = spread_ret_gross(r_ens, ir_d, win=5, trigger=-0.04, recover=0.0, cut=0.30)
    valid_cnt = D.ret.notna().sum(axis=1).replace(0, np.nan)
    ld_ratio_raw = ((D.ret <= -D.lim).sum(axis=1) / valid_cnt).fillna(0.0)
    g_br = breadth_gross(ld_ratio_raw, idx_d, trigger=0.04, cool_days=10, cut=0.30)

    g_guard = np.minimum(sp_dd8, sp_ret5)
    g_guard_br = np.minimum(g_guard, g_br)
    # Also test cutting gross to 0.70 during deep bear (idx < MA60 and idx < MA15)
    g_bear70 = pd.Series(np.where((s_ma15 < 0.5) & (~mkt_d["idx_gt_ma60"]), 0.70, 1.0), index=idx_d)
    g_full = np.minimum(g_guard_br, g_bear70)

    net_dual = pd.Series(0.0, index=idx_d)
    bull_full = (s_ma15 > 0.5) & (mkt_d["idx_gt_ma60"] | smb_slow)
    net_dual[bull_full] = 1.0
    net_dual[(s_ma15 > 0.5) & (~bull_full)] = 0.25

    pl_rot80 = pd.Series(0.0, index=idx_d)
    pl_rot80[(~smb_slow) & l_gt_ma20 & l_gt_ma60] = 0.80

    for label, gs, pl in [
        ("E3_base", g_guard, pl_rot80),
        ("E3_with_breadth", g_guard_br, pl_rot80),
        ("E3_with_br_bear70", g_full, pl_rot80),
        ("E3_with_br_lrot60", g_guard_br, pl_rot80 * 0.75),
    ]:
        ps = np.minimum(net_dual, gs) - gs
        ser = eval_multi_index_hedge(r_ens, ir_d, rl_d, gs, ps, pl)
        rep = report_design(label, ser)
        print(f"  {label:20s} | ann={rep['ann']*100:5.1f}% mdd={rep['mdd']*100:6.1f}% Sh={rep['sh']:4.2f} Cal={rep['cal']:4.2f} | 11-16:{rep['p1_ann']*100:4.1f}%/{rep['p1_mdd']*100:5.1f}% | 17-23:{rep['p2_ann']*100:4.1f}%/{rep['p2_mdd']*100:5.1f}% | minY={rep['min_yr']*100:+5.1f}%", flush=True)


if __name__ == "__main__":
    main()
