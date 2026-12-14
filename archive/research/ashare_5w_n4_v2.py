#!/usr/bin/env python3
"""
5 万元纯 A 股主板（N<=4）高收益进阶探索（v2）
==============================================
针对 v1（R60 28.6% / R40 32.5%）收益偏低的三大根因，做三项针对 5 万散户的结构性升级：
  1) 用「真实微盘等权指数（主板非ST后10%市值等权）」替代中证1000(000852)做择时：
     2022-2023 中证1000 熊市但微盘独立牛市，原 000852 MA30 错杀了一半牛市天数；
  2) 释放 5 万元零冲击优势：测试更快换仓（R=16/20/28，4×1 错峰每 4~7 天换 1 只）与
     更贴合微盘的超额因子（纯极小市值、极小市值+短期反转、极小市值+Amihud20、低价微盘）；
  3) 测试更快响应的微盘均线（MICRO MA10 / MA15 / MA20）与双信号（MICRO MA + 自身净值 MA），
     尽量在 2024 初与 2026 Q4 快速躲避踩踏、V型反弹快速接回。

所有回测严格遵守：
  - 50,000 元起步、100 股整数倍、纯沪深主板（00/60）、剔除 ST/停牌/涨跌停、股价<=60元；
  - 佣金万2.5（最低5元）+ 卖出印花税0.05% + 单边滑点0.2%（并做0.4%压测）；
  - 严格 t-1 信号，设计集 <=2023-06-30，样本外 2023-07-01 ~ 2026-12-09；
  - 最终优胜者强制做 5 组相位平移去运气审计。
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


def build_microcap_index(D: Data, main_mask: np.ndarray) -> pd.Series:
    """
    构建严格无未来函数的「主板非ST微盘等权指数（后10%市值）」：
    t 日收益 = t-1 日收盘市值排名后 10% 的主板非ST可交易股票在 t 日的等权平均收益。
    """
    dates = D.dates
    cols = D.c.columns
    mcap = D.mktcap.reindex(index=dates, columns=cols).values
    ret = D.ret.reindex(index=dates, columns=cols).fillna(0.0).values
    st = D.st.reindex(index=dates, columns=cols).fillna(False).values
    amt = D.amount.reindex(index=dates, columns=cols).fillna(0.0).values
    seas = D.seasoned.reindex(index=dates, columns=cols).fillna(False).values

    T = len(dates)
    idx_ret = np.zeros(T, dtype=float)
    for i in range(1, T):
        mc = mcap[i - 1]
        valid = main_mask & (~st[i - 1]) & seas[i - 1] & (amt[i - 1] > 0) & np.isfinite(mc) & (mc > 0)
        if valid.sum() < 50:
            continue
        q10 = np.quantile(mc[valid], 0.10)
        pool = valid & (mc <= q10)
        if pool.sum() > 0:
            idx_ret[i] = float(np.nanmean(np.clip(ret[i, pool], -0.11, 0.11)))
    px = pd.Series(np.cumprod(1.0 + idx_ret), index=dates)
    return px


def build_retail_factors(D: Data) -> dict[str, np.ndarray]:
    """为 5 万元纯主板微盘构建 5 组高弹性横截面打分矩阵（越大越优先，严格 <= t 数据）。"""
    dates = D.dates
    cols = D.c.columns
    c = D.c.reindex(index=dates, columns=cols)
    ret = D.ret.reindex(index=dates, columns=cols)
    amt = D.amount.reindex(index=dates, columns=cols).replace(0, np.nan)
    mcap = D.mktcap.reindex(index=dates, columns=cols).replace(0, np.nan)
    raw_c = D.p["raw_close"].reindex(index=dates, columns=cols).replace(0, np.nan)

    # 1. Amihud_60（原 F1 基准）
    f_ami60 = D.fac.reindex(index=dates, columns=cols)

    # 2. 纯极小市值 (-log mktcap)
    f_size = -np.log(mcap)

    # 3. Amihud_20（更快非流动性）
    f_ami20 = (ret.abs() / amt).rolling(20, min_periods=10).mean()

    # 4. 短期超跌反转 (-10日收益 & -5日收益)
    f_rev10 = -(c / c.shift(10) - 1.0)
    f_rev5 = -(c / c.shift(5) - 1.0)

    # 横截面排名合成
    r_size = f_size.rank(axis=1, pct=True)
    r_ami20 = f_ami20.rank(axis=1, pct=True)
    r_ami60 = f_ami60.rank(axis=1, pct=True)
    r_rev10 = f_rev10.rank(axis=1, pct=True)
    r_rev5 = f_rev5.rank(axis=1, pct=True)
    r_lowpx = (-np.log(raw_c)).rank(axis=1, pct=True)

    return {
        "AMI60": f_ami60.values,
        "PURE_SIZE": f_size.values,
        "SIZE_AMI20": (0.60 * r_size + 0.40 * r_ami20).values,
        "SIZE_REV10": (0.65 * r_size + 0.35 * r_rev10).values,
        "SIZE_AMI20_REV5": (0.50 * r_size + 0.30 * r_ami20 + 0.20 * r_rev5).values,
        "SIZE_LOWPX": (0.70 * r_size + 0.30 * r_lowpx).values,
    }


def simulate_5w_fast(
    D: Data,
    score_mat: np.ndarray,
    micro_px: pd.Series,
    slot_offsets: tuple[int, ...],
    rebal: int,
    size: tuple[float, float] = (0.00, 0.10),
    timing_mode: str = "MICRO15",
    slip: float = 0.002,
    init_cash: float = 50000.0,
    max_price: float = 60.0,
    mmf_ann: float = 0.02,
) -> tuple[pd.Series, dict]:
    """5 万元纯主板 100 股整数倍真实撮合引擎（支持微盘指数择时）。"""
    dates = D.dates
    T = len(dates)
    cols = D.c.columns
    n_slots = len(slot_offsets)
    univ_mask = filter_universe_codes(cols, allow_cyb=False)

    raw_c = D.p["raw_close"].reindex(index=dates, columns=cols).values
    mcap = D.mktcap.reindex(index=dates, columns=cols).values
    ret = D.ret.reindex(index=dates, columns=cols).values
    amt = D.amount.reindex(index=dates, columns=cols).fillna(0.0).values
    seas = D.seasoned.reindex(index=dates, columns=cols).fillna(False).values
    trad = (amt > 0) & seas & np.isfinite(raw_c) & (raw_c > 0)
    st_mask = D.st.reindex(index=dates, columns=cols).fillna(False).values

    dummy = pd.Series(0.0, index=dates)
    s_m10 = ma_scale(dummy, micro_px, ma=10, cut=0.0, hyst=0.010).values
    s_m15 = ma_scale(dummy, micro_px, ma=15, cut=0.0, hyst=0.012).values
    s_m20 = ma_scale(dummy, micro_px, ma=20, cut=0.0, hyst=0.015).values
    s_idx20 = ma_scale(dummy, D.idx, ma=20, cut=0.0, hyst=0.015).values

    mmf_daily = mmf_ann / 252.0
    comm_rate = 0.00025
    min_comm = 5.0
    stamp_rate = 0.0005

    slots: list[tuple[int, int] | None] = [None] * n_slots
    cash = init_cash
    nav_hist = np.full(T, init_cash, dtype=float)
    nav_state = 1.0
    trade_count = 0
    total_fee = 0.0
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

    def pick_candidates(sig_i: int, exec_i: int, exclude: set[int], k: int) -> list[int]:
        mc = mcap[sig_i]
        sc = score_mat[sig_i]
        valid = univ_mask & (~st_mask[sig_i]) & seas[sig_i] & np.isfinite(mc) & (mc > 0) & np.isfinite(sc)
        if valid.sum() < 50:
            return []
        lo, hi = np.quantile(mc[valid], [size[0], size[1]])
        pool = valid & (mc >= lo) & (mc <= hi)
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
        order = np.argsort(-sc[idxs])
        picked = []
        for idx in idxs[order]:
            if int(idx) not in exclude:
                picked.append(int(idx))
                if len(picked) >= k:
                    break
        return picked

    for i in range(start_i, T):
        if i > start_i:
            cash *= (1.0 + mmf_daily)
            for s_idx in range(n_slots):
                pos = slots[s_idx]
                if pos is not None:
                    j, sh = pos
                    p_prev = raw_c[i - 1, j]
                    p_now = raw_c[i, j]
                    r_adj = ret[i, j]
                    if np.isfinite(p_prev) and p_prev > 0 and np.isfinite(p_now) and p_now > 0 and np.isfinite(r_adj):
                        ratio = (p_prev * (1.0 + r_adj)) / p_now
                        if abs(ratio - 1.0) > 0.03:
                            sh = max(100, int(round(sh * ratio / 100.0)) * 100)
                            slots[s_idx] = (j, sh)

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

        if i == start_i:
            active_slots = n_slots
        else:
            if i - start_i >= 20:
                nv_prev = nav_hist[i - 1]
                mv_prev = nav_hist[i - 20 : i].mean()
                if nav_state > 0.5 and nv_prev < mv_prev * (1.0 - 0.015):
                    nav_state = 0.0
                elif nav_state <= 0.5 and nv_prev > mv_prev * (1.0 + 0.015):
                    nav_state = 1.0

            if timing_mode == "MICRO10":
                tf = float(s_m10[i])
            elif timing_mode == "MICRO15":
                tf = float(s_m15[i])
            elif timing_mode == "MICRO20":
                tf = float(s_m20[i])
            elif timing_mode == "DUAL_M15_M20":
                tf = 0.5 * float(s_m15[i]) + 0.5 * float(s_m20[i])
            elif timing_mode == "DUAL_M15_NAV20":
                tf = 0.5 * float(s_m15[i]) + 0.5 * nav_state
            elif timing_mode == "DUAL_M20_IDX20":
                tf = 0.5 * float(s_m20[i]) + 0.5 * float(s_idx20[i])
            else:
                tf = 1.0

            if tf >= 0.75:
                active_slots = n_slots
            elif tf >= 0.25:
                active_slots = max(1, n_slots // 2)
            else:
                active_slots = 0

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

        if need_refill and cash > 1500.0:
            eq_now = cur_equity(i)
            held = {p[0] for p in slots if p is not None}
            cands = pick_candidates(sig_i, i, exclude=held, k=len(need_refill) + 8)
            cand_iter = iter(cands)
            for idx_k, s_idx in enumerate(need_refill):
                rem = len(need_refill) - idx_k
                budget = min(eq_now / n_slots, cash / max(1, rem))
                for j in cand_iter:
                    px = raw_c[i, j]
                    if not np.isfinite(px) or px <= 0:
                        continue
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
                            break

        nav_hist[i] = cur_equity(i)

    nav_s = pd.Series(nav_hist[start_i:], index=dates[start_i:])
    ret_s = nav_s.pct_change().fillna(0.0)
    meta = {
        "final_rmb": round(float(nav_s.iloc[-1]), 2),
        "trades_per_year": round(trade_count / (len(nav_s) / 252.0), 1),
    }
    return ret_s, meta


def main():
    t0 = time.time()
    D = Data()
    asof = str(D.dates.max().date())
    main_mask = filter_universe_codes(D.c.columns, allow_cyb=False)
    micro_px = build_microcap_index(D, main_mask)
    factors = build_retail_factors(D)
    print(f"微盘指数与因子构建完成 ({time.time()-t0:.1f}s)", flush=True)

    # Step 1: 探索 因子 × 换仓周期 × 微盘择时
    grid = []
    # (a) 在 MICRO15 下比对 6 组因子 × R20(每5天换1只) / R40(每10天换1只)
    for fname in factors.keys():
        for reb in (20, 40):
            step = reb // 4
            offs = tuple(k * step for k in range(4))
            sz = (0.00, 0.08) if fname != "AMI60" else (0.02, 0.12)
            grid.append((f"{fname}_R{reb}_MICRO15", fname, offs, reb, sz, "MICRO15"))

    # (b) 在最优代表因子 PURE_SIZE / SIZE_REV10 / SIZE_AMI20 上测试不同微盘择时模式
    for fname in ("PURE_SIZE", "SIZE_REV10", "SIZE_AMI20"):
        for tmode in ("MICRO10", "MICRO20", "DUAL_M15_NAV20", "DUAL_M20_IDX20"):
            grid.append((f"{fname}_R20_{tmode}", fname, (0, 5, 10, 15), 20, (0.00, 0.08), tmode))

    print(f"\n=== Step 1: 测试 {len(grid)} 组 5 万元纯主板 4 股进阶方案（0.2%滑点+最低5元佣金+印花税） ===", flush=True)
    results = []
    for name, fname, offs, reb, sz, tmode in grid:
        ret_s, meta = simulate_5w_fast(D, factors[fname], micro_px, offs, reb, size=sz, timing_mode=tmode, slip=0.002)
        rep = pack_report(ret_s, asof)
        rep["name"] = name
        rep["cfg"] = {"fname": fname, "reb": reb, "sz": list(sz), "tmode": tmode}
        rep["meta"] = meta
        results.append(rep)

    # 按设计集 Calmar 排序看前 10
    results.sort(key=lambda x: x["design"]["calmar"], reverse=True)
    print("按设计集(<=2023-06) Calmar 排名前 12：", flush=True)
    for r in results[:12]:
        d, o, p = r["design"], r["oos_2307"], r["p22_26"]
        yr22 = " ".join(f"{y['year']%100}:{y['ret']*100:+.0f}%/{y['mdd']*100:.0f}%" for y in r["yearly"] if y["year"] >= 2022)
        print(
            f"  {r['name']:28s} ({r['meta']['trades_per_year']:4.0f}笔/年) | "
            f"设计 {d['ann']*100:5.1f}%/{d['mdd']*100:5.1f}%/C{d['calmar']:4.2f} | "
            f"OOS {o['ann']*100:5.1f}%/{o['mdd']*100:5.1f}%/C{o['calmar']:4.2f} | "
            f"22-26 {p['ann']*100:5.1f}%/{p['mdd']*100:5.1f}%/C{p['calmar']:4.2f} | {yr22}",
            flush=True,
        )

    # Step 2: 对设计集前 4 名强制做 5 组相位平移去运气审计 + 0.4% 严苛滑点压测
    print("\n=== Step 2: 设计集前 4 名 5 相位去运气审计 + 0.4% 严苛滑点压测 ===", flush=True)
    audits = {}
    for r in results[:4]:
        cfg = r["cfg"]
        reb = cfg["reb"]
        step = reb // 4
        shifts = [0, 1, 2, 3, 4] if reb == 20 else [0, 2, 4, 6, 8]
        p_anns, p_mdds, o_anns, o_mdds = [], [], [], []
        phase_reps = []
        for sh in shifts:
            offs = tuple((k * step + sh) % reb for k in range(4))
            ret_s, _ = simulate_5w_fast(
                D, factors[cfg["fname"]], micro_px, offs, reb,
                size=tuple(cfg["sz"]), timing_mode=cfg["tmode"], slip=0.002,
            )
            pr = pack_report(ret_s, asof)
            p_anns.append(pr["p22_26"]["ann"])
            p_mdds.append(pr["p22_26"]["mdd"])
            o_anns.append(pr["oos_2307"]["ann"])
            o_mdds.append(pr["oos_2307"]["mdd"])
            phase_reps.append(pr)

        offs0 = tuple((k * step) % reb for k in range(4))
        ret_s4, _ = simulate_5w_fast(
            D, factors[cfg["fname"]], micro_px, offs0, reb,
            size=tuple(cfg["sz"]), timing_mode=cfg["tmode"], slip=0.004,
        )
        rep_s4 = pack_report(ret_s4, asof)

        yr_med = {}
        for yr in range(2022, 2027):
            rets_y = [next(y["ret"] for y in pr["yearly"] if y["year"] == yr) for pr in phase_reps]
            mdds_y = [next(y["mdd"] for y in pr["yearly"] if y["year"] == yr) for pr in phase_reps]
            yr_med[yr] = (float(np.median(rets_y)), float(np.median(mdds_y)))
        yr_str = " | ".join(f"{yr}:{yr_med[yr][0]*100:+.1f}%/{yr_med[yr][1]*100:.1f}%" for yr in range(2022, 2027))
        tr = " | ".join(f"{t['window']}:{t['ret']*100:+.2f}%/{t['mdd']*100:.2f}%" for t in r["trailing"])
        eq_med = 50000.0
        for yr in range(2022, 2027):
            eq_med *= (1.0 + yr_med[yr][0])
        print(
            f"  {r['name']:28s} | 5相位22-26中位 {np.median(p_anns)*100:5.1f}% ({min(p_anns)*100:.1f}%~{max(p_anns)*100:.1f}%) "
            f"/ 回撤中位 {np.median(p_mdds)*100:5.1f}% ({min(p_mdds)*100:.1f}%~{max(p_mdds)*100:.1f}%) | 5万->约{eq_med/10000:.1f}万",
            flush=True,
        )
        print(
            f"    OOS中位 {np.median(o_anns)*100:5.1f}% / {np.median(o_mdds)*100:5.1f}% | "
            f"0.4%滑点22-26 {rep_s4['p22_26']['ann']*100:5.1f}% / {rep_s4['p22_26']['mdd']*100:5.1f}%",
            flush=True,
        )
        print(f"    5相位分年中位: {yr_str}", flush=True)
        print(f"    基准相位滚动 : {tr}", flush=True)
        audits[r["name"]] = {
            "p22_26_ann_median": float(np.median(p_anns)),
            "p22_26_ann_range": [float(min(p_anns)), float(max(p_anns))],
            "p22_26_mdd_median": float(np.median(p_mdds)),
            "p22_26_mdd_range": [float(min(p_mdds)), float(max(p_mdds))],
            "oos_ann_median": float(np.median(o_anns)),
            "oos_mdd_median": float(np.median(o_mdds)),
            "slip04_p22_26": rep_s4["p22_26"],
            "yearly_median": {str(k): {"ret": v[0], "mdd": v[1]} for k, v in yr_med.items()},
            "eq5w_22_26_med": round(eq_med, 0),
        }

    out_path = ROOT / "results" / f"ashare_5w_n4_v2_{asof.replace('-', '')}.json"
    out_path.write_text(json.dumps({
        "asof": asof,
        "top12": results[:12],
        "audits": audits,
    }, ensure_ascii=False, indent=2, default=float))
    print(f"已保存: {out_path} (总耗时 {time.time()-t0:.1f}s)", flush=True)


if __name__ == "__main__":
    main()
