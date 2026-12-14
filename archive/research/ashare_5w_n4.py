#!/usr/bin/env python3
"""
5 万元本金、最多 4 只持股（N<=4）纯 A 股现券真实整手回测研究
===========================================================
严格匹配 5 万散户实盘约束：
  - 初始本金 50,000 元，严格 100 股整数倍（raw_close 真实价格）撮合，绝无碎股；
  - 严格禁用科创板(688xxx)与北交所(8xx/4xx/920xxx)（5万账户无权限）；
    同时分别实测「纯主板(00/60)」与「主板+创业板(00/60/300)」；
  - 过滤 ST、停牌、涨跌停无法成交，并限制买入价 <= 60 元（确保单票 12,500 元可顺畅买整手）；
  - 精确计入散户真实费用：佣金万2.5（最低5元/笔）+ 卖出印花税0.05% + 单边滑点0.2%（并做0.4%压测）；
  - 仓位档位（0% / 50% / 100%）：50% 仓位时仅持有 2 只股票（而非把 4 只各砍半），彻底避免整手尴尬与最低佣金损耗；
  - 闲置现金按货基(511880 / 2%年化)计息；
  - 多相位去运气审计 + 严格样本内(<=2023-06-30) / 样本外(2023-07-01~2026-12-09)分离。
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

from research.f1_lab import Data, ma_scale, survivorship_stress
from research.f1_v3_hedge_guard import COMMON_START, DESIGN_END, pack_report


def filter_universe_codes(cols: pd.Index, allow_cyb: bool = False) -> np.ndarray:
    """5 万账户可买标的掩码：严禁 688/8xx/4xx/920；可选是否允许 300 创业板。"""
    mask = np.zeros(len(cols), dtype=bool)
    for j, c in enumerate(cols):
        s = str(c)
        if s.startswith(("688", "689", "8", "4", "920")):
            continue
        if (not allow_cyb) and s.startswith(("300", "301")):
            continue
        mask[j] = True
    return mask


def simulate_5w_n4(
    D: Data,
    slot_offsets: tuple[int, ...],
    rebal: int,
    size: tuple[float, float] = (0.02, 0.12),
    allow_cyb: bool = False,
    timing: str = "DUAL30",   # "NONE", "IDX30", "DUAL30"
    slip: float = 0.002,
    init_cash: float = 50000.0,
    max_price: float = 60.0,
    mmf_ann: float = 0.02,
) -> tuple[pd.Series, dict]:
    """
    真实 5 万元整手（100股）日度撮合引擎，最多持有 len(slot_offsets) 只股票（N<=4）。
    - slot_offsets 长度即最大持股数（如 (0,15,30,45) 表示 4 槽位错峰轮动，每 15 天换 1 只）；
    - 决策严格基于 t-1 日收盘数据，在 t 日收盘/次日按 raw_close 撮合（此处统一在 t 日用 t-1 信号、t 日收盘价成交，
      等价于 t 日盘尾信号不偷看未来，且收益率用复权价 close[t]/close[t-1]-1 精确处理除权除息）。
    """
    dates = D.dates
    T = len(dates)
    cols = D.p["close"].columns
    n_slots = len(slot_offsets)
    assert n_slots <= 4

    univ_mask = filter_universe_codes(cols, allow_cyb=allow_cyb)
    adj_c = D.c.values
    raw_c = D.p["raw_close"].reindex(index=dates, columns=cols).values
    fac = D.fac.reindex(index=dates, columns=cols).values
    mcap = D.mktcap.reindex(index=dates, columns=cols).values
    ret = D.ret.reindex(index=dates, columns=cols).values
    amt = D.amount.reindex(index=dates, columns=cols).fillna(0.0).values
    seas = D.seasoned.reindex(index=dates, columns=cols).fillna(False).values
    trad = (amt > 0) & seas & np.isfinite(raw_c) & (raw_c > 0)
    st_mask = D.st.reindex(index=dates, columns=cols).fillna(False).values

    # 预计算 000852 MA30 信号（严格 t-1）
    dummy = pd.Series(0.0, index=dates)
    s_idx30 = ma_scale(dummy, D.idx, ma=30, cut=0.0, hyst=0.020).values

    # 预计算每日横截面市值分位上下界
    # 为加速：只在可能触发调仓的日期算选股排名
    mmf_daily = mmf_ann / 252.0
    comm_rate = 0.00025
    min_comm = 5.0
    stamp_rate = 0.0005

    # 状态：每个槽位存 (col_idx, shares) 或 None
    slots: list[tuple[int, int] | None] = [None] * n_slots
    cash = init_cash
    nav_hist = np.full(T, init_cash, dtype=float)
    nav_state = 1.0  # 自身净值 MA30 滞回状态
    trade_count = 0
    total_fee = 0.0

    # 找到 COMMON_START 起始索引，之前保持现金不动，确保 5 万本金从 2011-09-27 开始计
    start_i = int(np.searchsorted(dates, pd.Timestamp(COMMON_START)))

    def buy_cost(val: float) -> float:
        return max(min_comm, val * comm_rate) + val * slip

    def sell_cost(val: float) -> float:
        return max(min_comm, val * comm_rate) + val * (stamp_rate + slip)

    def can_sell(t_idx: int, col_j: int) -> bool:
        r = ret[t_idx, col_j]
        if np.isnan(raw_c[t_idx, col_j]) or raw_c[t_idx, col_j] <= 0:
            return False
        if not np.isnan(r) and r <= -0.095:  # 跌停卖不出
            return False
        return bool(trad[t_idx, col_j])

    def pick_candidates(sig_i: int, exec_i: int, exclude: set[int], k: int) -> list[int]:
        mc = mcap[sig_i]
        valid = univ_mask & (~st_mask[sig_i]) & np.isfinite(mc) & (mc > 0) & np.isfinite(fac[sig_i])
        if valid.sum() < 50:
            return []
        lo, hi = np.quantile(mc[valid], [size[0], size[1]])
        pool = valid & (mc >= lo) & (mc <= hi)
        # 过滤执行日不可买（涨停/停牌/价格>max_price）
        rc_exec = raw_c[exec_i]
        r_exec = ret[exec_i]
        buyable = (
            pool
            & trad[exec_i]
            & np.isfinite(rc_exec)
            & (rc_exec > 1.0)
            & (rc_exec <= max_price)
            & (np.isnan(r_exec) | (r_exec < 0.095))
        )
        idxs = np.where(buyable)[0]
        if len(idxs) == 0:
            return []
        scores = fac[sig_i, idxs]
        order = np.argsort(-scores)  # Amihud 越大越靠前
        picked = []
        for idx in idxs[order]:
            if int(idx) not in exclude:
                picked.append(int(idx))
                if len(picked) >= k:
                    break
        return picked

    for i in range(start_i, T):
        # 1) 按当日复权涨跌幅更新持仓市值（精确处理分红送转）
        #    同时把闲置现金按货基计息
        if i > start_i:
            cash *= (1.0 + mmf_daily)
            # 若股票除权导致 raw_close 跳变，按 adj_close 收益同步调整等效股数
            for s_idx in range(n_slots):
                pos = slots[s_idx]
                if pos is not None:
                    j, sh = pos
                    p_prev = raw_c[i - 1, j]
                    p_now = raw_c[i, j]
                    r_adj = ret[i, j]
                    if np.isfinite(p_prev) and p_prev > 0 and np.isfinite(p_now) and p_now > 0 and np.isfinite(r_adj):
                        # 若发生送转股/除权，保持真实市值 = prev_val * (1 + r_adj)
                        ratio = (p_prev * (1.0 + r_adj)) / p_now
                        if abs(ratio - 1.0) > 0.03:
                            sh = max(100, int(round(sh * ratio / 100.0)) * 100)
                            slots[s_idx] = (j, sh)

        # 计算盘前/当日估值（用当日 raw_c，若停牌用最近有效价）
        def cur_equity(t_idx: int) -> float:
            eq = cash
            for pos in slots:
                if pos is not None:
                    j, sh = pos
                    px = raw_c[t_idx, j]
                    if not np.isfinite(px) or px <= 0:
                        px = raw_c[t_idx - 1, j] if t_idx > 0 else 0.0
                    eq += sh * (px if np.isfinite(px) else 0.0)
            return eq

        # 2) 用严格 t-1 信号计算目标活跃槽位数（0 / 2 / 4）
        if i == start_i:
            active_slots = n_slots
        else:
            # 更新自身净值 MA30 状态（严格用 <= i-1 的 nav_hist）
            if i - start_i >= 30:
                nv_prev = nav_hist[i - 1]
                mv_prev = nav_hist[i - 30 : i].mean()
                if nav_state > 0.5 and nv_prev < mv_prev * (1.0 - 0.015):
                    nav_state = 0.0
                elif nav_state <= 0.5 and nv_prev > mv_prev * (1.0 + 0.015):
                    nav_state = 1.0

            if timing == "NONE":
                target_frac = 1.0
            elif timing == "IDX30":
                target_frac = float(s_idx30[i])
            elif timing == "DUAL30":
                target_frac = 0.5 * float(s_idx30[i]) + 0.5 * nav_state
            else:
                target_frac = 1.0

            if target_frac >= 0.75:
                active_slots = n_slots
            elif target_frac >= 0.25:
                active_slots = max(1, n_slots // 2)
            else:
                active_slots = 0

        # 3) 先执行卖出（超出 active_slots 的槽位，或到达换仓日的槽位）
        day_num = i - start_i
        sig_i = max(0, i - 1)
        need_refill = []

        for s_idx in range(n_slots):
            pos = slots[s_idx]
            is_active = s_idx < active_slots
            is_rebal_day = (day_num % rebal == slot_offsets[s_idx] % rebal)

            if not is_active:
                if pos is not None and can_sell(i, pos[0]):
                    j, sh = pos
                    val = sh * raw_c[i, j]
                    fee = sell_cost(val)
                    cash += val - fee
                    total_fee += fee
                    trade_count += 1
                    slots[s_idx] = None
            else:
                if pos is None:
                    need_refill.append(s_idx)
                elif is_rebal_day:
                    if can_sell(i, pos[0]):
                        j, sh = pos
                        val = sh * raw_c[i, j]
                        fee = sell_cost(val)
                        cash += val - fee
                        total_fee += fee
                        trade_count += 1
                        slots[s_idx] = None
                        need_refill.append(s_idx)

        # 4) 执行买入补仓（每只目标资金 = 当前总权益 / n_slots，不超过可用现金）
        if need_refill and cash > 1500.0:
            eq_now = cur_equity(i)
            held = {p[0] for p in slots if p is not None}
            cands = pick_candidates(sig_i, i, exclude=held, k=len(need_refill) + 8)
            cand_iter = iter(cands)
            for s_idx in need_refill:
                # 均分可用现金给剩余待买槽位，上限为 eq_now / n_slots
                rem = len(need_refill) - need_refill.index(s_idx)
                budget = min(eq_now / n_slots, cash / max(1, rem))
                bought = False
                for j in cand_iter:
                    px = raw_c[i, j]
                    if not np.isfinite(px) or px <= 0:
                        continue
                    # 留出买入手续费与滑点空间
                    max_sh = int((budget * 0.992) // (px * 100.0)) * 100
                    if max_sh >= 100:
                        val = max_sh * px
                        fee = buy_cost(val)
                        if val + fee <= cash:
                            cash -= (val + fee)
                            total_fee += fee
                            trade_count += 1
                            slots[s_idx] = (j, max_sh)
                            held.add(j)
                            bought = True
                            break
                if not bought:
                    pass

        nav_hist[i] = cur_equity(i)

    nav_s = pd.Series(nav_hist[start_i:], index=dates[start_i:])
    ret_s = nav_s.pct_change().fillna(0.0)
    meta = {
        "final_rmb": round(float(nav_s.iloc[-1]), 2),
        "trade_count": trade_count,
        "trades_per_year": round(trade_count / (len(nav_s) / 252.0), 1),
        "total_fee_rmb": round(total_fee, 1),
    }
    return ret_s, meta


def main():
    t0 = time.time()
    D = Data()
    asof = str(D.dates.max().date())
    print(f"数据加载完成: {D.dates[0].date()} ~ {asof} ({len(D.dates)} bars, {time.time()-t0:.1f}s)", flush=True)

    # 1. 系统对比不同 4 股结构（4x1 错峰 / 2x2 错峰 / 1x4 整体）、主板 vs 主板+创业板、择时方式
    configs = [
        # (name, offsets, rebal, allow_cyb, timing, slip)
        ("MainOnly_4x1_R60_DUAL30", (0, 15, 30, 45), 60, False, "DUAL30", 0.002),
        ("MainOnly_4x1_R40_DUAL30", (0, 10, 20, 30), 40, False, "DUAL30", 0.002),
        ("MainOnly_2x2_R60_DUAL30", (0, 0, 30, 30),  60, False, "DUAL30", 0.002),
        ("MainOnly_2x2_R40_DUAL30", (0, 0, 20, 20),  40, False, "DUAL30", 0.002),
        ("MainOnly_4x1_R60_IDX30",  (0, 15, 30, 45), 60, False, "IDX30",  0.002),
        ("MainCYB_4x1_R60_DUAL30",  (0, 15, 30, 45), 60, True,  "DUAL30", 0.002),
        ("MainCYB_4x1_R40_DUAL30",  (0, 10, 20, 30), 40, True,  "DUAL30", 0.002),
        ("MainCYB_2x2_R60_DUAL30",  (0, 0, 30, 30),  60, True,  "DUAL30", 0.002),
        ("MainCYB_4x1_R60_IDX30",   (0, 15, 30, 45), 60, True,  "IDX30",  0.002),
        ("MainOnly_4x1_R60_NONE",   (0, 15, 30, 45), 60, False, "NONE",   0.002),
    ]

    print("\n=== Step 1: 5 万元整手 N=4 方案横向对比（单边滑点0.2% + 万2.5最低5元 + 印花税0.05%） ===", flush=True)
    results = []
    for name, offs, reb, cyb, tim, sl in configs:
        ret_s, meta = simulate_5w_n4(D, offs, reb, allow_cyb=cyb, timing=tim, slip=sl)
        rep = pack_report(ret_s, asof)
        rep["name"] = name
        rep["meta"] = meta
        results.append(rep)
        d, o, p = rep["design"], rep["oos_2307"], rep["p22_26"]
        yr22 = " ".join(f"{y['year']%100}:{y['ret']*100:+.0f}%/{y['mdd']*100:.0f}%" for y in rep["yearly"] if y["year"] >= 2022)
        print(
            f"  {name:24s} ({meta['trades_per_year']:4.0f}笔/年) | "
            f"设计 {d['ann']*100:5.1f}%/{d['mdd']*100:5.1f}%/C{d['calmar']:4.2f} | "
            f"OOS {o['ann']*100:5.1f}%/{o['mdd']*100:5.1f}%/C{o['calmar']:4.2f} | "
            f"22-26 {p['ann']*100:5.1f}%/{p['mdd']*100:5.1f}%/C{p['calmar']:4.2f} | {yr22}",
            flush=True,
        )

    # 2. 对纯主板与主板+创业板最强 4x1 错峰方案做 5 组相位平移审计 + 0.4% 严苛滑点压测
    print("\n=== Step 2: 5 组相位平移去运气审计 + 0.4% 严苛滑点压测 ===", flush=True)
    audit = {}
    for label, reb, cyb, tim in [
        ("MainOnly_4x1_R60_DUAL30", 60, False, "DUAL30"),
        ("MainCYB_4x1_R60_DUAL30",  60, True,  "DUAL30"),
        ("MainOnly_4x1_R40_DUAL30", 40, False, "DUAL30"),
        ("MainCYB_4x1_R40_DUAL30",  40, True,  "DUAL30"),
    ]:
        step = reb // 4
        shifts = [0, 3, 6, 9, 12]
        p_anns, p_mdds, o_anns, o_mdds = [], [], [], []
        phase_reps = []
        for sh in shifts:
            offs = tuple((k * step + sh) % reb for k in range(4))
            ret_s, meta = simulate_5w_n4(D, offs, reb, allow_cyb=cyb, timing=tim, slip=0.002)
            rep = pack_report(ret_s, asof)
            p_anns.append(rep["p22_26"]["ann"])
            p_mdds.append(rep["p22_26"]["mdd"])
            o_anns.append(rep["oos_2307"]["ann"])
            o_mdds.append(rep["oos_2307"]["mdd"])
            phase_reps.append(rep)

        # 0.4% 严苛滑点压测（中位相位 sh=0）
        offs0 = tuple((k * step) % reb for k in range(4))
        ret_s4, _ = simulate_5w_n4(D, offs0, reb, allow_cyb=cyb, timing=tim, slip=0.004)
        rep_s4 = pack_report(ret_s4, asof)

        # 取 5 相位中位数年度表现
        yr_med = {}
        for yr in range(2022, 2027):
            rets_y = [next(y["ret"] for y in pr["yearly"] if y["year"] == yr) for pr in phase_reps]
            mdds_y = [next(y["mdd"] for y in pr["yearly"] if y["year"] == yr) for pr in phase_reps]
            yr_med[yr] = (float(np.median(rets_y)), float(np.median(mdds_y)))

        yr_str = " | ".join(f"{yr}:{yr_med[yr][0]*100:+.1f}%/{yr_med[yr][1]*100:.1f}%" for yr in range(2022, 2027))
        print(
            f"  {label:24s} | 5相位22-26中位 {np.median(p_anns)*100:5.1f}% (区间 {min(p_anns)*100:.1f}%~{max(p_anns)*100:.1f}%) "
            f"/ 回撤中位 {np.median(p_mdds)*100:5.1f}% (区间 {min(p_mdds)*100:.1f}%~{max(p_mdds)*100:.1f}%)",
            flush=True,
        )
        print(
            f"    OOS中位 {np.median(o_anns)*100:5.1f}% / {np.median(o_mdds)*100:5.1f}% | "
            f"0.4%滑点22-26 {rep_s4['p22_26']['ann']*100:5.1f}% / {rep_s4['p22_26']['mdd']*100:5.1f}%",
            flush=True,
        )
        print(f"    5相位分年中位: {yr_str}", flush=True)
        audit[label] = {
            "p22_26_ann_median": float(np.median(p_anns)),
            "p22_26_ann_range": [float(min(p_anns)), float(max(p_anns))],
            "p22_26_mdd_median": float(np.median(p_mdds)),
            "p22_26_mdd_range": [float(min(p_mdds)), float(max(p_mdds))],
            "oos_ann_median": float(np.median(o_anns)),
            "oos_mdd_median": float(np.median(o_mdds)),
            "slip04_p22_26": rep_s4["p22_26"],
            "yearly_median": {str(k): {"ret": v[0], "mdd": v[1]} for k, v in yr_med.items()},
        }

    # 打印基准 0 相位的精确滚动收益（1m/3m/6m/1y/2y/3y）
    for target in ("MainOnly_4x1_R60_DUAL30", "MainCYB_4x1_R60_DUAL30"):
        r = next(x for x in results if x["name"] == target)
        tr = " | ".join(f"{t['window']}:{t['ret']*100:+.2f}%/{t['mdd']*100:.2f}%" for t in r["trailing"])
        print(f"  [{target} 滚动] {tr}", flush=True)

    out_path = ROOT / "results" / f"ashare_5w_n4_{asof.replace('-', '')}.json"
    out_path.write_text(json.dumps({
        "asof": asof,
        "init_cash_rmb": 50000,
        "configs": results,
        "phase_audit": audit,
    }, ensure_ascii=False, indent=2, default=float))
    print(f"已保存: {out_path} (总耗时 {time.time()-t0:.1f}s)", flush=True)


if __name__ == "__main__":
    main()
