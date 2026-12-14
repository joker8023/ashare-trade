#!/usr/bin/env python3
"""
深度多因子 + 期货 CTA 叠加研究（严格样本外 + 诚实成本）
=======================================================
目标：检验在不依赖单相位运气、无未来函数、计入诚实成本的前提下，
能否通过以下三条正交路径突破单因子 F1 v3 对冲版（2022-2026 46.8%/-23.0%）的前沿：
  1) 正交横截面量价多因子选股（Amihud + 隔夜减日内 + 量价背离 + 低波动/去博彩 + 低换手），
     在同等 3 错峰×N15、ST过滤、科创<=5、可交易性约束、单边0.5%成本下运行；
  2) 股指期货多空趋势叠加（000852/000905/000300 双均线趋势 CTA，单边0.02%+空头5%贴水），
     检验与股票多头/对冲超额的相关性与组合 Calmar 提升；
  3) 多因子股票底座 + IM动态对冲 + 微盘超额急跌刹车 + 适度期货趋势叠加的联合前沿。

严格样本外划分：
  - 设计集（Design）: 2011-09-27 ~ 2023-06-30
  - 样本外（OOS）   : 2023-07-01 ~ 2026-12-09（覆盖 2024 微盘危机与 2026 全年）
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

import risk_control as R
from research.f1_lab import (
    Data, run_cohorts_realistic, ma_scale, slice_stats, survivorship_stress,
)
from research.f1_v3_hedge_guard import (
    COMMON_START, DESIGN_END, eval_hedge_with_gross, spread_ret_gross, pack_report,
)


def cs_rank(df: pd.DataFrame) -> pd.DataFrame:
    """横截面百分位排序（0~1，NaN 保持 NaN），严格逐日独立计算，无前视。"""
    return df.rank(axis=1, pct=True)


def build_orthogonal_factors(D: Data) -> dict[str, pd.DataFrame]:
    """基于 pivots_2020_clean.pkl 构建正交横截面量价因子（全部仅用 <= t 数据）。"""
    p = D.p
    o, h, l, c, v, amt, mcap = (
        p["open"], p["high"], p["low"], p["close"], p["volume"], p["amount"], p["mktcap"]
    )
    ret = D.ret
    prev_c = c.shift(1)

    # 1. Amihud_60（基准：F1 v3 核心因子）
    f_ami = D.fac

    # 2. 隔夜减日内反转（20日累计：做多隔夜强、日内弱的筹码吸筹股）
    ret_ov = (o / prev_c - 1.0).clip(-0.22, 0.22)
    ret_in = (c / o - 1.0).clip(-0.22, 0.22)
    f_ov_in = (ret_ov - ret_in).rolling(20, min_periods=10).mean()

    # 3. 纯日内反转（-20日日内收益均值）
    f_in_rev = -ret_in.rolling(20, min_periods=10).mean()

    # 4. 低波动 / 去博彩（-20日收益标准差 & -20日最大单日涨幅）
    f_lowvol = -ret.rolling(20, min_periods=10).std()
    f_nomax = -ret.rolling(20, min_periods=10).max()

    # 5. 量价背离（-20日收益率与换手/成交额变化的相关系数）
    amt_chg = np.log(amt.replace(0, np.nan)).diff()
    f_pvcorr = -ret.rolling(20, min_periods=12).corr(amt_chg)

    # 6. 低换手率（-20日日均成交额/流通市值）
    turn = (amt / mcap.replace(0, np.nan)).clip(0, 1.0)
    f_lowturn = -turn.rolling(20, min_periods=10).mean()

    # 7. 低振幅（-20日日均振幅 (H-L)/prev_C）
    amp = ((h - l) / prev_c.replace(0, np.nan)).clip(0, 0.4)
    f_lowamp = -amp.rolling(20, min_periods=10).mean()

    # 8. 20日短期反转（-20日累计收益）
    f_rev20 = -(c / c.shift(20) - 1.0)

    # 横截面标准化
    r_ami = cs_rank(f_ami)
    r_ovin = cs_rank(f_ov_in)
    r_inrev = cs_rank(f_in_rev)
    r_lowvol = cs_rank(f_lowvol)
    r_nomax = cs_rank(f_nomax)
    r_pv = cs_rank(f_pvcorr)
    r_lowturn = cs_rank(f_lowturn)
    r_lowamp = cs_rank(f_lowamp)
    r_rev20 = cs_rank(f_rev20)

    return {
        "F0_amihud60": f_ami,
        "F1_ami_lowvol": 0.65 * r_ami + 0.35 * r_lowvol,
        "F2_ami_ovin": 0.65 * r_ami + 0.35 * r_ovin,
        "F3_ami_pvcorr": 0.65 * r_ami + 0.35 * r_pv,
        "F4_ami_lowturn": 0.65 * r_ami + 0.35 * r_lowturn,
        "F5_ami_lowamp": 0.65 * r_ami + 0.35 * r_lowamp,
        "F6_ami_inrev": 0.65 * r_ami + 0.35 * r_inrev,
        "F7_ami_nomax": 0.65 * r_ami + 0.35 * r_nomax,
        "F8_ami_rev20": 0.65 * r_ami + 0.35 * r_rev20,
        # 复合多因子（均基于经典文献逻辑，先验等权/主次权，不在样本外调权）
        "M1_ami_ovin_lowvol": 0.50 * r_ami + 0.25 * r_ovin + 0.25 * r_lowvol,
        "M2_ami_ovin_pv_lv": 0.45 * r_ami + 0.20 * r_ovin + 0.20 * r_pv + 0.15 * r_lowvol,
        "M3_ami_lt_lv_ovin": 0.40 * r_ami + 0.20 * r_lowturn + 0.20 * r_lowvol + 0.20 * r_ovin,
        "M4_ami_inrev_pv_amp": 0.45 * r_ami + 0.20 * r_inrev + 0.20 * r_pv + 0.15 * r_lowamp,
        # 纯非-Amihud 正交腿（测试独立性与分散度）
        "O1_pure_ovin_lv_pv": 0.40 * r_ovin + 0.30 * r_lowvol + 0.30 * r_pv,
        "O2_pure_inrev_lt_amp": 0.40 * r_inrev + 0.30 * r_lowturn + 0.30 * r_lowamp,
    }


def run_factor_sleeve(
    D: Data,
    fac_df: pd.DataFrame,
    offsets=(0, 20, 40),
    n=15,
    rebal=60,
    size=(0.02, 0.12),
    cost=0.005,
) -> pd.Series:
    orig_fac = D.fac
    try:
        D.fac = fac_df
        r, _, _ = run_cohorts_realistic(
            D, offsets=offsets, n=n, rebal=rebal, size=size, cost=cost,
            star_cap=5, st_filter=True, tradable=True,
        )
    finally:
        D.fac = orig_fac
    return r[r.index >= pd.Timestamp(COMMON_START)]


def build_futures_cta(dates: pd.DatetimeIndex, basis_ann: float = 0.05, cost: float = 0.0002) -> dict[str, pd.Series]:
    """
    股指期货多空趋势 CTA 腿（000852 / 000905 / 000300）：
      - 严格 t-1 信号；
      - 多头不扣基差（甚至略有贴水收益，保守按 0 计），空头扣 5%/年基差贴水；
      - 每次仓位变动扣单边 0.02% 期货交易成本。
    """
    out = {}
    idx_codes = ["000852", "000905", "000300"]
    sleeves = []
    for code in idx_codes:
        s = R._index_series(code)
        if s is None or len(s) < 500:
            continue
        px = s.reindex(dates.union(s.index)).ffill().reindex(dates)
        ret = px.pct_change().fillna(0.0)
        # 多周期均线趋势信号（MA10/MA20/MA60 投票，严格 shift(1)）
        sigs = []
        for w in (10, 20, 60):
            m = px.rolling(w).mean()
            sigs.append(np.where(px > m, 1.0, -1.0))
        pos = pd.Series(np.mean(sigs, axis=0), index=dates).shift(1).fillna(0.0)
        # 波动率目标归一化到年化 15%（严格 t-1 20日波动）
        rv = ret.rolling(20).std().shift(1) * np.sqrt(252)
        vol_mult = (0.15 / rv.replace(0, np.nan)).clip(0.3, 1.5).fillna(0.8)
        eff_pos = (pos * vol_mult).clip(-1.5, 1.5)
        turn = eff_pos.diff().abs().fillna(0.0)
        short_exp = (-eff_pos).clip(lower=0.0)
        cta_ret = eff_pos * ret - turn * cost - short_exp * (basis_ann / 252.0)
        cta_ret = cta_ret[cta_ret.index >= pd.Timestamp(COMMON_START)]
        out[f"CTA_{code}"] = cta_ret
        sleeves.append(cta_ret)
    if sleeves:
        out["CTA_MULTI3"] = pd.concat(sleeves, axis=1).mean(axis=1)
    return out


def eval_dynamic_beta(
    r_stock: pd.Series,
    idx_px: pd.Series,
    idx_ret: pd.Series,
    gross_scale: pd.Series,
    bull_net: float = 1.0,
    bear_net: float = 0.0,
    deep_bear_net: float = -0.3,
    stock_cost: float = 0.008,
    hedge_cost: float = 0.0002,
    basis_ann: float = 0.05,
) -> pd.Series:
    """
    允许净敞口在深度熊市下小幅做空（例如 -0.3）：
      - idx > MA15 (+2% hyst): net = bull_net
      - idx < MA15 (-2% hyst) 且 idx >= MA60: net = bear_net
      - idx < MA15 (-2% hyst) 且 idx < MA60: net = deep_bear_net
    """
    s_ma15 = ma_scale(r_stock, idx_px, ma=15, cut=0.0, hyst=0.020)
    px = idx_px.reindex(r_stock.index.union(idx_px.index)).ffill().reindex(r_stock.index)
    below_ma60 = (px < px.rolling(60).mean()).shift(1).fillna(False)

    net_target = pd.Series(bull_net, index=r_stock.index)
    is_bear = s_ma15 < 0.5
    net_target[is_bear & (~below_ma60)] = bear_net
    net_target[is_bear & below_ma60] = deep_bear_net

    g = gross_scale.reindex(r_stock.index).fillna(1.0).clip(0.0, 1.0)
    # 期货净头寸 = net_target - g（负数为空头对冲/做空，正数为多头）
    fut_pos = net_target - g
    short_exp = (-fut_pos).clip(lower=0.0)
    g_turn = g.diff().abs().fillna(0.0)
    f_turn = fut_pos.diff().abs().fillna(0.0)
    ir = idx_ret.reindex(r_stock.index).fillna(0.0)

    return g * r_stock + fut_pos * ir - g_turn * stock_cost - f_turn * hedge_cost - short_exp * (basis_ann / 252.0)


def main():
    t0 = time.time()
    D = Data()
    asof = str(D.dates.max().date())
    print(f"数据加载完成: {D.dates[0].date()} ~ {asof} ({len(D.dates)} bars, {time.time()-t0:.1f}s)", flush=True)

    print("构建正交横截面因子...", flush=True)
    factors = build_orthogonal_factors(D)

    # 1. 测试所有因子在冻结 F1 v3 对冲 + SPRET_w5_5_c30 框架下的表现
    #    同时测试纯多头、原对冲版、带刹车对冲版
    results = []
    stock_sleeves = {}
    hedged_sleeves = {}

    s_ma15 = None
    for name, fdf in factors.items():
        t1 = time.time()
        r_stk = run_factor_sleeve(D, fdf, offsets=(0, 20, 40), n=15, rebal=60, size=(0.02, 0.12), cost=0.005)
        stock_sleeves[name] = r_stk
        if s_ma15 is None:
            s_ma15 = ma_scale(r_stk, D.idx, ma=15, cut=0.20, hyst=0.020)

        # (a) 原对冲版（MA15 cut=0.20, 5% basis）
        r_h0, _, _ = eval_hedge_with_gross(r_stk, s_ma15, pd.Series(1.0, index=r_stk.index), D.idx_ret)
        # (b) 加微盘急跌刹车 SPRET_w5_5_c30
        gs_sp5 = spread_ret_gross(r_stk, D.idx_ret, win=5, trigger=-0.05, recover=0.0, cut=0.30)
        r_hsp, g_t, _ = eval_hedge_with_gross(r_stk, s_ma15, gs_sp5, D.idx_ret)
        hedged_sleeves[name] = r_hsp

        rep_h0 = pack_report(r_h0, asof)
        rep_hsp = pack_report(r_hsp, asof)
        results.append({
            "name": name,
            "raw_hedge": rep_h0,
            "sp5_hedge": rep_hsp,
            "g_turn": round(g_t, 2),
        })
        d = rep_hsp["design"]
        o = rep_hsp["oos_2307"]
        p = rep_hsp["p22_26"]
        yr22 = [y for y in rep_hsp["yearly"] if y["year"] >= 2022]
        yr_str = " ".join(f"{y['year']%100}:{y['ret']*100:+.0f}%/{y['mdd']*100:.0f}%" for y in yr22)
        print(
            f"  {name:20s} ({time.time()-t1:4.1f}s) | "
            f"设计 {d['ann']*100:5.1f}%/{d['mdd']*100:5.1f}%/C{d['calmar']:4.2f} | "
            f"OOS {o['ann']*100:5.1f}%/{o['mdd']*100:5.1f}%/C{o['calmar']:4.2f} | "
            f"22-26 {p['ann']*100:5.1f}%/{p['mdd']*100:5.1f}% | {yr_str}",
            flush=True,
        )

    # 2. 按设计集 Calmar 排序，找最强多因子底座
    ranked_fac = sorted(results, key=lambda x: x["sp5_hedge"]["design"]["calmar"], reverse=True)
    best_fac_name = ranked_fac[0]["name"]
    print(f"\n>>> 设计集最优多因子底座: {best_fac_name} (Design Calmar={ranked_fac[0]['sp5_hedge']['design']['calmar']:.2f})", flush=True)

    # 也检查较宽市值带 (0.02, 0.20) 与较快换仓 R=30 (offsets 0,10,20) 在设计集最优多因子上的效果
    print("\n=== 检验多因子底座的市值带与换仓周期变体（以设计集最优 M-series 为基准） ===", flush=True)
    best_m_name = next((r["name"] for r in ranked_fac if r["name"].startswith("M")), best_fac_name)
    variants = []
    for tag, fname, offs, n_stk, reb, sz in [
        (f"{best_fac_name}_R30_N15", best_fac_name, (0, 10, 20), 15, 30, (0.02, 0.12)),
        (f"{best_fac_name}_R60_sz20", best_fac_name, (0, 20, 40), 15, 60, (0.02, 0.20)),
        (f"{best_m_name}_R30_N15", best_m_name, (0, 10, 20), 15, 30, (0.02, 0.12)),
        (f"{best_m_name}_R20_N15", best_m_name, (0, 7, 14), 15, 20, (0.02, 0.12)),
        (f"O1_pure_R30_N15", "O1_pure_ovin_lv_pv", (0, 10, 20), 15, 30, (0.02, 0.15)),
        (f"O2_pure_R30_N15", "O2_pure_inrev_lt_amp", (0, 10, 20), 15, 30, (0.02, 0.15)),
    ]:
        r_stk = run_factor_sleeve(D, factors[fname], offsets=offs, n=n_stk, rebal=reb, size=sz, cost=0.005)
        stock_sleeves[tag] = r_stk
        gs_sp5 = spread_ret_gross(r_stk, D.idx_ret, win=5, trigger=-0.05, recover=0.0, cut=0.30)
        r_hsp, g_t, _ = eval_hedge_with_gross(r_stk, s_ma15, gs_sp5, D.idx_ret)
        hedged_sleeves[tag] = r_hsp
        rep = pack_report(r_hsp, asof)
        variants.append({"name": tag, "sp5_hedge": rep, "g_turn": round(g_t, 2)})
        d, o, p = rep["design"], rep["oos_2307"], rep["p22_26"]
        yr22 = [y for y in rep["yearly"] if y["year"] >= 2022]
        yr_str = " ".join(f"{y['year']%100}:{y['ret']*100:+.0f}%/{y['mdd']*100:.0f}%" for y in yr22)
        print(
            f"  {tag:26s} | 设计 {d['ann']*100:5.1f}%/{d['mdd']*100:5.1f}%/C{d['calmar']:4.2f} | "
            f"OOS {o['ann']*100:5.1f}%/{o['mdd']*100:5.1f}%/C{o['calmar']:4.2f} | "
            f"22-26 {p['ann']*100:5.1f}%/{p['mdd']*100:5.1f}% | {yr_str}",
            flush=True,
        )

    # 3. 股指期货多空趋势 CTA 腿 + 相关性检验
    print("\n=== 股指期货多空趋势 CTA 独立表现及与股票超额的相关性 ===", flush=True)
    ctas = build_futures_cta(D.dates)
    base_h = hedged_sleeves[best_fac_name]
    for cname, cret in ctas.items():
        rep = pack_report(cret, asof)
        corr = float(base_h.corr(cret.reindex(base_h.index)))
        d, o, p = rep["design"], rep["oos_2307"], rep["p22_26"]
        yr22 = [y for y in rep["yearly"] if y["year"] >= 2022]
        yr_str = " ".join(f"{y['year']%100}:{y['ret']*100:+.0f}%/{y['mdd']*100:.0f}%" for y in yr22)
        print(
            f"  {cname:14s} (corr={corr:+.2f}) | 设计 {d['ann']*100:5.1f}%/{d['mdd']*100:5.1f}%/C{d['calmar']:4.2f} | "
            f"OOS {o['ann']*100:5.1f}%/{o['mdd']*100:5.1f}%/C{o['calmar']:4.2f} | {yr_str}",
            flush=True,
        )

    # 4. 组合前沿：最优多因子股票对冲腿 + 动态负 Beta + CTA 叠加（固定/无额外拟合权重）
    print("\n=== 联合组合前沿（多因子对冲 + 熊市负Beta / 期货CTA叠加） ===", flush=True)
    combos = []
    # 选取设计集前 2 名因子底座
    top_bases = list(dict.fromkeys([best_fac_name, best_m_name, "F0_amihud60"]))
    cta3 = ctas.get("CTA_MULTI3")

    for bname in top_bases:
        r_stk = stock_sleeves[bname]
        gs_sp5 = spread_ret_gross(r_stk, D.idx_ret, win=5, trigger=-0.05, recover=0.0, cut=0.30)
        # (1) 基准 SP5 对冲
        r_base = hedged_sleeves[bname]
        combos.append((f"{bname}+SP5", r_base))
        # (2) 深度熊市允许净空头 -0.3
        r_neg = eval_dynamic_beta(r_stk, D.idx, D.idx_ret, gs_sp5, bull_net=1.0, bear_net=0.0, deep_bear_net=-0.3)
        combos.append((f"{bname}+SP5+NegBeta30", r_neg))
        # (3) 叠加期货 CTA（便携 Alpha：1.0x 股票对冲 + 0.35x/0.50x 期货 CTA，期货仅需 ~12% 保证金）
        if cta3 is not None:
            for w_cta in (0.35, 0.50):
                r_c = (r_base + w_cta * cta3.reindex(r_base.index).fillna(0.0))
                combos.append((f"{bname}+SP5+{int(w_cta*100)}CTA", r_c))

    # (4) 正交双股票腿融合：50% 最优多因子(R60) + 50% O1_pure(R30) + SP5 + CTA
    if "O1_pure_R30_N15" in stock_sleeves:
        r_blend_stk = 0.60 * stock_sleeves[best_fac_name] + 0.40 * stock_sleeves["O1_pure_R30_N15"].reindex(stock_sleeves[best_fac_name].index).fillna(0.0)
        gs_b = spread_ret_gross(r_blend_stk, D.idx_ret, win=5, trigger=-0.05, recover=0.0, cut=0.30)
        r_bh, _, _ = eval_hedge_with_gross(r_blend_stk, s_ma15, gs_b, D.idx_ret)
        combos.append((f"BLEND60_{best_fac_name}_40_O1+SP5", r_bh))
        if cta3 is not None:
            combos.append((f"BLEND60_40+SP5+50CTA", r_bh + 0.50 * cta3.reindex(r_bh.index).fillna(0.0)))

    combo_reports = []
    for cname, cser in combos:
        rep = pack_report(cser, asof)
        rep["name"] = cname
        combo_reports.append(rep)
        d, o, p = rep["design"], rep["oos_2307"], rep["p22_26"]
        yr22 = [y for y in rep["yearly"] if y["year"] >= 2022]
        yr_str = " ".join(f"{y['year']%100}:{y['ret']*100:+.0f}%/{y['mdd']*100:.0f}%" for y in yr22)
        min_yr = min(y["ret"] for y in yr22)
        worst_mdd = min(y["mdd"] for y in yr22)
        print(
            f"  {cname:32s} | 设计 {d['ann']*100:5.1f}%/{d['mdd']*100:5.1f}%/C{d['calmar']:4.2f} | "
            f"OOS {o['ann']*100:5.1f}%/{o['mdd']*100:5.1f}%/C{o['calmar']:4.2f} | "
            f"22-26 {p['ann']*100:5.1f}%/{p['mdd']*100:5.1f}% (minY={min_yr*100:+.0f}%, maxDD={worst_mdd*100:.0f}%) | {yr_str}",
            flush=True,
        )

    # 选出设计集 Calmar 最高的组合做幸存者压测
    best_combo = sorted(combo_reports, key=lambda x: x["design"]["calmar"], reverse=True)[0]
    best_combo_ser = dict(combos)[best_combo["name"]]
    surv = survivorship_stress(best_combo_ser, n_slots=45, annual_delist_prob=0.03, delist_loss=-0.60)
    print(f"\n>>> 设计集最优组合 {best_combo['name']} 幸存者压测(3%退市率): 中位年化 {surv['ann_median']*100:.1f}% / 回撤 {surv['mdd_median']*100:.1f}% / Sharpe {surv['sharpe_median']:.2f}", flush=True)

    out_path = ROOT / "results" / f"deep_alpha_research_{asof.replace('-', '')}.json"
    out_path.write_text(json.dumps({
        "asof": asof,
        "design_end": DESIGN_END,
        "factor_results": results,
        "variant_results": variants,
        "combo_results": combo_reports,
        "best_combo_name": best_combo["name"],
        "best_combo_survivorship": surv,
    }, ensure_ascii=False, indent=2))
    print(f"已保存: {out_path} (总耗时 {time.time()-t0:.1f}s)", flush=True)


if __name__ == "__main__":
    main()
