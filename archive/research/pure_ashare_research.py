#!/usr/bin/env python3
"""
纯 A 股现券（无期货、无杠杆、无境外）策略深度研究
=================================================
目标：在「仅使用 A 股现券 + 现金/货基，绝不用股指期货、绝不加杠杆、无未来函数、
去相位运气、诚实交易成本（换仓单边0.5%，择时降仓单边0.8%）」的严格约束下，
探索纯 A 股账户能否在最大回撤 <20% 下把年化收益从 F1 v3 现券版（2022-2026 28.3%/-19.9%）大幅推进。

测试维度（全部严格 t-1 信号，设计集 <=2023-06-30，样本外 2023-07-01 ~ 2026-12-09）：
  1) 纯股票底座探索：不同市值带 (0.01~0.08 / 0.02~0.10 / 0.02~0.12 / 0.02~0.15)、
     持仓数 N (10/15)、换仓周期 R (30/60，严格3错峰去相位运气)；
  2) 纯现券风控引擎（替代简单的 000852 MA30 一刀切）：
     - A. 组合自身净值均线（NAV MA20/30/40/60）：微盘独立牛市时不踏空；
     - B. 双信号（000852 MA + 组合自身 NAV MA）：两者同时破位才清仓，单边破位降仓；
     - C. 波动率目标控仓（0~100%，无杠杆）+ 微盘超额急跌刹车（SPRET_w5）；
     - D. 风险厌恶期切换 A 股防御大盘低波蓝筹（前30%市值中20日波动率最低20只）或货基(2%/年)替代闲置现金。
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

from research.f1_lab import (
    Data, run_cohorts_realistic, ma_scale, survivorship_stress,
)
from research.f1_v3_hedge_guard import (
    COMMON_START, DESIGN_END, spread_ret_gross, pack_report,
)


def nav_ma_scale(r_stock: pd.Series, ma: int = 30, cut: float = 0.0, hyst: float = 0.015) -> pd.Series:
    """基于策略自身净值曲线（严格 t-1）的滞回均线控仓。"""
    nav = (1.0 + r_stock.fillna(0.0)).cumprod()
    m = nav.rolling(ma, min_periods=ma).mean()
    nv, mv = nav.values, m.values
    state = 1.0
    out = np.ones(len(nav))
    for i in range(len(nav)):
        if np.isnan(mv[i]) or mv[i] <= 0:
            out[i] = 1.0
            continue
        if state > 0.5 and nv[i] < mv[i] * (1.0 - hyst):
            state = cut
        elif state <= 0.5 and nv[i] > mv[i] * (1.0 + hyst):
            state = 1.0
        out[i] = state
    return pd.Series(out, index=r_stock.index).shift(1).fillna(1.0)


def vol_target_scale(r_stock: pd.Series, target_vol: float = 0.18, win: int = 20, step: float = 0.25) -> pd.Series:
    """无杠杆波动率目标（0~100%，按 step 量化减少频繁微调换手），严格 t-1。"""
    rv = r_stock.rolling(win, min_periods=10).std().shift(1) * np.sqrt(252)
    raw = (target_vol / rv.replace(0, np.nan)).clip(0.0, 1.0).fillna(1.0)
    # 量化到步长以控制现券交易成本
    quantized = (raw / step).round() * step
    return quantized.clip(0.0, 1.0)


def eval_pure_cash(
    r_stock: pd.Series,
    scale: pd.Series,
    r_idle: pd.Series | float = 0.02 / 252.0,
    stock_cost: float = 0.008,
    idle_cost: float = 0.0002,
) -> tuple[pd.Series, float]:
    """纯 A 股现券回测：scale 投入股票，(1-scale) 投入货基或防御 A 股。"""
    w = scale.reindex(r_stock.index).fillna(1.0).clip(0.0, 1.0)
    dw = w.diff().abs().fillna(0.0)
    if isinstance(r_idle, pd.Series):
        ri = r_idle.reindex(r_stock.index).fillna(0.0)
    else:
        ri = r_idle
    ret = w * r_stock + (1.0 - w) * ri - dw * (stock_cost + idle_cost)
    ann_turn = float(dw.sum() / (len(w) / 252.0))
    return ret, ann_turn


def build_defensive_bluechip_sleeve(D: Data) -> pd.Series:
    """
    A 股防御蓝筹腿（纯股票）：
    大市值前 25% 股票中，选 20 日波动率最低的 20 只，3 错峰 60 日换仓，单边 0.2% 成本（大盘蓝筹冲击低）。
    """
    low_vol = -D.ret.rolling(20, min_periods=10).std()
    orig_fac = D.fac
    try:
        D.fac = low_vol
        r_def, _, _ = run_cohorts_realistic(
            D, offsets=(0, 20, 40), n=20, rebal=60, size=(0.75, 1.00), cost=0.002,
            star_cap=0, st_filter=True, tradable=True,
        )
    finally:
        D.fac = orig_fac
    return r_def[r_def.index >= pd.Timestamp(COMMON_START)]


def main():
    t0 = time.time()
    D = Data()
    asof = str(D.dates.max().date())
    print(f"数据加载完成: {D.dates[0].date()} ~ {asof} ({len(D.dates)} bars, {time.time()-t0:.1f}s)", flush=True)

    # 1. 构建防御大盘低波蓝筹腿（用于风险期闲置资金轮动对比）
    print("构建 A 股防御大盘低波蓝筹腿...", flush=True)
    r_def = build_defensive_bluechip_sleeve(D)
    rep_def = pack_report(r_def, asof)
    print(
        f"  防御大盘低波蓝筹: 全样本 {rep_def['full']['ann']*100:.1f}%/{rep_def['full']['mdd']*100:.1f}% "
        f"| 22-26 {rep_def['p22_26']['ann']*100:.1f}%/{rep_def['p22_26']['mdd']*100:.1f}%",
        flush=True,
    )

    # 2. 构建多组纯 A 股微盘底座（严格 3 错峰、ST过滤、科创<=5、可交易约束、单边0.5%成本）
    print("\n=== Step 1: 评估纯 A 股微盘底座（未择时裸多头） ===", flush=True)
    sleeves = {}
    sleeve_configs = [
        ("V3_sz02_12_R60_N15", (0, 20, 40), 15, 60, (0.02, 0.12)),
        ("V3_sz02_12_R30_N15", (0, 10, 20), 15, 30, (0.02, 0.12)),
        ("V3_sz02_12_R60_N10", (0, 20, 40), 10, 60, (0.02, 0.12)),
        ("V3_sz01_08_R60_N15", (0, 20, 40), 15, 60, (0.01, 0.08)),
        ("V3_sz01_10_R30_N15", (0, 10, 20), 15, 30, (0.01, 0.10)),
        ("V3_sz02_15_R60_N15", (0, 20, 40), 15, 60, (0.02, 0.15)),
    ]
    for sname, offs, n_stk, reb, sz in sleeve_configs:
        r_s, _, _ = run_cohorts_realistic(
            D, offsets=offs, n=n_stk, rebal=reb, size=sz, cost=0.005,
            star_cap=5, st_filter=True, tradable=True,
        )
        r_s = r_s[r_s.index >= pd.Timestamp(COMMON_START)]
        sleeves[sname] = r_s
        rep = pack_report(r_s, asof)
        d, o, p = rep["design"], rep["oos_2307"], rep["p22_26"]
        print(
            f"  {sname:20s} | 设计 {d['ann']*100:5.1f}%/{d['mdd']*100:5.1f}%/C{d['calmar']:4.2f} | "
            f"OOS {o['ann']*100:5.1f}%/{o['mdd']*100:5.1f}%/C{o['calmar']:4.2f} | "
            f"22-26 {p['ann']*100:5.1f}%/{p['mdd']*100:5.1f}%",
            flush=True,
        )

    # 3. 在各底座上测试纯 A 股现券择时与防御切换方案（全部无期货、无杠杆）
    print("\n=== Step 2: 纯 A 股现券择时与防御切换测试（单边0.8%调仓成本） ===", flush=True)
    candidates = []

    # 基准参考：原 F1 v3 现券主力 (MA30 -> 0% 现金)
    r_v3 = sleeves["V3_sz02_12_R60_N15"]
    s_idx30 = ma_scale(r_v3, D.idx, ma=30, cut=0.0, hyst=0.020)
    s_idx20 = ma_scale(r_v3, D.idx, ma=20, cut=0.0, hyst=0.020)
    s_idx15 = ma_scale(r_v3, D.idx, ma=15, cut=0.0, hyst=0.020)

    r_base_cash, t_base = eval_pure_cash(r_v3, s_idx30, r_idle=0.0, stock_cost=0.008, idle_cost=0.0)
    candidates.append(("BASE_v3_ma30_cash0", r_base_cash, t_base))

    # 对最优/代表性底座做系统风控矩阵
    for sname in ("V3_sz02_12_R60_N15", "V3_sz02_12_R30_N15", "V3_sz01_08_R60_N15", "V3_sz02_12_R60_N10"):
        rs = sleeves[sname]
        short_tag = sname.replace("V3_", "")

        # A. 自身净值均线（NAV MA20 / MA30 / MA40）+ 货基(2%)
        for ma_w in (20, 30, 40):
            s_nav = nav_ma_scale(rs, ma=ma_w, cut=0.0, hyst=0.015)
            ret, trn = eval_pure_cash(rs, s_nav, r_idle=0.02 / 252.0)
            candidates.append((f"{short_tag}_NAVma{ma_w}_mmf", ret, trn))

        # B. 自身净值均线 MA30 + 风险期切防御大盘低波蓝筹（100%股票，永不空仓）
        s_nav30 = nav_ma_scale(rs, ma=30, cut=0.0, hyst=0.015)
        ret_def, trn_def = eval_pure_cash(rs, s_nav30, r_idle=r_def, stock_cost=0.008, idle_cost=0.002)
        candidates.append((f"{short_tag}_NAVma30_defBlue", ret_def, trn_def))

        # C. 双均线投票（000852 MA30 与 自身 NAV MA30 各占 50% 仓位；两者全破=0%，单破=50%）
        s_dual = 0.5 * s_idx30 + 0.5 * s_nav30
        ret_d, trn_d = eval_pure_cash(rs, s_dual, r_idle=0.02 / 252.0)
        candidates.append((f"{short_tag}_DUAL_idx30_nav30", ret_d, trn_d))

        # D. 双均线投票 + 闲置仓位切防御低波蓝筹
        ret_db, trn_db = eval_pure_cash(rs, s_dual, r_idle=r_def, stock_cost=0.008, idle_cost=0.002)
        candidates.append((f"{short_tag}_DUAL_defBlue", ret_db, trn_db))

        # E. 自身净值 MA30 + 微盘超额急跌刹车 SPRET_w5 (-5% -> 0%)
        s_sp5 = spread_ret_gross(rs, D.idx_ret, win=5, trigger=-0.05, recover=0.0, cut=0.0)
        s_nav_sp = np.minimum(s_nav30, s_sp5)
        ret_ns, trn_ns = eval_pure_cash(rs, s_nav_sp, r_idle=0.02 / 252.0)
        candidates.append((f"{short_tag}_NAV30_SP5", ret_ns, trn_ns))

        # F. 双均线 + SPRET_w5 + 闲置切防御蓝筹
        s_dual_sp = np.minimum(s_dual, spread_ret_gross(rs, D.idx_ret, win=5, trigger=-0.05, recover=0.0, cut=0.0))
        ret_dsp, trn_dsp = eval_pure_cash(rs, s_dual_sp, r_idle=r_def, stock_cost=0.008, idle_cost=0.002)
        candidates.append((f"{short_tag}_DUAL_SP5_defBlue", ret_dsp, trn_dsp))

        # G. 波动率目标(18%) * 自身净值 MA30 + 货基
        s_vt = vol_target_scale(rs, target_vol=0.18, win=20, step=0.25)
        s_vt_nav = np.minimum(s_vt, s_nav30)
        ret_vn, trn_vn = eval_pure_cash(rs, s_vt_nav, r_idle=0.02 / 252.0)
        candidates.append((f"{short_tag}_VT18_NAV30", ret_vn, trn_vn))

    # 汇总并按设计集 Calmar 排序
    reports = []
    for name, ser, trn in candidates:
        rep = pack_report(ser, asof)
        rep["name"] = name
        rep["ann_turn"] = round(trn, 2)
        reports.append(rep)

    reports.sort(key=lambda x: x["design"]["calmar"], reverse=True)
    print(f"\n共测试 {len(reports)} 组纯 A 股现券方案，按设计集(<=2023-06) Calmar 排名前 12：", flush=True)
    for r in reports[:12]:
        d, o, p = r["design"], r["oos_2307"], r["p22_26"]
        yr22 = [y for y in r["yearly"] if y["year"] >= 2022]
        yr_str = " ".join(f"{y['year']%100}:{y['ret']*100:+.0f}%/{y['mdd']*100:.0f}%" for y in yr22)
        print(
            f"  {r['name']:28s} (t={r['ann_turn']:4.1f}) | "
            f"设计 {d['ann']*100:5.1f}%/{d['mdd']*100:5.1f}%/C{d['calmar']:4.2f} | "
            f"OOS {o['ann']*100:5.1f}%/{o['mdd']*100:5.1f}%/C{o['calmar']:4.2f} | "
            f"22-26 {p['ann']*100:5.1f}%/{p['mdd']*100:5.1f}%/C{p['calmar']:4.2f} | {yr_str}",
            flush=True,
        )

    # 也输出基准行供对照
    base_rep = next(r for r in reports if r["name"] == "BASE_v3_ma30_cash0")
    d, o, p = base_rep["design"], base_rep["oos_2307"], base_rep["p22_26"]
    yr22 = [y for y in base_rep["yearly"] if y["year"] >= 2022]
    yr_str = " ".join(f"{y['year']%100}:{y['ret']*100:+.0f}%/{y['mdd']*100:.0f}%" for y in yr22)
    print(
        f"\n  [基准对照] {base_rep['name']:18s} (t={base_rep['ann_turn']:4.1f}) | "
        f"设计 {d['ann']*100:5.1f}%/{d['mdd']*100:5.1f}%/C{d['calmar']:4.2f} | "
        f"OOS {o['ann']*100:5.1f}%/{o['mdd']*100:5.1f}%/C{o['calmar']:4.2f} | "
        f"22-26 {p['ann']*100:5.1f}%/{p['mdd']*100:5.1f}%/C{p['calmar']:4.2f} | {yr_str}",
        flush=True,
    )

    # 对设计集排名前 3 且 OOS 回撤 <22% 的方案打印精确细节并做幸存者压测
    top_names = [r["name"] for r in reports[:5]]
    cand_map = {n: s for n, s, _ in candidates}
    best_name = reports[0]["name"]
    surv = survivorship_stress(cand_map[best_name], n_slots=45, annual_delist_prob=0.03, delist_loss=-0.60)
    print(f"\n>>> 设计集第一名 {best_name} 幸存者压测(3%退市率): 中位年化 {surv['ann_median']*100:.1f}% / 回撤 {surv['mdd_median']*100:.1f}% / Sharpe {surv['sharpe_median']:.2f}", flush=True)

    out_path = ROOT / "results" / f"pure_ashare_research_{asof.replace('-', '')}.json"
    out_path.write_text(json.dumps({
        "asof": asof,
        "design_end": DESIGN_END,
        "defensive_bluechip": rep_def,
        "candidates": reports,
        "best_name": best_name,
        "best_survivorship": surv,
    }, ensure_ascii=False, indent=2))
    print(f"已保存: {out_path} (总耗时 {time.time()-t0:.1f}s)", flush=True)


if __name__ == "__main__":
    main()
