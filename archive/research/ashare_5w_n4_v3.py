#!/usr/bin/env python3
"""
5 万元纯 A 股主板（N<=4）深度探索 v3：去面值退市雷 + 排名缓冲轮动 + 微盘急跌熔断 + 复合因子
=====================================================================================
在 v2 突破（2×低价小盘 + 2×AMI60_R40：22-26 36.8%/-25.1%，OOS 47.2%）基础上，
探索四项真正贴合 5 万元纯主板 4 股实盘的结构性升级：
  1) 面值退市排雷：过滤 raw_close < 2.0 / 2.5 元（规避 2024-2026 1元面值退市踩踏）；
  2) 排名缓冲轮动（Top-K Hold Buffer，每 5 个交易日检查一次）：
     买入综合排名前列股票，只要仍在池内 Top-B（如 Top-15/20/30）就不卖，跌出缓冲带再换出——
     既消除固定日历相位运气，又能在股票大涨脱离低价小盘区间时及时止盈换入更便宜的标的；
  3) 统一复合微盘因子：SIZE + LOWPX 分别叠加 Amihud / 低换手 / 隔夜减日内 / 5日反转；
  4) 微盘急跌快速熔断（MICRO 5日跌幅 <= -6% 立即切货基）与双腿（2+2=4）联合压测。

严格遵守：50,000 元起步、100 股整手、纯沪深主板(00/60)、ST过滤、真实散户费率(万2.5最低5元+印花税0.05%+0.2%滑点)，
设计集(<=2023-06-30)排名，样本外(2023-07-01~2026-12-09)检验，强制 5 相位去运气 + 0.4% 滑点压测。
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


def build_v3_factors(D: Data) -> dict[str, np.ndarray]:
    dates = D.dates
    cols = D.c.columns
    c = D.c.reindex(index=dates, columns=cols)
    o = D.p["open"].reindex(index=dates, columns=cols)
    ret = D.ret.reindex(index=dates, columns=cols)
    amt = D.amount.reindex(index=dates, columns=cols).replace(0, np.nan)
    mcap = D.mktcap.reindex(index=dates, columns=cols).replace(0, np.nan)
    raw_c = D.p["raw_close"].reindex(index=dates, columns=cols).replace(0, np.nan)

    r_size = (-np.log(mcap)).rank(axis=1, pct=True)
    r_lowpx = (-np.log(raw_c)).rank(axis=1, pct=True)
    r_ami60 = D.fac.reindex(index=dates, columns=cols).rank(axis=1, pct=True)
    r_ami20 = ((ret.abs() / amt).rolling(20, min_periods=10).mean()).rank(axis=1, pct=True)
    turn = (amt / mcap).clip(0, 1.0)
    r_lowturn = (-turn.rolling(20, min_periods=10).mean()).rank(axis=1, pct=True)
    prev_c = c.shift(1)
    ret_ov = (o / prev_c - 1.0).clip(-0.22, 0.22)
    ret_in = (c / o - 1.0).clip(-0.22, 0.22)
    r_ovin = ((ret_ov - ret_in).rolling(20, min_periods=10).mean()).rank(axis=1, pct=True)
    r_rev5 = (-(c / c.shift(5) - 1.0)).rank(axis=1, pct=True)
    r_lowvol = (-ret.rolling(20, min_periods=10).std()).rank(axis=1, pct=True)

    return {
        "SL_70_30": (0.70 * r_size + 0.30 * r_lowpx).values,
        "SL_50_50": (0.50 * r_size + 0.50 * r_lowpx).values,
        "SL_AMI60": (0.45 * r_size + 0.25 * r_lowpx + 0.30 * r_ami60).values,
        "SL_AMI20": (0.45 * r_size + 0.25 * r_lowpx + 0.30 * r_ami20).values,
        "SL_LTURN": (0.50 * r_size + 0.25 * r_lowpx + 0.25 * r_lowturn).values,
        "SL_OVIN":  (0.50 * r_size + 0.25 * r_lowpx + 0.25 * r_ovin).values,
        "SL_REV5":  (0.55 * r_size + 0.25 * r_lowpx + 0.20 * r_rev5).values,
        "SL_AMI_LT": (0.40 * r_size + 0.20 * r_lowpx + 0.25 * r_ami60 + 0.15 * r_lowturn).values,
        "SL_AMI_LV": (0.40 * r_size + 0.20 * r_lowpx + 0.25 * r_ami60 + 0.15 * r_lowvol).values,
    }


def micro_panic_scale(micro_px: pd.Series, ma: int = 15, hyst: float = 0.012, panic_5d: float = -0.06) -> np.ndarray:
    """微盘指数 MA15 + 5日急跌熔断（严格 t-1）：任一触发则切货基，均恢复才买回。"""
    dummy = pd.Series(0.0, index=micro_px.index)
    s_ma = ma_scale(dummy, micro_px, ma=ma, cut=0.0, hyst=hyst).values
    r5 = (micro_px / micro_px.shift(5) - 1.0).shift(1).fillna(0.0).values
    out = np.ones(len(micro_px), dtype=float)
    panic = False
    for i in range(len(micro_px)):
        if r5[i] <= panic_5d:
            panic = True
        elif panic and r5[i] >= 0.0 and s_ma[i] > 0.5:
            panic = False
        out[i] = 0.0 if (panic or s_ma[i] < 0.5) else 1.0
    return out


def simulate_5w_buffer(
    D: Data,
    score_mat: np.ndarray,
    timing_arr: np.ndarray,   # 0.0 / 0.5 / 1.0, len == len(D.dates), strictly t-1
    n_slots: int = 4,
    check_every: int = 5,     # 每 5 个交易日检查一次排名缓冲
    check_offset: int = 0,
    hold_buffer: int = 20,    # 持仓只要在主板微盘池内排名前 hold_buffer 就不换出
    size: tuple[float, float] = (0.00, 0.10),
    min_price: float = 2.5,   # 面值退市排雷下限
    max_price: float = 60.0,
    slip: float = 0.002,
    init_cash: float = 50000.0,
    mmf_ann: float = 0.02,
) -> tuple[pd.Series, dict]:
    """
    5 万元纯主板 N<=4 排名缓冲轮动引擎（100股整手、真实散户费用、面值退市排雷）。
    """
    dates = D.dates
    T = len(dates)
    cols = D.c.columns
    univ_mask = filter_universe_codes(cols, allow_cyb=False)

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

    slots: list[tuple[int, int] | None] = [None] * n_slots
    cash = init_cash
    nav_hist = np.full(T, init_cash, dtype=float)
    trade_count = 0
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
        """返回 sig_i 日主板微盘候选池内按 score 降序排列的列索引数组。"""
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

        tf = float(timing_arr[i])
        if tf >= 0.75:
            active_slots = n_slots
        elif tf >= 0.25:
            active_slots = max(1, n_slots // 2)
        else:
            active_slots = 0

        day_num = i - start_i
        sig_i = max(0, i - 1)
        is_check_day = (day_num % check_every == check_offset % check_every)

        # 1) 风险降仓卖出（随时执行）
        for s_idx in range(active_slots, n_slots):
            pos = slots[s_idx]
            if pos is not None and can_sell(i, pos[0]):
                j, sh = pos
                val = sh * raw_c[i, j]
                cash += val - sell_cost(val)
                trade_count += 1
                slots[s_idx] = None

        # 2) 检查日：跌出 Top-hold_buffer 或 ST / 跌破 min_price 卖出；有空位则买前排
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
                                j, sh = pos
                                val = sh * raw_c[i, j]
                                cash += val - sell_cost(val)
                                trade_count += 1
                                slots[s_idx] = None

                # 补仓空位
                need = [s_idx for s_idx in range(active_slots) if slots[s_idx] is None]
                if need and cash > 1500.0:
                    eq_now = cur_equity(i)
                    held = {p[0] for p in slots if p is not None}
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
                                    slots[s_idx] = (j, max_sh)
                                    held.add(j)
                                    break

        nav_hist[i] = cur_equity(i)

    nav_s = pd.Series(nav_hist[start_i:], index=dates[start_i:])
    ret_s = nav_s.pct_change().fillna(0.0)
    return ret_s, {
        "final_rmb": round(float(nav_s.iloc[-1]), 2),
        "trades_per_year": round(trade_count / (len(nav_s) / 252.0), 1),
    }


def main():
    t0 = time.time()
    D = Data()
    asof = str(D.dates.max().date())
    main_mask = filter_universe_codes(D.c.columns, allow_cyb=False)
    micro_px = build_microcap_index(D, main_mask)
    factors = build_v3_factors(D)

    dummy = pd.Series(0.0, index=D.dates)
    t_m15 = ma_scale(dummy, micro_px, ma=15, cut=0.0, hyst=0.012).values
    t_m20 = ma_scale(dummy, micro_px, ma=20, cut=0.0, hyst=0.015).values
    t_idx30 = ma_scale(dummy, D.idx, ma=30, cut=0.0, hyst=0.020).values
    t_panic15 = micro_panic_scale(micro_px, ma=15, hyst=0.012, panic_5d=-0.06)
    t_dual_m15_idx30 = 0.5 * t_m15 + 0.5 * t_idx30
    t_dual_p15_idx30 = 0.5 * t_panic15 + 0.5 * t_idx30
    print(f"因子与择时准备完成 ({time.time()-t0:.1f}s)", flush=True)

    # Step 1: 排名缓冲轮动（每周检查，hold_buffer=20，去面值退市 min_price=2.5）全面扫 9 组复合因子 × 3 组择时
    grid = []
    for fname in factors.keys():
        grid.append((f"{fname}_BUF20_M15", fname, t_m15, 20, 2.5))
        grid.append((f"{fname}_BUF20_P15", fname, t_panic15, 20, 2.5))
        grid.append((f"{fname}_BUF20_DUAL_P15_I30", fname, t_dual_p15_idx30, 20, 2.5))

    # 也测试不同缓冲带宽度 (12/20/30) 与不同价格下限 (1.5/2.5/3.0)
    for buf in (12, 30):
        grid.append((f"SL_AMI60_BUF{buf}_P15", "SL_AMI60", t_panic15, buf, 2.5))
        grid.append((f"SL_AMI_LT_BUF{buf}_P15", "SL_AMI_LT", t_panic15, buf, 2.5))
    for mp in (1.5, 3.0):
        grid.append((f"SL_AMI60_BUF20_P15_p{mp}", "SL_AMI60", t_panic15, 20, mp))

    print(f"\n=== Step 1: 测试 {len(grid)} 组 5万元纯主板 4股「排名缓冲 + 去面值雷 + 急跌熔断」方案 ===", flush=True)
    results = []
    for name, fname, tarr, buf, mp in grid:
        ret_s, meta = simulate_5w_buffer(
            D, factors[fname], tarr, n_slots=4, check_every=5, check_offset=0,
            hold_buffer=buf, size=(0.00, 0.10), min_price=mp, max_price=60.0, slip=0.002,
        )
        rep = pack_report(ret_s, asof)
        rep["name"] = name
        rep["cfg"] = {"fname": fname, "buf": buf, "mp": mp}
        rep["meta"] = meta
        rep["_tarr"] = tarr
        results.append(rep)

    results.sort(key=lambda x: x["design"]["calmar"], reverse=True)
    print("按设计集(<=2023-06) Calmar 排名前 12：", flush=True)
    for r in results[:12]:
        d, o, p = r["design"], r["oos_2307"], r["p22_26"]
        yr22 = " ".join(f"{y['year']%100}:{y['ret']*100:+.0f}%/{y['mdd']*100:.0f}%" for y in r["yearly"] if y["year"] >= 2022)
        print(
            f"  {r['name']:26s} ({r['meta']['trades_per_year']:4.0f}笔/年) | "
            f"设计 {d['ann']*100:5.1f}%/{d['mdd']*100:5.1f}%/C{d['calmar']:4.2f} | "
            f"OOS {o['ann']*100:5.1f}%/{o['mdd']*100:5.1f}%/C{o['calmar']:4.2f} | "
            f"22-26 {p['ann']*100:5.1f}%/{p['mdd']*100:5.1f}%/C{p['calmar']:4.2f} | {yr22}",
            flush=True,
        )

    # Step 2: 对设计集前 5 名做「周一~周五 5 个交易日全相位审计」+「0.4% 严苛滑点压测」
    print("\n=== Step 2: 设计集前 5 名 周一~周五 5 相位去运气审计 + 0.4% 严苛滑点压测 ===", flush=True)
    audits = {}
    for r in results[:5]:
        cfg = r["cfg"]
        tarr = r["_tarr"]
        p_anns, p_mdds, o_anns, o_mdds, d_anns, d_mdds = [], [], [], [], [], []
        phase_reps = []
        for off in range(5):
            ret_s, _ = simulate_5w_buffer(
                D, factors[cfg["fname"]], tarr, n_slots=4, check_every=5, check_offset=off,
                hold_buffer=cfg["buf"], size=(0.00, 0.10), min_price=cfg["mp"], max_price=60.0, slip=0.002,
            )
            pr = pack_report(ret_s, asof)
            d_anns.append(pr["design"]["ann"]); d_mdds.append(pr["design"]["mdd"])
            o_anns.append(pr["oos_2307"]["ann"]); o_mdds.append(pr["oos_2307"]["mdd"])
            p_anns.append(pr["p22_26"]["ann"]); p_mdds.append(pr["p22_26"]["mdd"])
            phase_reps.append(pr)

        ret_s4, _ = simulate_5w_buffer(
            D, factors[cfg["fname"]], tarr, n_slots=4, check_every=5, check_offset=0,
            hold_buffer=cfg["buf"], size=(0.00, 0.10), min_price=cfg["mp"], max_price=60.0, slip=0.004,
        )
        rep_s4 = pack_report(ret_s4, asof)

        yr_med = {
            yr: (
                float(np.median([next(y["ret"] for y in pr["yearly"] if y["year"] == yr) for pr in phase_reps])),
                float(np.median([next(y["mdd"] for y in pr["yearly"] if y["year"] == yr) for pr in phase_reps])),
            )
            for yr in range(2022, 2027)
        }
        eq_med = 50000.0
        for yr in range(2022, 2027):
            eq_med *= (1.0 + yr_med[yr][0])
        yr_str = " | ".join(f"{yr}:{yr_med[yr][0]*100:+.1f}%/{yr_med[yr][1]*100:.1f}%" for yr in range(2022, 2027))
        tr = " | ".join(f"{t['window']}:{t['ret']*100:+.2f}%/{t['mdd']*100:.2f}%" for t in r["trailing"])
        print(
            f"  {r['name']:26s} | 5相位22-26中位 {np.median(p_anns)*100:5.1f}% ({min(p_anns)*100:.1f}%~{max(p_anns)*100:.1f}%) "
            f"/ 回撤 {np.median(p_mdds)*100:5.1f}% ({min(p_mdds)*100:.1f}%~{max(p_mdds)*100:.1f}%) | 5万->约{eq_med/10000:.2f}万",
            flush=True,
        )
        print(
            f"    设计中位 {np.median(d_anns)*100:5.1f}%/{np.median(d_mdds)*100:5.1f}% | "
            f"OOS中位 {np.median(o_anns)*100:5.1f}%/{np.median(o_mdds)*100:5.1f}% | "
            f"0.4%滑点22-26 {rep_s4['p22_26']['ann']*100:5.1f}%/{rep_s4['p22_26']['mdd']*100:5.1f}%",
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

    for r in results:
        r.pop("_tarr", None)
    out_path = ROOT / "results" / f"ashare_5w_n4_v3_{asof.replace('-', '')}.json"
    out_path.write_text(json.dumps({
        "asof": asof,
        "top12": results[:12],
        "audits": audits,
    }, ensure_ascii=False, indent=2, default=float))
    print(f"已保存: {out_path} (总耗时 {time.time()-t0:.1f}s)", flush=True)


if __name__ == "__main__":
    main()
