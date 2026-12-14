#!/usr/bin/env python3
"""
F1 v3 对冲版 + 微盘踩踏风控（Microcap Spread & Breadth Guard）
================================================================
严格样本外纪律：
  - 所有风控阈值仅在设计集（2011-09-27 ~ 2023-06-30）上筛选排序；
  - 2023-07-01 ~ 2026-12-09（含 2024 微盘危机与 2026 样本外）严格作为样本外验证；
  - 股票端降仓（gross exposure 变化）按诚实现券单边 0.8% 扣费；
  - 股指期货对冲端按单边 0.02% 扣费 + 5%/年基差贴水。

核心机制：
  普通熊市下，F1 v3 通过做空 000852 对冲（保留 100% 股票多头 + 80% 指数空头）在 2022/2023 拿到
  +54%/+56% 且回撤 <12%；但在 2024-01~02 这类「微盘相对中证1000流动性踩踏」中，
  指数对冲无法对冲超额收益（r_stock - r_000852）的坍塌，导致 -31.4% 回撤。
  本脚本测试两类无前视（全部使用 t-1 及以前数据）的微盘踩踏保护器：
    1) Alpha-Spread 回撤刹车：追踪 (r_stock - r_000852) 累计净值的回撤，超阈值触发降总敞口（gross_cut）；
    2) Alpha-Spread 均线/动量刹车：当微盘相对 000852 的 20 日超额收益跌破阈值时降总敞口；
    3) 市场跌停广度刹车：全市场跌停家数占比骤升时降总敞口；
    4) 静态/半静态降总敞口（熊市降股票仓位至 gross_bear，同时对冲至净敞口 cut）。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from research.f1_lab import (
    Data, run_cohorts_realistic, ma_scale, stats, slice_stats, survivorship_stress,
)

COMMON_START = "2011-09-27"
DESIGN_END = "2023-06-30"
WINDOWS = [("1m", 21), ("3m", 63), ("6m", 126), ("1y", 252), ("2y", 504), ("3y", 756)]
YEARS = list(range(2016, 2027))


def eval_hedge_with_gross(
    r_stock: pd.Series,
    net_scale: pd.Series,
    gross_scale: pd.Series,
    idx_ret: pd.Series,
    stock_cost: float = 0.008,
    hedge_cost: float = 0.0002,
    basis_ann: float = 0.05,
) -> tuple[pd.Series, float, float]:
    """
    真实双腿核算：
      - 股票多头仓位 = gross_scale (0..1)
      - 目标净敞口   = min(net_scale, gross_scale)
      - 指数空头仓位 = hedge_pos = max(0, gross_scale - net_scale)
      - 股票调仓成本 = |Δgross_scale| * stock_cost
      - 期货调仓成本 = |Δhedge_pos| * hedge_cost
      - 基差贴水成本 = hedge_pos * (basis_ann / 252)
    """
    g = gross_scale.reindex(r_stock.index).fillna(1.0).clip(0.0, 1.0)
    n = np.minimum(net_scale.reindex(r_stock.index).fillna(1.0).clip(0.0, 1.0), g)
    h = (g - n).clip(lower=0.0)
    ir = idx_ret.reindex(r_stock.index).fillna(0.0)

    g_turn = g.diff().abs().fillna(0.0)
    h_turn = h.diff().abs().fillna(0.0)

    gross_ret = g * r_stock - h * ir
    net_ret = gross_ret - g_turn * stock_cost - h_turn * hedge_cost - h * (basis_ann / 252.0)

    yrs = len(r_stock) / 252.0
    return net_ret, float(g_turn.sum() / yrs), float(h_turn.sum() / yrs)


def spread_dd_gross(
    r_stock: pd.Series,
    idx_ret: pd.Series,
    trigger: float = -0.08,
    recover: float = -0.03,
    cut: float = 0.30,
) -> pd.Series:
    """严格无前视（用 t-1 收益更新状态，决定 t 日仓位）的超额收益回撤刹车。"""
    sp = (r_stock - idx_ret.reindex(r_stock.index).fillna(0.0)).fillna(0.0)
    eq = 1.0
    peak = 1.0
    state = 1.0
    out = []
    for x in sp.to_numpy():
        # 用截至 t-1 的状态决定 t 日仓位
        out.append(state)
        # t 日收盘后更新
        eq *= (1.0 + x)
        if eq > peak:
            peak = eq
        dd = eq / peak - 1.0
        if state >= 1.0 and dd <= trigger:
            state = cut
        elif state < 1.0 and dd >= recover:
            state = 1.0
    return pd.Series(out, index=r_stock.index)


def spread_ret_gross(
    r_stock: pd.Series,
    idx_ret: pd.Series,
    win: int = 10,
    trigger: float = -0.06,
    recover: float = 0.0,
    cut: float = 0.30,
) -> pd.Series:
    """短窗口超额收益急跌保护（严格 t-1 信号）。"""
    sp = (r_stock - idx_ret.reindex(r_stock.index).fillna(0.0)).fillna(0.0)
    roll = (1.0 + sp).rolling(win).apply(np.prod, raw=True) - 1.0
    prev = roll.shift(1)
    state = 1.0
    out = []
    for v in prev.to_numpy():
        if np.isfinite(v):
            if state >= 1.0 and v <= trigger:
                state = cut
            elif state < 1.0 and v >= recover:
                state = 1.0
        out.append(state)
    return pd.Series(out, index=r_stock.index)


def breadth_gross(
    limit_down_ratio: pd.Series,
    index: pd.DatetimeIndex,
    trigger: float = 0.05,
    cool_days: int = 10,
    cut: float = 0.30,
) -> pd.Series:
    """全市场跌停占比骤升保护（严格 t-1 信号）。"""
    ld = limit_down_ratio.reindex(index).shift(1).fillna(0.0)
    cool = 0
    out = []
    for v in ld.to_numpy():
        if v >= trigger:
            cool = cool_days
        if cool > 0:
            out.append(cut)
            cool -= 1
        else:
            out.append(1.0)
    return pd.Series(out, index=index)


def pack_report(ser: pd.Series, asof: str):
    def yr_rows():
        rows = []
        for y in YEARS:
            x = ser[ser.index.year == y]
            if len(x) < 2:
                continue
            eq = (1.0 + x).cumprod()
            mdd = float((eq / eq.cummax() - 1.0).min())
            rows.append({"year": y, "ret": float(eq.iloc[-1] - 1.0), "mdd": mdd})
        return rows

    def tr_rows():
        rows = []
        for lab, nd in WINDOWS:
            x = ser.iloc[-nd:] if len(ser) >= nd else ser
            eq = (1.0 + x).cumprod()
            mdd = float((eq / eq.cummax() - 1.0).min())
            rows.append({"window": lab, "ret": float(eq.iloc[-1] - 1.0), "mdd": mdd})
        return rows

    return {
        "full": slice_stats(ser, COMMON_START, asof),
        "design": slice_stats(ser, COMMON_START, DESIGN_END),
        "oos_2307": slice_stats(ser, "2023-07-01", asof),
        "p22_26": slice_stats(ser, "2022-01-01", asof),
        "yearly": yr_rows(),
        "trailing": tr_rows(),
    }


def main():
    D = Data()
    asof = str(D.dates.max().date())
    print(f"加载数据完成: {D.dates[0].date()} ~ {asof} ({len(D.dates)} bars)", flush=True)

    # 1. F1 v3 股票底座（冻结配置：0.02~0.12, 3错峰×N15, STAR<=5, ST过滤, 可交易性约束）
    r_v3, _, _ = run_cohorts_realistic(
        D, offsets=(0, 20, 40), n=15, rebal=60, size=(0.02, 0.12), cost=0.005,
        star_cap=5, st_filter=True, tradable=True,
    )
    r_v3 = r_v3[r_v3.index >= pd.Timestamp(COMMON_START)]

    # 2. 全市场跌停家数占比（t 日）
    valid_cnt = D.ret.notna().sum(axis=1).replace(0, np.nan)
    ld_cnt = (D.ret <= -D.lim).sum(axis=1)
    ld_ratio = (ld_cnt / valid_cnt).fillna(0.0)

    # 3. 择时净敞口信号
    s_ma15 = ma_scale(r_v3, D.idx, ma=15, cut=0.20, hyst=0.020)
    s_ma30 = ma_scale(r_v3, D.idx, ma=30, cut=0.20, hyst=0.025)

    # 4. 候选风控配置（在设计集 <=2023-06-30 上评估筛选）
    candidates = []

    def add_cand(name, net_s, gross_s):
        ret, g_t, h_t = eval_hedge_with_gross(r_v3, net_s, gross_s, D.idx_ret)
        rep = pack_report(ret, asof)
        rep["name"] = name
        rep["g_turn"] = round(g_t, 2)
        rep["h_turn"] = round(h_t, 2)
        rep["_series"] = ret
        candidates.append(rep)

    # 基准对照组
    add_cand("BASE_v3_ma30_cash08", s_ma30, s_ma30)
    add_cand("BASE_v3_ma15_hedge05", s_ma15, pd.Series(1.0, index=r_v3.index))

    # A. 熊市同步降总敞口（gross_bear = 0.60 / 0.70 / 0.80）
    for gb in (0.50, 0.60, 0.70, 0.80):
        gs = s_ma15.map(lambda x: 1.0 if x >= 1.0 else gb)
        add_cand(f"BEAR_GROSS_{int(gb*100)}", s_ma15, gs)

    # B. Alpha-Spread 回撤刹车
    for trig, rec, cut in [
        (-0.06, -0.02, 0.30),
        (-0.08, -0.03, 0.30),
        (-0.08, -0.03, 0.50),
        (-0.10, -0.04, 0.30),
        (-0.10, -0.04, 0.50),
        (-0.12, -0.05, 0.40),
    ]:
        gs = spread_dd_gross(r_v3, D.idx_ret, trigger=trig, recover=rec, cut=cut)
        add_cand(f"SPDD_{int(-trig*100)}_{int(-rec*100)}_c{int(cut*100)}", s_ma15, gs)

    # C. 短窗 Alpha-Spread 急跌刹车
    for win, trig, rec, cut in [
        (5, -0.05, 0.0, 0.30),
        (10, -0.06, 0.0, 0.30),
        (10, -0.08, 0.0, 0.30),
        (10, -0.08, 0.0, 0.50),
        (15, -0.08, 0.0, 0.30),
        (20, -0.10, 0.0, 0.40),
    ]:
        gs = spread_ret_gross(r_v3, D.idx_ret, win=win, trigger=trig, recover=rec, cut=cut)
        add_cand(f"SPRET_w{win}_{int(-trig*100)}_c{int(cut*100)}", s_ma15, gs)

    # D. 市场跌停广度刹车
    for trig, cool, cut in [
        (0.03, 10, 0.30),
        (0.05, 10, 0.30),
        (0.05, 15, 0.40),
        (0.08, 10, 0.30),
    ]:
        gs = breadth_gross(ld_ratio, r_v3.index, trigger=trig, cool_days=cool, cut=cut)
        add_cand(f"BREADTH_{int(trig*100)}p_d{cool}_c{int(cut*100)}", s_ma15, gs)

    # E. 组合：熊市降总敞口(0.70) × 超额急跌刹车 / 跌停广度
    for label, g1, g2 in [
        ("COMBO_BG70_SPDD8", s_ma15.map(lambda x: 1.0 if x >= 1.0 else 0.70), spread_dd_gross(r_v3, D.idx_ret, -0.08, -0.03, 0.30)),
        ("COMBO_BG70_SPRET10", s_ma15.map(lambda x: 1.0 if x >= 1.0 else 0.70), spread_ret_gross(r_v3, D.idx_ret, 10, -0.08, 0.0, 0.30)),
        ("COMBO_BG70_BR5", s_ma15.map(lambda x: 1.0 if x >= 1.0 else 0.70), breadth_gross(ld_ratio, r_v3.index, 0.05, 10, 0.30)),
        ("COMBO_SPRET10_BR5", spread_ret_gross(r_v3, D.idx_ret, 10, -0.08, 0.0, 0.30), breadth_gross(ld_ratio, r_v3.index, 0.05, 10, 0.30)),
    ]:
        add_cand(label, s_ma15, np.minimum(g1, g2))

    # 按设计集（<=2023-06-30）Calmar 排序
    ranked = sorted(candidates, key=lambda x: x["design"]["calmar"], reverse=True)

    print("\n=== 设计集(<=2023-06-30)排序 Top 12 及对应样本外(2023-07~2026-12)表现 ===")
    hdr = f"{'名称':22s} | {'设计集年化/回撤/Cal':20s} | {'OOS年化/回撤/Cal':19s} | {'22-26年化/回撤':15s} | {'2024收益/回撤':14s} | {'g换手':5s}"
    print(hdr)
    print("-" * len(hdr))
    for c in ranked[:12]:
        d, o, p = c["design"], c["oos_2307"], c["p22_26"]
        y24 = next(x for x in c["yearly"] if x["year"] == 2024)
        print(
            f"{c['name']:22s} | "
            f"{d['ann']*100:5.1f}%/{d['mdd']*100:6.1f}%/{d['calmar']:4.2f} | "
            f"{o['ann']*100:5.1f}%/{o['mdd']*100:6.1f}%/{o['calmar']:4.2f} | "
            f"{p['ann']*100:5.1f}%/{p['mdd']*100:6.1f}% | "
            f"{y24['ret']*100:+5.1f}%/{y24['mdd']*100:6.1f}% | "
            f"{c['g_turn']:5.1f}"
        )

    # 输出设计集最优（非 BASE）与 BASE 对照的详细滚动区间和 2022~2026 历年数据
    best = next(c for c in ranked if not c["name"].startswith("BASE_"))
    base_h = next(c for c in candidates if c["name"] == "BASE_v3_ma15_hedge05")
    base_c = next(c for c in candidates if c["name"] == "BASE_v3_ma30_cash08")

    # 也找一个在 2022-2026 回撤压进 -20% 且设计集 Calmar >= BASE 的代表（若有）
    low_mdd_cands = [c for c in ranked if not c["name"].startswith("BASE_") and c["p22_26"]["mdd"] >= -0.22]

    print(f"\n=== 设计集最优新方案: {best['name']} ===")
    for label, mod in [("设计集最优(" + best["name"] + ")", best), ("原对冲基准(BASE_hedge)", base_h), ("现券主力(BASE_cash)", base_c)]:
        print(f"\n[{label}] 全期 {mod['full']['ann']*100:.1f}%/{mod['full']['mdd']*100:.1f}% (Sh {mod['full']['sharpe']:.2f}, Cal {mod['full']['calmar']:.2f}) | 22-26 {mod['p22_26']['ann']*100:.1f}%/{mod['p22_26']['mdd']*100:.1f}%")
        print("  滚动:", " | ".join(f"{t['window']}:{t['ret']*100:+.1f}%/{t['mdd']*100:.1f}%" for t in mod["trailing"]))
        yr22 = [y for y in mod["yearly"] if y["year"] >= 2022]
        print("  22-26:", " | ".join(f"{y['year']}:{y['ret']*100:+.1f}%/{y['mdd']*100:.1f}%" for y in yr22))

    # 幸存者压测（3% 退市率 × -60%）
    surv_best = survivorship_stress(best["_series"], n_slots=45, annual_delist_prob=0.03, delist_loss=-0.60)
    print(f"\n幸存者压测(3%退市率) {best['name']}: 中位年化 {surv_best['ann_median']*100:.1f}% / 回撤 {surv_best['mdd_median']*100:.1f}% / Sharpe {surv_best['sharpe_median']:.2f}")

    # 额外检查 2022-2026 回撤最浅的前 3 名（供诊断）
    print("\n=== 2022-2026 回撤最浅的前 5 名（含设计集与 OOS 表现） ===")
    for c in sorted(candidates, key=lambda x: x["p22_26"]["mdd"], reverse=True)[:5]:
        d, o, p = c["design"], c["oos_2307"], c["p22_26"]
        yr22 = [y for y in c["yearly"] if y["year"] >= 2022]
        print(
            f"  {c['name']:22s} | 设计 {d['ann']*100:5.1f}%/{d['mdd']*100:6.1f}%/{d['calmar']:4.2f} | "
            f"22-26 {p['ann']*100:5.1f}%/{p['mdd']*100:6.1f}% | "
            + " ".join(f"{y['year']}:{y['ret']*100:+.0f}%/{y['mdd']*100:.0f}%" for y in yr22)
        )

    out_path = ROOT / "results" / f"f1_v3_hedge_guard_{asof.replace('-', '')}.json"
    clean_cands = [{k: v for k, v in c.items() if k != "_series"} for c in ranked]
    out_path.write_text(json.dumps({
        "asof": asof,
        "design_end": DESIGN_END,
        "best_design_name": best["name"],
        "survivorship_best": surv_best,
        "candidates_ranked_by_design_calmar": clean_cands,
    }, ensure_ascii=False, indent=2))
    print(f"\n已保存: {out_path}")


if __name__ == "__main__":
    main()
