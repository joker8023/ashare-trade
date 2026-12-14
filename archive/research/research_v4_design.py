#!/usr/bin/env python3
"""
V4 研究 Stage 1：严格在设计集 (2011-09-27 ~ 2023-06-30) 上检验：
  1) 停牌与流动性卫生过滤 (trad20 >= 18 / adv20 >= 3M/5M) 对消除停牌黑洞与真实回撤的作用
  2) 因子结构改进 (SL_AMI60 vs 下行波动 downvol / MAX20 / 低换手 / 换手波动 / Amihud20)
  3) 池大小 size (0~8% vs 0~10%)、持股数 N (3 vs 4)、缓冲带 BUF (10/12/15)、检查频率 (3/5)
全部同时输出「原引擎 simulate_5w_opt」与「修复停牌估值 sim_clean」的 5 相位中位数。
严格禁止查看 OOS (2023-07-01~2026-12-09) 结果做筛选！
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from research.f1_lab import Data, slice_stats
from research.f1_v3_hedge_guard import COMMON_START, DESIGN_END
from research.ashare_5w_n4 import filter_universe_codes
from research.ashare_5w_n4_v2 import build_microcap_index
from research.ashare_5w_n4_opt import build_ladder_signals, simulate_5w_opt


def build_v4_factors(D: Data) -> dict[str, np.ndarray]:
    dates, cols = D.dates, D.c.columns
    c = D.c.reindex(index=dates, columns=cols)
    ret = D.ret.reindex(index=dates, columns=cols)
    amt = D.amount.reindex(index=dates, columns=cols).replace(0, np.nan)
    mcap = D.mktcap.reindex(index=dates, columns=cols).replace(0, np.nan)
    raw_c = D.p["raw_close"].reindex(index=dates, columns=cols).replace(0, np.nan)

    r_size = (-np.log(mcap)).rank(axis=1, pct=True)
    r_lowpx = (-np.log(raw_c)).rank(axis=1, pct=True)
    r_ami60 = D.fac.reindex(index=dates, columns=cols).rank(axis=1, pct=True)
    r_ami20 = ((ret.abs() / amt).rolling(20, min_periods=10).mean()).rank(axis=1, pct=True)

    # 下行波动率（仅惩罚负收益波动，不惩罚向上爆发）
    neg_ret = ret.where(ret < 0)
    r_downvol20 = (-neg_ret.rolling(20, min_periods=5).std()).rank(axis=1, pct=True)
    r_lowvol20 = (-ret.rolling(20, min_periods=10).std()).rank(axis=1, pct=True)

    # MAX 效应（惩罚近期脉冲妖股）
    r_nomax20 = (-ret.rolling(20, min_periods=10).max()).rank(axis=1, pct=True)

    # 低换手 & 换手稳定性
    turn = (amt / mcap).clip(0, 1.0)
    r_lowturn = (-turn.rolling(20, min_periods=10).mean()).rank(axis=1, pct=True)
    r_turnstd = (-turn.rolling(20, min_periods=10).std()).rank(axis=1, pct=True)

    return {
        "SL_AMI60": (0.45 * r_size + 0.25 * r_lowpx + 0.30 * r_ami60).values,
        "SL_AMI_LV": (0.40 * r_size + 0.20 * r_lowpx + 0.25 * r_ami60 + 0.15 * r_lowvol20).values,
        "SL_AMI_DV15": (0.40 * r_size + 0.20 * r_lowpx + 0.25 * r_ami60 + 0.15 * r_downvol20).values,
        "SL_AMI_DV10": (0.42 * r_size + 0.23 * r_lowpx + 0.25 * r_ami60 + 0.10 * r_downvol20).values,
        "SL_AMI_MAX10": (0.42 * r_size + 0.23 * r_lowpx + 0.25 * r_ami60 + 0.10 * r_nomax20).values,
        "SL_AMI_LT10": (0.42 * r_size + 0.23 * r_lowpx + 0.25 * r_ami60 + 0.10 * r_lowturn).values,
        "SL_AMI_TS10": (0.42 * r_size + 0.23 * r_lowpx + 0.25 * r_ami60 + 0.10 * r_turnstd).values,
        "SL_AMI60_20": (0.45 * r_size + 0.25 * r_lowpx + 0.15 * r_ami60 + 0.15 * r_ami20).values,
        "SL50_PX20_AMI30": (0.50 * r_size + 0.20 * r_lowpx + 0.30 * r_ami60).values,
    }


def sim_v4(
    D: Data,
    score_mat: np.ndarray,
    slot_target_arr: np.ndarray,
    n_slots: int = 4,
    check_every: int = 5,
    check_offset: int = 0,
    hold_buffer: int = 12,
    size: tuple[float, float] = (0.00, 0.10),
    min_price: float = 2.5,
    max_price: float = 60.0,
    min_trad20: int = 0,        # 过去20日至少交易天数（18/20 可过滤近期频繁停牌股）
    min_adv20: float = 0.0,     # 过去20日均成交额下限（如 3e6 / 5e6）
    stop_loss: float | None = None,
    take_profit: float | None = None,
    clean_val: bool = True,     # True: 停牌沿用 last_px；False: 原 simulate_5w_opt 口径
    slip: float = 0.002,
    init_cash: float = 50000.0,
    mmf_ann: float = 0.02,
) -> tuple[pd.Series, dict]:
    dates = D.dates
    T = len(dates)
    cols = D.c.columns
    univ_mask = filter_universe_codes(cols, allow_cyb=False)

    adj_c = D.c.reindex(index=dates, columns=cols).values
    raw_c_df = D.p["raw_close"].reindex(index=dates, columns=cols)
    raw_c = raw_c_df.values
    raw_c_ff = raw_c_df.ffill().values if clean_val else raw_c
    mcap = D.mktcap.reindex(index=dates, columns=cols).values
    ret = D.ret.reindex(index=dates, columns=cols).values
    amt_df = D.amount.reindex(index=dates, columns=cols).fillna(0.0)
    amt = amt_df.values
    seas = D.seasoned.reindex(index=dates, columns=cols).fillna(False).values
    trad = (amt > 0) & seas & np.isfinite(raw_c) & (raw_c > 0)
    st_mask = D.st.reindex(index=dates, columns=cols).fillna(False).values

    trad20_cnt = pd.DataFrame(trad, index=dates, columns=cols).rolling(20, min_periods=1).sum().values
    adv20 = amt_df.rolling(20, min_periods=10).mean().values

    mmf_daily = mmf_ann / 252.0
    comm_rate = 0.00025
    min_comm = 5.0
    stamp_rate = 0.0005

    slots: list[list | None] = [None] * n_slots
    cash = init_cash
    nav_hist = np.full(T, init_cash, dtype=float)
    trade_count = 0
    start_i = int(np.searchsorted(dates, pd.Timestamp(COMMON_START)))
    end_design_i = int(np.searchsorted(dates, pd.Timestamp(DESIGN_END), side="right"))

    def buy_cost(val: float) -> float:
        return max(min_comm, val * comm_rate) + val * slip

    def sell_cost(val: float) -> float:
        return max(min_comm, val * comm_rate) + val * (stamp_rate + slip)

    def can_sell(t_idx: int, col_j: int) -> bool:
        r = ret[t_idx, col_j]
        if np.isnan(raw_c[t_idx, col_j]) or raw_c[t_idx, col_j] <= 0:
            return False
        if not np.isnan(r) and r <= -0.095:
            return False
        return bool(trad[t_idx, col_j])

    def rank_pool(sig_i: int) -> np.ndarray:
        mc = mcap[sig_i]
        sc = score_mat[sig_i]
        rc = raw_c[sig_i]
        valid = (
            univ_mask
            & (~st_mask[sig_i])
            & seas[sig_i]
            & np.isfinite(mc) & (mc > 0)
            & np.isfinite(sc)
            & np.isfinite(rc) & (rc >= min_price) & (rc <= max_price)
        )
        if min_trad20 > 0:
            valid = valid & (trad20_cnt[sig_i] >= min_trad20)
        if min_adv20 > 0:
            valid = valid & np.isfinite(adv20[sig_i]) & (adv20[sig_i] >= min_adv20)
        if valid.sum() < 50:
            return np.array([], dtype=int)
        lo, hi = np.quantile(mc[valid], [size[0], size[1]])
        idxs = np.where(valid & (mc >= lo) & (mc <= hi))[0]
        if len(idxs) == 0:
            return idxs
        return idxs[np.argsort(-sc[idxs])]

    for i in range(start_i, end_design_i):
        if i > start_i:
            cash *= (1.0 + mmf_daily)
            for pos in slots:
                if pos is not None:
                    j, sh, ep, pk = pos
                    p_prev, p_now, r_adj = raw_c[i - 1, j], raw_c[i, j], ret[i, j]
                    if np.isfinite(p_prev) and p_prev > 0 and np.isfinite(p_now) and p_now > 0 and np.isfinite(r_adj):
                        ratio = (p_prev * (1.0 + r_adj)) / p_now
                        if abs(ratio - 1.0) > 0.03:
                            pos[1] = max(100, int(round(sh * ratio / 100.0)) * 100)

        def cur_equity(t_idx: int) -> float:
            eq = cash
            for pos in slots:
                if pos is not None:
                    j, sh = pos[0], pos[1]
                    if clean_val:
                        px = raw_c_ff[t_idx, j]
                    else:
                        px = raw_c[t_idx, j]
                        if not np.isfinite(px) or px <= 0:
                            px = raw_c[t_idx - 1, j] if t_idx > 0 else 0.0
                    eq += sh * (px if np.isfinite(px) and px > 0 else 0.0)
            return eq

        active_slots = int(slot_target_arr[i])
        sig_i = max(0, i - 1)
        is_check_day = ((i - start_i) % check_every == check_offset % check_every)
        sold_today: set[int] = set()

        if i > start_i and (stop_loss is not None or take_profit is not None):
            for s_idx in range(n_slots):
                pos = slots[s_idx]
                if pos is None:
                    continue
                j, sh, ep, pk = pos
                ap_prev = adj_c[sig_i, j]
                if np.isfinite(ap_prev) and ap_prev > 0:
                    pnl = ap_prev / ep - 1.0
                    hit_sl = (stop_loss is not None) and (pnl <= stop_loss)
                    hit_tp = (take_profit is not None) and (pnl >= take_profit)
                    if (hit_sl or hit_tp) and can_sell(i, j):
                        val = sh * raw_c[i, j]
                        cash += val - sell_cost(val)
                        trade_count += 1
                        sold_today.add(j)
                        slots[s_idx] = None

        for s_idx in range(active_slots, n_slots):
            pos = slots[s_idx]
            if pos is not None and can_sell(i, pos[0]):
                j, sh = pos[0], pos[1]
                val = sh * raw_c[i, j]
                cash += val - sell_cost(val)
                trade_count += 1
                sold_today.add(j)
                slots[s_idx] = None

        has_empty = any(slots[s_idx] is None for s_idx in range(active_slots))
        if active_slots > 0 and (is_check_day or has_empty):
            ranked = rank_pool(sig_i)
            if len(ranked) > 0:
                keep_set = set(int(x) for x in ranked[:hold_buffer])
                if is_check_day:
                    for s_idx in range(active_slots):
                        pos = slots[s_idx]
                        if pos is not None and (pos[0] not in keep_set) and can_sell(i, pos[0]):
                            j, sh = pos[0], pos[1]
                            val = sh * raw_c[i, j]
                            cash += val - sell_cost(val)
                            trade_count += 1
                            sold_today.add(j)
                            slots[s_idx] = None
                need = [s_idx for s_idx in range(active_slots) if slots[s_idx] is None]
                if need and cash > 1500.0:
                    eq_now = cur_equity(i)
                    held = {p[0] for p in slots if p is not None} | sold_today
                    rc_exec = raw_c[i]
                    r_exec = ret[i]
                    cands = [
                        int(j) for j in ranked[:40]
                        if (int(j) not in held)
                        and trad[i, j]
                        and np.isfinite(rc_exec[j]) and (min_price <= rc_exec[j] <= max_price)
                        and (np.isnan(r_exec[j]) or r_exec[j] < 0.095)
                    ]
                    cand_iter = iter(cands)
                    for idx_k, s_idx in enumerate(need):
                        rem = len(need) - idx_k
                        budget = min(eq_now / n_slots, cash / max(1, rem))
                        for j in cand_iter:
                            px = rc_exec[j]
                            max_sh = int((budget * 0.992) // (px * 100.0)) * 100
                            if max_sh >= 100:
                                val = max_sh * px
                                fee = buy_cost(val)
                                if val + fee <= cash:
                                    cash -= (val + fee)
                                    trade_count += 1
                                    ap_entry = adj_c[i, j]
                                    if not np.isfinite(ap_entry) or ap_entry <= 0:
                                        ap_entry = px
                                    slots[s_idx] = [j, max_sh, float(ap_entry), float(ap_entry)]
                                    held.add(j)
                                    break
        nav_hist[i] = cur_equity(i)

    nav_s = pd.Series(nav_hist[start_i:end_design_i], index=dates[start_i:end_design_i])
    ret_s = nav_s.pct_change().fillna(0.0)
    return ret_s, {"trades_yr": trade_count / (len(nav_s) / 252.0)}


def eval_design_5p(D, fm, tarr, **kw):
    anns_c, mdds_c, cals_c = [], [], []
    anns_o, mdds_o = [], []
    trs = []
    for off in range(5):
        rs_c, m_c = sim_v4(D, fm, tarr, check_offset=off, clean_val=True, **kw)
        st_c = slice_stats(rs_c, COMMON_START, DESIGN_END)
        anns_c.append(st_c["ann"]); mdds_c.append(st_c["mdd"]); cals_c.append(st_c["calmar"]); trs.append(m_c["trades_yr"])
        rs_o, _ = sim_v4(D, fm, tarr, check_offset=off, clean_val=False, **kw)
        st_o = slice_stats(rs_o, COMMON_START, DESIGN_END)
        anns_o.append(st_o["ann"]); mdds_o.append(st_o["mdd"])
    return (
        float(np.median(anns_c)), float(np.median(mdds_c)), float(np.median(cals_c)),
        float(np.median(anns_o)), float(np.median(mdds_o)), float(np.median(trs))
    )


def main():
    t0 = time.time()
    D = Data()
    main_mask = filter_universe_codes(D.c.columns, allow_cyb=False)
    micro_px = build_microcap_index(D, main_mask)
    factors = build_v4_factors(D)
    ladders = build_ladder_signals(micro_px, panic_5d=-0.06)
    t_p15 = ladders["ORIG_P15"]
    print(f"加载完成 ({time.time()-t0:.1f}s)", flush=True)

    tests = [
        # 基准参照 S2 (SL_AMI60_BUF12_P15)
        ("BASE_AMI60_B12",        "SL_AMI60",      4, 5, 12, (0.00, 0.10), 0,  0.0),
        # 1) 停牌与流动性卫生
        ("HYG_T18_A3M",           "SL_AMI60",      4, 5, 12, (0.00, 0.10), 18, 3e6),
        ("HYG_T20_A5M",           "SL_AMI60",      4, 5, 12, (0.00, 0.10), 20, 5e6),
        ("HYG_T20_A3M",           "SL_AMI60",      4, 5, 12, (0.00, 0.10), 20, 3e6),
        ("HYG_T18_A5M_sz08",      "SL_AMI60",      4, 5, 12, (0.00, 0.08), 18, 5e6),
        # 2) 因子结构检验 (在 T18_A3M 卫生池上)
        ("F_DV15_B15",            "SL_AMI_DV15",   4, 5, 15, (0.00, 0.10), 18, 3e6),
        ("F_DV10_B12",            "SL_AMI_DV10",   4, 5, 12, (0.00, 0.10), 18, 3e6),
        ("F_MAX10_B12",           "SL_AMI_MAX10",  4, 5, 12, (0.00, 0.10), 18, 3e6),
        ("F_LT10_B12",            "SL_AMI_LT10",   4, 5, 12, (0.00, 0.10), 18, 3e6),
        ("F_TS10_B12",            "SL_AMI_TS10",   4, 5, 12, (0.00, 0.10), 18, 3e6),
        ("F_AMI6020_B12",         "SL_AMI60_20",   4, 5, 12, (0.00, 0.10), 18, 3e6),
        ("F_SL50_B12",            "SL50_PX20_AMI30",4,5, 12, (0.00, 0.10), 18, 3e6),
        # 3) N=3 vs N=4 / size=(0, 0.08) / chk=3
        ("N4_sz08_B12_chk5",      "SL_AMI60",      4, 5, 12, (0.00, 0.08), 18, 3e6),
        ("N4_sz08_B15_chk3",      "SL_AMI60",      4, 3, 15, (0.00, 0.08), 18, 3e6),
        ("N3_sz08_B10_chk5",      "SL_AMI60",      3, 5, 10, (0.00, 0.08), 18, 3e6),
        ("N3_DV10_sz08_B10",      "SL_AMI_DV10",   3, 5, 10, (0.00, 0.08), 18, 3e6),
    ]

    print("\n=== Stage 1: 设计集 (2011-09-27 ~ 2023-06-30) 5相位中位数 ===", flush=True)
    for name, fn, ns, chk, buf, sz, mt20, ma20 in tests:
        ac, mc, cc, ao, mo, tr = eval_design_5p(
            D, factors[fn], t_p15,
            n_slots=ns, check_every=chk, hold_buffer=buf, size=sz,
            min_trad20=mt20, min_adv20=ma20,
        )
        print(
            f"  {name:20s} ({tr:4.0f}笔) | clean: {ac*100:5.1f}% / {mc*100:5.1f}% / C{cc:.2f} | "
            f"orig: {ao*100:5.1f}% / {mo*100:5.1f}%",
            flush=True,
        )


if __name__ == "__main__":
    main()
