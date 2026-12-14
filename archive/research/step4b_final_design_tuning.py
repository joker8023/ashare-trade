#!/usr/bin/env python3
"""
Step 4b: Final Design-Set Screening (N=15 Ensemble + LROT + IM-CTA + TP/Trail Test)
===================================================================================
Strictly Design Set (2011-09-27 ~ 2023-06-30) only!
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

from research.f1_lab import Data, board_of, ma_scale, stats, slice_stats
from research.step1_factor_scan import build_all_factors, cs_rank, COMMON_START, DESIGN_END
from research.step2_alpha_architecture import load_industry_dict, run_buffered_cohorts
from research.step3_regime_and_hedge import build_causal_market_signals, report_design, eval_cash_with_scale
from research.step4_breakthrough_search import eval_multi_index_hedge
from research.f1_v3_hedge_guard import spread_dd_gross, spread_ret_gross


def run_tp_trail_cohort(
    D: Data,
    fac_df: pd.DataFrame,
    gate_mask_df: pd.DataFrame,
    n: int = 15,
    rebal: int = 60,
    offsets=(0, 20, 40),
    size=(0.02, 0.12),
    take: float | None = 0.80,
    trail: float | None = 0.25,
    cost: float = 0.005,
    end_date: str = DESIGN_END,
) -> pd.Series:
    """Multi-cohort simulator with optional intra-period take-profit & trailing stop (t+1 close exec)."""
    c_df, ret_df, lim_df, dates = D.c, D.ret, D.lim, D.dates
    max_idx = int(dates.searchsorted(pd.Timestamp(end_date), side="right"))
    c_arr = c_df.to_numpy(dtype=np.float64)
    ret_arr = ret_df.to_numpy(dtype=np.float64)
    lim_arr = lim_df.to_numpy(dtype=np.float64)
    col_idx = {code: idx for idx, code in enumerate(c_df.columns)}

    navs = []
    for off in offsets:
        start_sig = 300 + off
        sig_set = set(range(start_sig, max_idx - 1, rebal))
        cash = 1.0
        shares: dict[str, float] = {}
        entry_px: dict[str, float] = {}
        high_px: dict[str, float] = {}
        last_px: dict[str, float] = {}
        pending_sell: set[str] = set()
        nav_list, idx_list = [], []

        for d_idx in range(start_sig + 1, max_idx):
            d = dates[d_idx]
            mv = {}
            for code, sh in shares.items():
                j = col_idx[code]
                px = c_arr[d_idx, j]
                if np.isfinite(px):
                    last_px[code] = float(px)
                mv[code] = sh * last_px[code]
            nav_pre = cash + sum(mv.values())

            # Execute pending stops / exits queued from yesterday's close (t-1 trigger -> t close exec)
            if pending_sell:
                for code in list(pending_sell):
                    if code not in shares:
                        pending_sell.discard(code)
                        continue
                    j = col_idx[code]
                    px = c_arr[d_idx, j]
                    r_d = ret_arr[d_idx, j]
                    lim_d = lim_arr[d_idx, j]
                    if np.isfinite(px) and (not np.isfinite(r_d) or r_d > -lim_d):
                        last_px[code] = float(px)
                        sell_val = shares[code] * last_px[code]
                        cash += sell_val * (1.0 - cost)
                        del shares[code]
                        entry_px.pop(code, None)
                        high_px.pop(code, None)
                        pending_sell.discard(code)

            if (d_idx - 1) in sig_set:
                t = dates[d_idx - 1]
                valid = (
                    D.seasoned.loc[t] & (D.adv20.loc[t] > 5e6)
                    & c_df.loc[t].notna() & fac_df.loc[t].notna()
                    & (~D.st.loc[t]).fillna(False)
                    & gate_mask_df.loc[t].fillna(False)
                )
                cp = D.mktcap.loc[t]
                lo, hi = cp.quantile(size[0]), cp.quantile(size[1])
                valid &= ((cp >= lo) & (cp <= hi)).fillna(False)
                pool = valid[valid].index
                if len(pool) >= n:
                    ranked = fac_df.loc[t, pool].nlargest(min(len(pool), n * 6))
                    picks, star_c = [], 0
                    for code in ranked.index:
                        if board_of(code) == "STAR":
                            if star_c >= 5:
                                continue
                            star_c += 1
                        picks.append(code)
                        if len(picks) == n:
                            break
                    if len(picks) == n:
                        pending_sell.clear()
                        # Full liquidate old non-picks or rebalance to equal weight
                        tgt_mv = {code: nav_pre / n for code in picks}
                        for code in list(shares.keys()):
                            cur = shares[code] * last_px[code]
                            tgt = tgt_mv.get(code, 0.0)
                            if cur > tgt + 1e-12:
                                j = col_idx[code]
                                px = c_arr[d_idx, j]
                                r_d = ret_arr[d_idx, j]
                                lim_d = lim_arr[d_idx, j]
                                if np.isfinite(px) and (not np.isfinite(r_d) or r_d > -lim_d):
                                    sell_val = cur - tgt
                                    shares[code] -= sell_val / last_px[code]
                                    if shares[code] <= 1e-12:
                                        del shares[code]
                                        entry_px.pop(code, None)
                                        high_px.pop(code, None)
                                    cash += sell_val * (1.0 - cost)
                        buys = []
                        for code in picks:
                            cur = shares.get(code, 0.0) * last_px.get(code, 0.0) if code in shares else 0.0
                            need = tgt_mv[code] - cur
                            if need <= 1e-12:
                                continue
                            j = col_idx[code]
                            px = c_arr[d_idx, j]
                            r_d = ret_arr[d_idx, j]
                            lim_d = lim_arr[d_idx, j]
                            if np.isfinite(px) and px > 0 and (not np.isfinite(r_d) or r_d < lim_d):
                                buys.append((code, need, float(px)))
                        if buys:
                            tot_need = sum(x[1] for x in buys)
                            max_not = max(0.0, cash / (1.0 + cost))
                            fr = min(1.0, max_not / tot_need) if tot_need > 0 else 0.0
                            for code, need, px in buys:
                                bv = need * fr
                                if bv > 1e-12:
                                    last_px[code] = px
                                    if code not in shares:
                                        entry_px[code] = px
                                        high_px[code] = px
                                    shares[code] = shares.get(code, 0.0) + bv / px
                                    cash -= bv * (1.0 + cost)

            # Check TP / trailing stop after today's close -> execute tomorrow!
            for code in list(shares.keys()):
                px = last_px.get(code, np.nan)
                if not np.isfinite(px):
                    continue
                if px > high_px.get(code, px):
                    high_px[code] = px
                ep = entry_px.get(code, px)
                if take is not None and px >= ep * (1.0 + take):
                    pending_sell.add(code)
                if trail is not None and px <= high_px[code] * (1.0 - trail):
                    pending_sell.add(code)

            nav_post = cash + sum(shares[c_] * last_px[c_] for c_ in shares)
            nav_list.append(nav_post)
            idx_list.append(d)
        navs.append(pd.Series(nav_list, index=pd.DatetimeIndex(idx_list)).rename(off))

    nav_df = pd.concat(navs, axis=1)
    nav_df = nav_df.loc[nav_df.dropna(how="any").index.min():]
    port_nav = nav_df.div(nav_df.iloc[0]).mean(axis=1)
    return port_nav.pct_change().iloc[1:]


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

    # 1. Test TP / Trailing Stop on F0_nomax (Design Set)
    print("=== 1. Intra-period TP / Trailing Stop Test (Design <= 2023-06-30) ===", flush=True)
    for take, trail in [(None, None), (0.80, None), (0.80, 0.25), (1.00, 0.25), (None, 0.25)]:
        r_tp = run_tp_trail_cohort(D, facs["amihud_60"], g_nomax, n=15, rebal=60, take=take, trail=trail, end_date=DESIGN_END)
        r_tp = r_tp[r_tp.index >= pd.Timestamp(COMMON_START)]
        s30 = ma_scale(r_tp, D.idx, ma=30, cut=0.20, hyst=0.025)
        c_tp, _ = eval_cash_with_scale(r_tp, s30, 0.005)
        ex_tp = r_tp - D.idx_ret.reindex(r_tp.index).fillna(0.0)
        print(f"  take={str(take):4s} trail={str(trail):4s} | raw={stats(r_tp)['ann']*100:5.1f}%/{stats(r_tp)['mdd']*100:5.1f}% | cash30={stats(c_tp)['ann']*100:5.1f}%/{stats(c_tp)['mdd']*100:5.1f}% | ex={stats(ex_tp)['ann']*100:5.1f}%/{stats(ex_tp)['mdd']*100:5.1f}%/Sh{stats(ex_tp)['sharpe']:.2f}", flush=True)

    # 2. Build N=15 4-Sleeve Ensemble & Test LROT + Guard + IM-CTA + Futures Vol/DD
    print("\n=== 2. N=15 4-Sleeve Ensemble + LROT + IM-CTA (Design <= 2023-06-30) ===", flush=True)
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
    s_ma15_20 = ma_scale(r_ens, D.idx, ma=15, cut=0.20, hyst=0.020)
    eq_l = (1.0 + rl_d).cumprod()
    l_gt_ma20 = (eq_l > eq_l.rolling(20).mean()).shift(1).fillna(False)
    l_gt_ma60 = (eq_l > eq_l.rolling(60).mean()).shift(1).fillna(False)
    smb = mkt_d["smb_ratio"]
    smb_slow = (smb > smb.rolling(60).mean()).shift(1).fillna(True)

    sp_dd8 = spread_dd_gross(r_ens, ir_d, trigger=-0.08, recover=-0.03, cut=0.40)
    sp_ret5 = spread_ret_gross(r_ens, ir_d, win=5, trigger=-0.04, recover=0.0, cut=0.30)
    g_guard = np.minimum(sp_dd8, sp_ret5)

    net_dual = pd.Series(0.0, index=idx_d)
    bull_full = (s_ma15 > 0.5) & (mkt_d["idx_gt_ma60"] | smb_slow)
    net_dual[bull_full] = 1.0
    net_dual[(s_ma15 > 0.5) & (~bull_full)] = 0.25

    ps_dual = np.minimum(net_dual, g_guard) - g_guard
    ps_ma15 = np.minimum(s_ma15_20, g_guard) - g_guard

    pl_rot80 = pd.Series(0.0, index=idx_d)
    pl_rot80[(~smb_slow) & l_gt_ma20 & l_gt_ma60] = 0.80
    pl_rot50 = pl_rot80 * (0.50 / 0.80)

    # Pure IM (000852) Trend CTA (only 000852, causal MA15/MA60)
    im_cta = pd.Series(0.0, index=idx_d)
    im_cta[(s_ma15 > 0.5) & mkt_d["idx_gt_ma60"]] = 1.0
    im_cta[(s_ma15 < 0.5) & (~mkt_d["idx_gt_ma60"])] = -0.5

    # Test combinations on Design Set
    cands = [
        ("E0_ENS_MA15_GUARD", g_guard, ps_ma15, pd.Series(0.0, index=idx_d)),
        ("E1_ENS_DUAL_GUARD", g_guard, ps_dual, pd.Series(0.0, index=idx_d)),
        ("E2_ENS_DUAL_LROT50", g_guard, ps_dual, pl_rot50),
        ("E3_ENS_DUAL_LROT80", g_guard, ps_dual, pl_rot80),
        ("E4_ENS_MA15_LROT80", g_guard, ps_ma15, pl_rot80),
        ("E5_ENS_DUAL_LROT50_CTA35", g_guard, ps_dual + 0.35 * im_cta, pl_rot50),
        ("E6_ENS_MA15_LROT50_CTA50", g_guard, ps_ma15 + 0.50 * im_cta, pl_rot50),
        ("E7_F0N_DUAL_LROT80", g_guard, ps_dual, pl_rot80),
        ("E8_PA_140_ENS_DUAL_LROT50", g_guard * 1.4, ps_dual * 1.4, pl_rot50 * 1.4),
        ("E9_PA_140_ENS_DUAL_LROT50_CTA35", g_guard * 1.4, ps_dual * 1.4 + 0.35 * im_cta, pl_rot50 * 1.4),
    ]
    for cname, gs, ps, pl in cands:
        stk = sleeves["F0_nomax"].reindex(idx_d) if cname.startswith("E7_") else r_ens
        ser = eval_multi_index_hedge(stk, ir_d, rl_d, gs, ps, pl)
        rep = report_design(cname, ser)
        print(f"  {cname:32s} | ann={rep['ann']*100:5.1f}% mdd={rep['mdd']*100:6.1f}% Sh={rep['sh']:4.2f} Cal={rep['cal']:4.2f} | 11-16:{rep['p1_ann']*100:4.1f}%/{rep['p1_mdd']*100:5.1f}% | 17-23:{rep['p2_ann']*100:4.1f}%/{rep['p2_mdd']*100:5.1f}% | minY={rep['min_yr']*100:+5.1f}%", flush=True)

    print(f"\nDone in {time.time()-t0:.1f}s")


if __name__ == "__main__":
    main()
