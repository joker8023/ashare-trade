#!/usr/bin/env python3
"""
针对 SL_AMI_LV_BUF20_P15 / SL_AMI_LV_BUF20_M15 / SL_AMI60_BUF12_P15 的实盘级优化
==============================================================================
测试用户指定的四大风控与增厚收益机制（全部严格 t-1 信号，零未来函数）：
  1) 仓位梯子（Exposure Ladder: 0 / 2 / 3 / 4 只）：
     - LAD_3M  : 微盘指数 vs MA10/MA20/MA60 三均线阶梯（3条全上=4只，2条=3只，1条=2只，0条或5日跌<=-6%=0只）
     - LAD_BEAR: 牛熊分治梯子（站上MA15=4只；破MA15但站上MA60=2只防踏空；双破或5日跌<=-6%=0只熊市空仓）
  2) 个股止损 + 移动止盈（TP/SL，每日基于 t-1 收盘价判定，t 日按实盘可卖条件执行）：
     - TP25_SL10: 单票涨>=+25%止盈换新前排，跌<=-10%止损换新前排
     - TRAIL15_8_SL12: 单票最高浮盈>=+15%后回撤8%移动止盈，跌<=-12%止损
     - TP30_TRAIL15_8_SL12: 综合止盈止损（硬止盈+30% / 移动止盈15%-8% / 止损-12%）
  3) 组合净值回撤梯子（NAV DD Ladder）：组合距60日高点回撤超8%降半仓(2只)，超14%空仓；
  4) 梯子 + 止盈止损联合优化，并强制对三套策略的最优改进版执行：
     - 12年设计集(<=2023-06-30)检验
     - 周一~周五全 5 相位去运气审计
     - 0.4% 翻倍滑点压测（检验止盈止损换手是否经得起真实成本）。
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

from research.f1_lab import Data, ma_scale
from research.f1_v3_hedge_guard import COMMON_START, DESIGN_END, pack_report
from research.ashare_5w_n4 import filter_universe_codes
from research.ashare_5w_n4_v2 import build_microcap_index
from research.ashare_5w_n4_v3 import build_v3_factors, micro_panic_scale


def build_ladder_signals(micro_px: pd.Series, panic_5d: float = -0.06) -> dict[str, np.ndarray]:
    """构建严格 t-1 的目标持股数信号（返回 0 / 2 / 3 / 4 数组）。"""
    n = len(micro_px)
    dummy = pd.Series(0.0, index=micro_px.index)
    s_m10 = ma_scale(dummy, micro_px, ma=10, cut=0.0, hyst=0.010).values
    s_m15 = ma_scale(dummy, micro_px, ma=15, cut=0.0, hyst=0.012).values
    s_m20 = ma_scale(dummy, micro_px, ma=20, cut=0.0, hyst=0.015).values
    s_m60 = ma_scale(dummy, micro_px, ma=60, cut=0.0, hyst=0.020).values
    r5 = (micro_px / micro_px.shift(5) - 1.0).shift(1).fillna(0.0).values

    # 恐慌熔断状态（5日跌 <= -6% 触发，5日涨 >= 0 且站上 MA15 恢复）
    panic = np.zeros(n, dtype=bool)
    in_p = False
    for i in range(n):
        if r5[i] <= panic_5d:
            in_p = True
        elif in_p and r5[i] >= 0.0 and s_m15[i] > 0.5:
            in_p = False
        panic[i] = in_p

    # 原版二档 M15 / P15
    orig_m15 = np.where(s_m15 > 0.5, 4, 0)
    orig_p15 = np.where((s_m15 > 0.5) & (~panic), 4, 0)

    # 梯子1: LAD_3M（MA10 / MA20 / MA60 计分阶梯 + 急跌空仓）
    score = (s_m10 > 0.5).astype(int) + (s_m20 > 0.5).astype(int) + (s_m60 > 0.5).astype(int)
    lad_3m = np.where(panic | (score == 0), 0, np.where(score == 1, 2, np.where(score == 2, 3, 4)))

    # 梯子2: LAD_BEAR（牛市破MA15留2只防踏空，熊市破MA60且破MA15直接空仓 + 急跌空仓）
    lad_bear = np.where(
        panic | ((s_m15 < 0.5) & (s_m60 < 0.5)),
        0,
        np.where(s_m15 > 0.5, 4, 2),
    )

    # 梯子3: LAD_BEAR_STRICT（必须站上MA60且MA15才满仓4只；只站上MA15但还在MA60下方=熊市反弹只给2只；其余空仓）
    lad_bear_strict = np.where(
        panic | (s_m15 < 0.5),
        0,
        np.where(s_m60 > 0.5, 4, 2),
    )

    return {
        "ORIG_M15": orig_m15,
        "ORIG_P15": orig_p15,
        "LAD_3M": lad_3m,
        "LAD_BEAR": lad_bear,
        "LAD_BEAR_STRICT": lad_bear_strict,
    }


def simulate_5w_opt(
    D: Data,
    score_mat: np.ndarray,
    slot_target_arr: np.ndarray,   # 每日目标持股数 0/2/3/4（严格 t-1）
    n_slots: int = 4,
    check_every: int = 5,
    check_offset: int = 0,
    hold_buffer: int = 20,
    size: tuple[float, float] = (0.00, 0.10),
    min_price: float = 2.5,
    max_price: float = 60.0,
    # 止盈止损参数（None 表示关闭）
    stop_loss: float | None = None,          # 如 -0.10 / -0.12
    take_profit: float | None = None,        # 如 +0.25 / +0.30（硬止盈）
    trail_activate: float | None = None,     # 如 +0.15（浮盈超此值开启移动止盈）
    trail_drop: float | None = None,         # 如 -0.08（从持仓最高价回撤此值触发）
    nav_dd_ladder: bool = False,             # 组合60日高点回撤梯子（-8%->2只，-14%->0只）
    slip: float = 0.002,
    init_cash: float = 50000.0,
    mmf_ann: float = 0.02,
) -> tuple[pd.Series, dict]:
    """5 万元纯主板 4 股增强引擎（支持仓位梯子 + 个股止盈止损 + 组合回撤梯子）。"""
    dates = D.dates
    T = len(dates)
    cols = D.c.columns
    univ_mask = filter_universe_codes(cols, allow_cyb=False)

    adj_c = D.c.reindex(index=dates, columns=cols).values
    raw_c = D.p["raw_close"].reindex(index=dates, columns=cols).values
    mcap = D.mktcap.reindex(index=dates, columns=cols).values
    ret = D.ret.reindex(index=dates, columns=cols).values
    amt = D.amount.reindex(index=dates, columns=cols).fillna(0.0).values
    seas = D.seasoned.reindex(index=dates, columns=cols).fillna(False).values
    trad = (amt > 0) & seas & np.isfinite(raw_c) & (raw_c > 0)
    st_mask = D.st.reindex(index=dates, columns=cols).fillna(False).values

    mmf_daily = mmf_ann / 252.0
    comm_rate = 0.00025
    min_comm = 5.0
    stamp_rate = 0.0005

    # 槽位状态: [col_j, shares, entry_adj_px, peak_adj_px] 或 None
    slots: list[list | None] = [None] * n_slots
    cash = init_cash
    nav_hist = np.full(T, init_cash, dtype=float)
    trade_count = 0
    tp_hits = 0
    sl_hits = 0
    start_i = int(np.searchsorted(dates, pd.Timestamp(COMMON_START)))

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
        if valid.sum() < 50:
            return np.array([], dtype=int)
        lo, hi = np.quantile(mc[valid], [size[0], size[1]])
        pool = valid & (mc >= lo) & (mc <= hi)
        idxs = np.where(pool)[0]
        if len(idxs) == 0:
            return idxs
        return idxs[np.argsort(-sc[idxs])]

    for i in range(start_i, T):
        if i > start_i:
            cash *= (1.0 + mmf_daily)
            for s_idx in range(n_slots):
                pos = slots[s_idx]
                if pos is not None:
                    j, sh, ep, pk = pos
                    p_prev = raw_c[i - 1, j]
                    p_now = raw_c[i, j]
                    r_adj = ret[i, j]
                    if np.isfinite(p_prev) and p_prev > 0 and np.isfinite(p_now) and p_now > 0 and np.isfinite(r_adj):
                        ratio = (p_prev * (1.0 + r_adj)) / p_now
                        if abs(ratio - 1.0) > 0.03:
                            sh = max(100, int(round(sh * ratio / 100.0)) * 100)
                            pos[1] = sh

        def cur_equity(t_idx: int) -> float:
            eq = cash
            for pos in slots:
                if pos is not None:
                    j, sh = pos[0], pos[1]
                    px = raw_c[t_idx, j]
                    if not np.isfinite(px) or px <= 0:
                        px = raw_c[t_idx - 1, j] if t_idx > 0 else 0.0
                    eq += sh * (px if np.isfinite(px) else 0.0)
            return eq

        # 1) 目标持股数（严格 t-1）
        active_slots = int(slot_target_arr[i])
        if nav_dd_ladder and i > start_i + 10:
            win_hi = nav_hist[max(start_i, i - 60) : i].max()
            dd_prev = nav_hist[i - 1] / win_hi - 1.0 if win_hi > 0 else 0.0
            if dd_prev <= -0.14:
                active_slots = 0
            elif dd_prev <= -0.08:
                active_slots = min(active_slots, 2)

        sig_i = max(0, i - 1)
        day_num = i - start_i
        is_check_day = (day_num % check_every == check_offset % check_every)

        # 2) 更新每只持仓截至 t-1 收盘的最高复权价，并检查个股止盈止损（严格 t-1 判定，t 日卖出）
        sold_today: set[int] = set()
        if i > start_i:
            for s_idx in range(n_slots):
                pos = slots[s_idx]
                if pos is None:
                    continue
                j, sh, ep, pk = pos
                ap_prev = adj_c[sig_i, j]
                if np.isfinite(ap_prev) and ap_prev > 0:
                    if ap_prev > pk:
                        pk = ap_prev
                        pos[3] = pk
                    pnl = ap_prev / ep - 1.0
                    dd_from_pk = ap_prev / pk - 1.0
                    hit_sl = (stop_loss is not None) and (pnl <= stop_loss)
                    hit_tp = (take_profit is not None) and (pnl >= take_profit)
                    hit_trail = (
                        (trail_activate is not None)
                        and (trail_drop is not None)
                        and ((pk / ep - 1.0) >= trail_activate)
                        and (dd_from_pk <= trail_drop)
                    )
                    if (hit_sl or hit_tp or hit_trail) and can_sell(i, j):
                        val = sh * raw_c[i, j]
                        cash += val - sell_cost(val)
                        trade_count += 1
                        if hit_sl:
                            sl_hits += 1
                        else:
                            tp_hits += 1
                        sold_today.add(j)
                        slots[s_idx] = None

        # 3) 仓位梯子降仓：若当前持仓数 > active_slots，优先卖超出槽位编号的持仓
        for s_idx in range(active_slots, n_slots):
            pos = slots[s_idx]
            if pos is not None and can_sell(i, pos[0]):
                j, sh = pos[0], pos[1]
                val = sh * raw_c[i, j]
                cash += val - sell_cost(val)
                trade_count += 1
                sold_today.add(j)
                slots[s_idx] = None

        # 4) 检查日排名缓冲淘汰 + 空位补仓
        has_empty = any(slots[s_idx] is None for s_idx in range(active_slots))
        if active_slots > 0 and (is_check_day or has_empty):
            ranked = rank_pool(sig_i)
            if len(ranked) > 0:
                keep_set = set(int(x) for x in ranked[:hold_buffer])
                if is_check_day:
                    for s_idx in range(active_slots):
                        pos = slots[s_idx]
                        if pos is not None and (pos[0] not in keep_set):
                            if can_sell(i, pos[0]):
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

    nav_s = pd.Series(nav_hist[start_i:], index=dates[start_i:])
    ret_s = nav_s.pct_change().fillna(0.0)
    return ret_s, {
        "final_rmb": round(float(nav_s.iloc[-1]), 2),
        "trades_per_year": round(trade_count / (len(nav_s) / 252.0), 1),
        "tp_hits": tp_hits,
        "sl_hits": sl_hits,
    }


def main():
    t0 = time.time()
    D = Data()
    asof = str(D.dates.max().date())
    main_mask = filter_universe_codes(D.c.columns, allow_cyb=False)
    micro_px = build_microcap_index(D, main_mask)
    factors = build_v3_factors(D)
    ladders = build_ladder_signals(micro_px, panic_5d=-0.06)
    print(f"数据、因子与仓位梯子构建完成 ({time.time()-t0:.1f}s)", flush=True)

    # 三套目标策略底座
    bases = [
        ("SL_AMI_LV_BUF20_P15", "SL_AMI_LV", 20, "ORIG_P15"),
        ("SL_AMI_LV_BUF20_M15", "SL_AMI_LV", 20, "ORIG_M15"),
        ("SL_AMI60_BUF12_P15",  "SL_AMI60",  12, "ORIG_P15"),
    ]

    # 对每套底座测试 10 种优化插件（梯子 / 止盈止损 / 回撤梯子 / 联合）
    mods = [
        # (mod_name, ladder_override, sl, tp, trail_act, trail_drop, nav_dd)
        ("BASE",               None,              None,  None, None,  None,  False),
        ("LAD_3M",             "LAD_3M",          None,  None, None,  None,  False),
        ("LAD_BEAR",           "LAD_BEAR",        None,  None, None,  None,  False),
        ("LAD_BEAR_STRICT",    "LAD_BEAR_STRICT", None,  None, None,  None,  False),
        ("TP25_SL10",          None,              -0.10, 0.25, None,  None,  False),
        ("TP30_SL12",          None,              -0.12, 0.30, None,  None,  False),
        ("TRAIL15_8_SL12",     None,              -0.12, None, 0.15,  -0.08, False),
        ("TP25_TRAIL15_8_SL10",None,              -0.10, 0.25, 0.15,  -0.08, False),
        ("NAV_DD_LAD",         None,              None,  None, None,  None,  True),
        ("LAD_BEAR+TP25_SL10", "LAD_BEAR",        -0.10, 0.25, None,  None,  False),
        ("LAD_BEAR+TRAIL15_8", "LAD_BEAR",        -0.12, None, 0.15,  -0.08, False),
        ("LAD_3M+TP25_SL10",   "LAD_3M",          -0.10, 0.25, None,  None,  False),
        ("LAD_3M+TRAIL15_8",   "LAD_3M",          -0.12, None, 0.15,  -0.08, False),
    ]

    all_out = {}
    for bname, fname, buf, orig_lad in bases:
        print(f"\n================ 优化测试: {bname} ================", flush=True)
        rows = []
        for mname, lad_ov, sl, tp, ta, td, ndd in mods:
            # 避免 M15 重复测同梯子时混淆，保留全量方便对比
            tarr = ladders[lad_ov if lad_ov is not None else orig_lad]
            # 直接用 5 相位中位数评估（彻底防单相位假象）
            p_anns, p_mdds, o_anns, o_mdds, d_anns, d_mdds, d_cals = [], [], [], [], [], [], []
            phase_reps, metas = [], []
            for off in range(5):
                rs, meta = simulate_5w_opt(
                    D, factors[fname], tarr, n_slots=4, check_every=5, check_offset=off,
                    hold_buffer=buf, stop_loss=sl, take_profit=tp,
                    trail_activate=ta, trail_drop=td, nav_dd_ladder=ndd, slip=0.002,
                )
                pr = pack_report(rs, asof)
                d_anns.append(pr["design"]["ann"]); d_mdds.append(pr["design"]["mdd"]); d_cals.append(pr["design"]["calmar"])
                o_anns.append(pr["oos_2307"]["ann"]); o_mdds.append(pr["oos_2307"]["mdd"])
                p_anns.append(pr["p22_26"]["ann"]); p_mdds.append(pr["p22_26"]["mdd"])
                phase_reps.append(pr); metas.append(meta)

            # 0.4% 严苛滑点压测（off=0）
            rs4, _ = simulate_5w_opt(
                D, factors[fname], tarr, n_slots=4, check_every=5, check_offset=0,
                hold_buffer=buf, stop_loss=sl, take_profit=tp,
                trail_activate=ta, trail_drop=td, nav_dd_ladder=ndd, slip=0.004,
            )
            rep4 = pack_report(rs4, asof)

            yr_med = {
                yr: (
                    float(np.median([next(y["ret"] for y in pr["yearly"] if y["year"] == yr) for pr in phase_reps])),
                    float(np.median([next(y["mdd"] for y in pr["yearly"] if y["year"] == yr) for pr in phase_reps])),
                )
                for yr in range(2022, 2027)
            }
            tr_med = {
                w: (
                    float(np.median([next(t["ret"] for t in pr["trailing"] if t["window"] == w) for pr in phase_reps])),
                    float(np.median([next(t["mdd"] for t in pr["trailing"] if t["window"] == w) for pr in phase_reps])),
                )
                for w in ("1m", "3m", "6m", "1y", "2y", "3y")
            }
            eq_med = 50000.0
            for yr in range(2022, 2027):
                eq_med *= (1.0 + yr_med[yr][0])

            row = {
                "mod": mname,
                "trades_yr": round(float(np.median([m["trades_per_year"] for m in metas])), 1),
                "design_ann": float(np.median(d_anns)),
                "design_mdd": float(np.median(d_mdds)),
                "design_cal": float(np.median(d_cals)),
                "oos_ann": float(np.median(o_anns)),
                "oos_mdd": float(np.median(o_mdds)),
                "p22_26_ann": float(np.median(p_anns)),
                "p22_26_ann_range": [float(min(p_anns)), float(max(p_anns))],
                "p22_26_mdd": float(np.median(p_mdds)),
                "p22_26_mdd_range": [float(min(p_mdds)), float(max(p_mdds))],
                "slip04_ann": float(rep4["p22_26"]["ann"]),
                "slip04_mdd": float(rep4["p22_26"]["mdd"]),
                "eq5w_22_26": round(eq_med, 0),
                "yearly_med": {str(k): {"ret": v[0], "mdd": v[1]} for k, v in yr_med.items()},
                "trailing_med": {k: {"ret": v[0], "mdd": v[1]} for k, v in tr_med.items()},
            }
            rows.append(row)
            yr_str = " ".join(f"{yr%100}:{yr_med[yr][0]*100:+.0f}%/{yr_med[yr][1]*100:.0f}%" for yr in range(2022, 2027))
            print(
                f"  {mname:20s} ({row['trades_yr']:4.0f}笔) | "
                f"设计 {row['design_ann']*100:4.1f}%/{row['design_mdd']*100:5.1f}%/C{row['design_cal']:.2f} | "
                f"OOS {row['oos_ann']*100:4.1f}%/{row['oos_mdd']*100:5.1f}% | "
                f"22-26 {row['p22_26_ann']*100:4.1f}%/{row['p22_26_mdd']*100:5.1f}% (0.4%:{row['slip04_ann']*100:4.1f}%) | "
                f"5万->{eq_med/10000:4.1f}万 | {yr_str}",
                flush=True,
            )
        all_out[bname] = rows

    out_path = ROOT / "results" / f"ashare_5w_n4_opt_{asof.replace('-', '')}.json"
    out_path.write_text(json.dumps({"asof": asof, "results": all_out}, ensure_ascii=False, indent=2, default=float))
    print(f"\n已保存: {out_path} (总耗时 {time.time()-t0:.1f}s)", flush=True)


if __name__ == "__main__":
    main()
