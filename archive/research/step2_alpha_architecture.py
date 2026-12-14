#!/usr/bin/env python3
"""
Step 2: Alpha Engine Architecture Optimization (Strict Design Set Only)
=======================================================================
Tests on Design Set (2011-09-27 ~ 2023-06-30) with Tushare + EM dynamic shares:
  1) Hard Quality/Lottery Gates (e.g. drop top 20% max40, drop high idio_vol, falling knife gate)
  2) Multi-factor orthogonal composites (combining Liquidity + TurnStd + IntradayVolRev + PVCorr)
  3) Rank-Buffer / Hysteresis Rebalancing (rebal=10/20/30, hold up to rank K_out)
  4) Size bands (0.01~0.10, 0.02~0.12, 0.02~0.15) & Mid/Large orthogonal sleeve (0.25~0.80)
  5) Industry diversification cap (<=2 per industry) & board normalization

Evaluated on BOTH:
  - Pure long-only (with & without baseline MA15 timing)
  - Excess alpha vs 000852 (and vs 000300 for large sleeve)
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

from research.f1_lab import Data, board_of, ma_scale, stats, evaluate
from research.step1_factor_scan import build_all_factors, cs_rank, COMMON_START, DESIGN_END


def load_industry_dict() -> dict[str, str]:
    f = ROOT / "data" / "industry_map.pkl"
    if not f.exists():
        return {}
    m = pd.read_pickle(f)
    return dict(zip(m["code"], m["industry_group"]))


def run_buffered_realistic(
    D: Data,
    fac_df: pd.DataFrame,
    gate_mask_df: pd.DataFrame | None = None,
    n: int = 15,
    k_hold: int = 45,
    rebal: int = 20,
    offset: int = 0,
    size: tuple[float, float] = (0.02, 0.12),
    hold_size: tuple[float, float] | None = None,
    cost: float = 0.005,
    min_adv: float = 5e6,
    star_cap: int | None = 5,
    ind_cap: int | None = None,
    ind_map: dict[str, str] | None = None,
    st_filter: bool = True,
    tradable: bool = True,
    end_date: str | None = DESIGN_END,
) -> tuple[pd.Series, pd.Series, pd.Series]:
    """
    Realistic daily NAV simulator supporting:
      - Rank-buffer / hysteresis holding (keep existing holdings if still in top k_hold & hold_size)
      - Hard quality gate mask
      - STAR cap & Industry cap
      - T+1 execution, limit-up/down & suspension blocking, delayed sells
    """
    c_df = D.c
    ret_df = D.ret
    lim_df = D.lim
    dates = D.dates
    if end_date is not None:
        max_idx = int(dates.searchsorted(pd.Timestamp(end_date), side="right"))
    else:
        max_idx = len(dates)

    c_arr = c_df.to_numpy(dtype=np.float64)
    ret_arr = ret_df.to_numpy(dtype=np.float64)
    lim_arr = lim_df.to_numpy(dtype=np.float64)
    cols = list(c_df.columns)
    col_idx = {code: idx for idx, code in enumerate(cols)}

    start_sig = 300 + offset
    if start_sig + 1 >= max_idx:
        e = pd.Series(dtype=float)
        return e, e, e

    sig_set = set(range(start_sig, max_idx - 1, rebal))
    first_exec = start_sig + 1
    if hold_size is None:
        hold_size = (max(0.0, size[0] - 0.01), min(1.0, size[1] + 0.05))

    cash = 1.0
    shares: dict[str, float] = {}
    last_px: dict[str, float] = {}
    pending_target: dict[str, float] = {}

    nav_list, turn_list, idx_list = [], [], []

    for d_idx in range(first_exec, max_idx):
        d = dates[d_idx]
        mv = {}
        for code, sh in shares.items():
            j = col_idx[code]
            px = c_arr[d_idx, j]
            if np.isfinite(px):
                last_px[code] = float(px)
            mv[code] = sh * last_px[code]
        nav_pre = cash + sum(mv.values())
        traded_val = 0.0

        if (d_idx - 1) in sig_set:
            t = dates[d_idx - 1]
            valid_base = (
                D.seasoned.loc[t]
                & (D.adv20.loc[t] > min_adv)
                & c_df.loc[t].notna()
                & fac_df.loc[t].notna()
            )
            if st_filter:
                valid_base &= (~D.st.loc[t]).fillna(False)

            cp = D.mktcap.loc[t]
            lo_b, hi_b = cp.quantile(size[0]), cp.quantile(size[1])
            buy_pool_mask = valid_base & ((cp >= lo_b) & (cp <= hi_b)).fillna(False)
            if gate_mask_df is not None:
                buy_pool_mask &= gate_mask_df.loc[t].fillna(False)

            # Hold pool (wider size band & skip strict gate unless extreme, wait: keep valid_base & hold_size)
            lo_h, hi_h = cp.quantile(hold_size[0]), cp.quantile(hold_size[1])
            hold_pool_mask = valid_base & ((cp >= lo_h) & (cp <= hi_h)).fillna(False)
            if gate_mask_df is not None:
                hold_pool_mask &= gate_mask_df.loc[t].fillna(False)

            buy_pool = buy_pool_mask[buy_pool_mask].index
            hold_pool = hold_pool_mask[hold_pool_mask].index

            if len(buy_pool) >= n:
                # Rank within hold_pool for retention, and buy_pool for new entries
                scores_hold = fac_df.loc[t, hold_pool].sort_values(ascending=False)
                top_k_set = set(scores_hold.head(k_hold).index)

                # Keep current holdings that are still in top_k_set
                kept = [code for code in shares.keys() if code in top_k_set]
                # If kept > n (rare), keep highest scored
                if len(kept) > n:
                    kept = list(scores_hold.loc[kept].sort_values(ascending=False).head(n).index)

                picks = list(kept)
                cnt_star = sum(1 for c_ in picks if board_of(c_) == "STAR")
                cnt_ind: dict[str, int] = {}
                if ind_map is not None:
                    for c_ in picks:
                        g = ind_map.get(c_, "OTHER")
                        cnt_ind[g] = cnt_ind.get(g, 0) + 1

                if len(picks) < n:
                    ranked_buy = fac_df.loc[t, buy_pool].nlargest(min(len(buy_pool), max(n * 10, 80)))
                    pick_set = set(picks)
                    for code in ranked_buy.index:
                        if code in pick_set:
                            continue
                        if star_cap is not None and board_of(code) == "STAR" and cnt_star >= star_cap:
                            continue
                        if ind_cap is not None and ind_map is not None:
                            g = ind_map.get(code, "OTHER")
                            if cnt_ind.get(g, 0) >= ind_cap:
                                continue
                        picks.append(code)
                        pick_set.add(code)
                        if board_of(code) == "STAR":
                            cnt_star += 1
                        if ind_map is not None:
                            g = ind_map.get(code, "OTHER")
                            cnt_ind[g] = cnt_ind.get(g, 0) + 1
                        if len(picks) == n:
                            break

                if len(picks) == n:
                    target_mv = {code: nav_pre / n for code in picks}
                    pending_target = {}
                    # Sells
                    for code in list(shares.keys()):
                        cur_mv = mv[code]
                        tgt = target_mv.get(code, 0.0)
                        if cur_mv <= tgt + 1e-12:
                            continue
                        # Skip minor weight trims (<20% of slot) if staying in portfolio to avoid unnecessary friction!
                        if tgt > 0 and abs(cur_mv - tgt) / tgt < 0.20:
                            continue
                        j = col_idx[code]
                        px = c_arr[d_idx, j]
                        r_d = ret_arr[d_idx, j]
                        lim_d = lim_arr[d_idx, j]
                        can_sell = (not tradable) or (np.isfinite(px) and (not np.isfinite(r_d) or r_d > -lim_d))
                        if can_sell and np.isfinite(last_px[code]) and last_px[code] > 0:
                            sell_val = cur_mv - tgt
                            shares[code] -= sell_val / last_px[code]
                            if shares[code] <= 1e-12:
                                del shares[code]
                            cash += sell_val * (1.0 - cost)
                            traded_val += sell_val
                        else:
                            pending_target[code] = tgt

                    # Buys
                    buy_orders = []
                    for code in picks:
                        cur_mv = shares.get(code, 0.0) * last_px.get(code, 0.0) if code in shares else 0.0
                        need = target_mv[code] - cur_mv
                        if need <= 1e-12:
                            continue
                        if cur_mv > 0 and need / target_mv[code] < 0.20:
                            continue
                        j = col_idx[code]
                        px = c_arr[d_idx, j]
                        r_d = ret_arr[d_idx, j]
                        lim_d = lim_arr[d_idx, j]
                        can_buy = (np.isfinite(px) and px > 0) and (
                            (not tradable) or (not np.isfinite(r_d) or r_d < lim_d)
                        )
                        if can_buy:
                            buy_orders.append((code, need, float(px)))
                    if buy_orders:
                        total_need = sum(x[1] for x in buy_orders)
                        max_notional = max(0.0, cash / (1.0 + cost))
                        fill_ratio = min(1.0, max_notional / total_need) if total_need > 0 else 0.0
                        for code, need, px in buy_orders:
                            buy_val = need * fill_ratio
                            if buy_val <= 1e-12:
                                continue
                            last_px[code] = px
                            shares[code] = shares.get(code, 0.0) + buy_val / px
                            cash -= buy_val * (1.0 + cost)
                            traded_val += buy_val

        elif pending_target:
            for code in list(pending_target.keys()):
                if code not in shares:
                    del pending_target[code]
                    continue
                j = col_idx[code]
                px = c_arr[d_idx, j]
                r_d = ret_arr[d_idx, j]
                lim_d = lim_arr[d_idx, j]
                if np.isfinite(px) and (not np.isfinite(r_d) or r_d > -lim_d):
                    last_px[code] = float(px)
                    cur_mv = shares[code] * last_px[code]
                    tgt = pending_target[code]
                    if cur_mv > tgt + 1e-12:
                        sell_val = cur_mv - tgt
                        shares[code] -= sell_val / last_px[code]
                        if shares[code] <= 1e-12:
                            del shares[code]
                        cash += sell_val * (1.0 - cost)
                        traded_val += sell_val
                    del pending_target[code]

        nav_post = cash + sum(shares[c_] * last_px[c_] for c_ in shares)
        nav_list.append(nav_post)
        turn_list.append(0.5 * traded_val / nav_pre if nav_pre > 0 else 0.0)
        idx_list.append(d)

    nav_s = pd.Series(nav_list, index=pd.DatetimeIndex(idx_list))
    turn_s = pd.Series(turn_list, index=nav_s.index)
    ret_s = nav_s.pct_change().iloc[1:]
    return ret_s, nav_s, turn_s


def run_buffered_cohorts(D: Data, offsets=(0, 20, 40), **kw):
    navs, turns = [], []
    for off in offsets:
        _, nav, trn = run_buffered_realistic(D, offset=off, **kw)
        if len(nav):
            navs.append(nav.rename(off))
            turns.append(trn.rename(off))
    if not navs:
        e = pd.Series(dtype=float)
        return e, e
    nav_df = pd.concat(navs, axis=1)
    common = nav_df.dropna(how="any").index.min()
    nav_df = nav_df.loc[common:]
    nav_norm = nav_df.div(nav_df.iloc[0])
    port_nav = nav_norm.mean(axis=1)
    port_ret = port_nav.pct_change().iloc[1:]
    w_df = nav_norm.div(nav_norm.sum(axis=1), axis=0)
    turn_df = pd.concat(turns, axis=1).reindex(port_ret.index).fillna(0.0)
    port_turn = (turn_df * w_df.reindex(port_ret.index)).sum(axis=1)
    return port_ret, port_turn


def main():
    t0 = time.time()
    D = Data()
    ind_map = load_industry_dict()
    facs = build_all_factors(D)

    # Precompute cross-sectional ranks of top orthogonal primitives
    r_ami60 = cs_rank(facs["amihud_60"])
    r_ami20 = cs_rank(facs["amihud_20"])
    r_ami5 = cs_rank(facs["amihud_5"])
    r_hl20 = cs_rank(facs["illiq_hl_20"])
    r_tstd = cs_rank(facs["turn_std_20"])
    r_turn = cs_rank(facs["turn_20"])
    r_amt = cs_rank(facs["amt_level_20"])
    r_pv20 = cs_rank(facs["pv_corr_20"])
    r_pv60 = cs_rank(facs["pv_corr_60"])
    r_inrev = cs_rank(facs["in_vol_w_rev_20"])
    r_ovin = cs_rank(facs["ov_in_diff_20"])
    r_idio = cs_rank(facs["idio_vol_60"])
    r_nomax40 = cs_rank(facs["nomax_40"])

    # Hard quality gates (true = keep)
    # Gate A: Drop top 20% lottery stocks (highest 40d max daily return)
    g_nomax = facs["nomax_40"].rank(axis=1, pct=True) >= 0.20
    # Gate B: Drop falling knives (ret60 < -0.15 and ret10 < 0) - from X3
    ret60 = D.c / D.c.shift(60) - 1.0
    ret10 = D.c / D.c.shift(10) - 1.0
    g_knife = ~((ret60 < -0.15) & (ret10 < 0))
    # Gate C: Both nomax & knife
    g_both = g_nomax & g_knife

    # Candidate factor composites (all prior-grounded, no post-hoc weights)
    composites = {
        "F0_ami60": facs["amihud_60"],
        "C1_ami60_tstd": 0.60 * r_ami60 + 0.40 * r_tstd,
        "C2_hl20_tstd": 0.60 * r_hl20 + 0.40 * r_tstd,
        "C3_liq3_tstd": 0.35 * r_ami60 + 0.35 * r_hl20 + 0.30 * r_tstd,
        "C4_liq_tstd_pv60": 0.40 * r_ami60 + 0.30 * r_tstd + 0.30 * r_pv60,
        "C5_liq_tstd_inrev_pv": 0.35 * r_ami60 + 0.25 * r_tstd + 0.20 * r_inrev + 0.20 * r_pv60,
        "C6_ami20_tstd_ovin": 0.45 * r_ami20 + 0.30 * r_tstd + 0.25 * r_ovin,
        "C7_ami5_tstd_inrev": 0.40 * r_ami5 + 0.30 * r_tstd + 0.30 * r_inrev,
        "C8_tstd_idio_pv": 0.40 * r_tstd + 0.30 * r_idio + 0.30 * r_pv60,
    }

    experiments = []
    # Baseline F0
    experiments.append(("BASE_ami60_R60_k15_0212", composites["F0_ami60"], None, 15, 15, 60, (0, 20, 40), (0.02, 0.12), None))
    # Test gates on F0
    experiments.append(("F0_gate_nomax", composites["F0_ami60"], g_nomax, 15, 15, 60, (0, 20, 40), (0.02, 0.12), None))
    experiments.append(("F0_gate_knife", composites["F0_ami60"], g_knife, 15, 15, 60, (0, 20, 40), (0.02, 0.12), None))
    experiments.append(("F0_gate_both_ind3", composites["F0_ami60"], g_both, 15, 15, 60, (0, 20, 40), (0.02, 0.12), 3))

    # Test composites at R=60 (standard) and R=20 with buffer k_hold=45 and k_hold=60
    for cname, fdf in composites.items():
        if cname == "F0_ami60":
            continue
        experiments.append((f"{cname}_R60", fdf, g_nomax, 15, 15, 60, (0, 20, 40), (0.02, 0.12), 3))
        experiments.append((f"{cname}_R20_buf45", fdf, g_nomax, 15, 45, 20, (0, 7, 14), (0.02, 0.12), 3))

    # Test tighter/concentrated N and buffer at R=10/R=20 on top liquidity composites
    for k_h in (35, 50, 70):
        experiments.append((f"C5_R10_buf{k_h}", composites["C5_liq_tstd_inrev_pv"], g_nomax, 15, k_h, 10, (0, 3, 7), (0.02, 0.12), 3))
        experiments.append((f"C4_R20_buf{k_h}_N10", composites["C4_liq_tstd_pv60"], g_nomax, 10, k_h, 20, (0, 7, 14), (0.02, 0.12), 2))
        experiments.append((f"F0_R20_buf{k_h}", composites["F0_ami60"], g_nomax, 15, k_h, 20, (0, 7, 14), (0.02, 0.12), 3))

    # Size band explorations on C4/C5
    for sz, tag_sz in [((0.01, 0.10), "0110"), ((0.02, 0.15), "0215"), ((0.03, 0.20), "0320")]:
        experiments.append((f"C4_R20_buf50_{tag_sz}", composites["C4_liq_tstd_pv60"], g_nomax, 15, 50, 20, (0, 7, 14), sz, 3))
        experiments.append((f"C5_R20_buf50_{tag_sz}", composites["C5_liq_tstd_inrev_pv"], g_nomax, 15, 50, 20, (0, 7, 14), sz, 3))

    # Orthogonal Mid-Large sleeve (0.25~0.80) using C8 + mom_120_20 / idio_vol
    c_large = 0.35 * r_idio + 0.30 * r_tstd + 0.20 * r_pv60 + 0.15 * r_nomax40
    experiments.append(("LARGE_25_80_C8_R20_buf45", c_large, g_nomax, 15, 45, 20, (0, 7, 14), (0.25, 0.80), 2))
    experiments.append(("LARGE_40_100_C8_R60", c_large, g_nomax, 15, 15, 60, (0, 20, 40), (0.40, 1.00), 2))

    print(f"Running {len(experiments)} experiments strictly on Design Set (<= {DESIGN_END})...", flush=True)
    rows = []
    s_ma15_cache = None
    for name, fdf, gate, n_stk, k_h, reb, offs, sz, icap in experiments:
        t1 = time.time()
        r, trn = run_buffered_cohorts(
            D, offsets=offs, fac_df=fdf, gate_mask_df=gate, n=n_stk, k_hold=k_h,
            rebal=reb, size=sz, cost=0.005, star_cap=5, ind_cap=icap, ind_map=ind_map,
            st_filter=True, tradable=True, end_date=DESIGN_END,
        )
        r = r[r.index >= pd.Timestamp(COMMON_START)]
        if len(r) < 500:
            continue
        if s_ma15_cache is None or len(s_ma15_cache) != len(r):
            s_ma15_cache = ma_scale(r, D.idx, ma=15, cut=0.20, hyst=0.020)
        s15 = s_ma15_cache.reindex(r.index).fillna(1.0)
        _, r_cash, _ = evaluate(r, s15, timing_cost=0.005, mode="cash")
        _, r_hdg, _ = evaluate(r, s15, timing_cost=0.0002, mode="hedge", idx_ret=D.idx_ret, basis_ann=0.05)
        ex = r - D.idx_ret.reindex(r.index).fillna(0.0)

        st_raw = stats(r)
        st_cash = stats(r_cash)
        st_hdg = stats(r_hdg)
        st_ex = stats(ex)
        yrs = len(r) / 252.0
        turn_pa = float(trn.reindex(r.index).fillna(0.0).sum() / yrs)
        row = {
            "name": name, "turn_pa": round(turn_pa, 2),
            "raw_ann": st_raw["ann"], "raw_mdd": st_raw["mdd"], "raw_sh": st_raw["sharpe"],
            "cash_ann": st_cash["ann"], "cash_mdd": st_cash["mdd"], "cash_sh": st_cash["sharpe"], "cash_cal": st_cash["calmar"],
            "hdg_ann": st_hdg["ann"], "hdg_mdd": st_hdg["mdd"], "hdg_sh": st_hdg["sharpe"], "hdg_cal": st_hdg["calmar"],
            "ex_ann": st_ex["ann"], "ex_mdd": st_ex["mdd"], "ex_sh": st_ex["sharpe"],
        }
        rows.append(row)
        print(
            f"  {name:26s} ({time.time()-t1:4.1f}s) t={turn_pa:4.1f}x | "
            f"cash={st_cash['ann']*100:5.1f}%/{st_cash['mdd']*100:5.1f}%/Sh{st_cash['sharpe']:4.2f} | "
            f"hdg={st_hdg['ann']*100:5.1f}%/{st_hdg['mdd']*100:5.1f}%/C{st_hdg['calmar']:4.2f} | "
            f"ex={st_ex['ann']*100:5.1f}%/{st_ex['mdd']*100:5.1f}%/Sh{st_ex['sharpe']:4.2f}",
            flush=True,
        )

    df = pd.DataFrame(rows).sort_values("hdg_cal", ascending=False)
    print("\n=== Top 12 by Design Hedge Calmar ===")
    print(df[["name", "turn_pa", "cash_ann", "cash_mdd", "cash_sh", "hdg_ann", "hdg_mdd", "hdg_cal", "ex_ann", "ex_sh"]].head(12).to_string(index=False))

    Path("results/step2_alpha_arch_design.json").write_text(json.dumps(rows, indent=2))
    print(f"\nDone in {time.time()-t0:.1f}s")


if __name__ == "__main__":
    main()
