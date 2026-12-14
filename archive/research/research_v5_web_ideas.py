#!/usr/bin/env python3
"""
V5 外部量化研究启发优化实证（严格设计集 + 15年全周期 + 5相位 + 0.4%滑点压测）
===========================================================================
基于网络量化研究（MSCI/华泰拥挤度、A股OHLC量价结构、4月财报季效应、流动性门槛、大小盘避险轮动），
在最佳底座 SPLIT_2TS10_2LV_P15 / SPLIT_2TS10_2LV_TP 上逐项做消融实证（零未来函数，strict t-1）：
  1) LV腿流动性过滤 (min_trad20=18, min_adv20=300万/500万) —— 解决 0.4% 滑点短板
  2) OHLC 新量价因子（此前完全未使用 open/high/low/volume）：
     - LOW_AMP20   : 低日内振幅 mean((H-L)/prev_C)
     - PV_CORR20   : 负量价相关性 -corr(C, V, 20)
     - NO_INTRA20  : 负日内涨幅 -mean(C/O - 1)（剔除日内散户追高）
     - LOW_USHAD20 : 低上影线 -mean((H - max(O,C))/C)（剔除频繁拉高出货）
     分别加入 TS10 / LV 或构建增强组合
  3) 微盘拥挤度 & 跌停恐慌择时：
     - CROWD_AMT   : 微盘成交额占全市场占比处于近250日>92%分位且破MA10时减半仓(只留LV腿)
     - LIMDN_BRAKE : 主板跌停家数占比 > 3% 时次日提前空仓
  4) A股财报季日历效应（4月决断）：
     - APR_HALF    : 4月全月降半仓（仅留防守LV腿2只）
     - APR_FLAT    : 4月全月空仓
     - APR_LATE    : 4月15日~30日空仓（年报集中暴雷窗口）
  5) 熊市大盘避险轮动（100%纯A股）：
     - 当微盘P15空仓时，若主板大盘(前10%市值等权指数)站上MA20，则切换持有大盘低波前4股，否则现金。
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
from research.f1_v3_hedge_guard import COMMON_START, WINDOWS, pack_report
from research.ashare_5w_n4_v2 import build_microcap_index
from research.ashare_5w_n4_v3 import build_v3_factors
from research.research_v4_stage2_design import build_stage2_timings, prepare_ctx
from research.research_v4_stage3_design import build_stage3_factors
from research.research_v4_split_audit import simulate_split_shared, audit_runner


def build_ohlc_factors(D: Data) -> dict[str, np.ndarray]:
    dates, cols = D.dates, D.c.columns
    o = D.p["open"].reindex(index=dates, columns=cols).replace(0, np.nan)
    h = D.p["high"].reindex(index=dates, columns=cols).replace(0, np.nan)
    l = D.p["low"].reindex(index=dates, columns=cols).replace(0, np.nan)
    c = D.c.reindex(index=dates, columns=cols).replace(0, np.nan)
    v = D.p["volume"].reindex(index=dates, columns=cols).replace(0, np.nan)
    amt = D.amount.reindex(index=dates, columns=cols).replace(0, np.nan)
    mcap = D.mktcap.reindex(index=dates, columns=cols).replace(0, np.nan)
    raw_c = D.p["raw_close"].reindex(index=dates, columns=cols).replace(0, np.nan)
    ret = D.ret.reindex(index=dates, columns=cols)

    # 基础组件
    r_size = (-np.log(mcap)).rank(axis=1, pct=True)
    r_lowpx = (-np.log(raw_c)).rank(axis=1, pct=True)
    r_ami60 = D.fac.reindex(index=dates, columns=cols).rank(axis=1, pct=True)
    turn = (amt / mcap).clip(0, 1.0)
    r_turnstd = (-turn.rolling(20, min_periods=10).std()).rank(axis=1, pct=True)
    r_lowvol = (-ret.rolling(20, min_periods=10).std()).rank(axis=1, pct=True)

    # 新 OHLC 量价组件（严格当日收盘可得，模拟时使用 t-1）
    amp = ((h - l) / c.shift(1)).clip(0, 0.30)
    r_lowamp = (-amp.rolling(20, min_periods=10).mean()).rank(axis=1, pct=True)

    intra = (c / o - 1.0).clip(-0.20, 0.20)
    r_nointra = (-intra.rolling(20, min_periods=10).mean()).rank(axis=1, pct=True)

    ushad = ((h - np.maximum(o, c)) / c).clip(0, 0.20)
    r_lowushad = (-ushad.rolling(20, min_periods=10).mean()).rank(axis=1, pct=True)

    # 20日量价相关性（低/负相关更好：缩量稳涨，剔除放量滞涨）
    pv_corr = c.rolling(20, min_periods=12).corr(np.log1p(v))
    r_pvcorr = (-pv_corr).rank(axis=1, pct=True)

    # 组合新因子
    # 1) TS10 + OHLC 增强
    ts10_amp = (0.40 * r_size + 0.21 * r_lowpx + 0.23 * r_ami60 + 0.08 * r_turnstd + 0.08 * r_lowamp).values
    ts10_pv = (0.40 * r_size + 0.21 * r_lowpx + 0.23 * r_ami60 + 0.08 * r_turnstd + 0.08 * r_pvcorr).values
    ts10_nointra = (0.40 * r_size + 0.21 * r_lowpx + 0.23 * r_ami60 + 0.08 * r_turnstd + 0.08 * r_nointra).values
    ts10_ushad = (0.40 * r_size + 0.21 * r_lowpx + 0.23 * r_ami60 + 0.08 * r_turnstd + 0.08 * r_lowushad).values
    ts10_ohlc = (0.38 * r_size + 0.20 * r_lowpx + 0.22 * r_ami60 + 0.08 * r_turnstd + 0.06 * r_lowamp + 0.06 * r_nointra).values

    # 2) LV + OHLC 增强（用更干净的低振幅/低上影/量价负相关替代或补充收盘低波）
    lv_amp = (0.40 * r_size + 0.20 * r_lowpx + 0.25 * r_ami60 + 0.15 * r_lowamp).values
    lv_nointra = (0.40 * r_size + 0.20 * r_lowpx + 0.25 * r_ami60 + 0.08 * r_lowvol + 0.07 * r_nointra).values
    lv_pv = (0.40 * r_size + 0.20 * r_lowpx + 0.25 * r_ami60 + 0.08 * r_lowvol + 0.07 * r_pvcorr).values
    lv_ushad = (0.40 * r_size + 0.20 * r_lowpx + 0.25 * r_ami60 + 0.08 * r_lowvol + 0.07 * r_lowushad).values
    lv_ohlc = (0.38 * r_size + 0.18 * r_lowpx + 0.24 * r_ami60 + 0.08 * r_lowamp + 0.06 * r_nointra + 0.06 * r_pvcorr).values

    return {
        "TS10_AMP": ts10_amp,
        "TS10_PV": ts10_pv,
        "TS10_NOINTRA": ts10_nointra,
        "TS10_USHAD": ts10_ushad,
        "TS10_OHLC": ts10_ohlc,
        "LV_AMP": lv_amp,
        "LV_NOINTRA": lv_nointra,
        "LV_PV": lv_pv,
        "LV_USHAD": lv_ushad,
        "LV_OHLC": lv_ohlc,
        "BIG_LOWVOL": (0.50 * (-r_size) + 0.50 * r_lowvol).values,  # 大盘低波（仅用于避险测试）
    }


def build_extra_signals(D: Data, ctx: dict, micro_px: pd.Series, p15_arr: np.ndarray) -> dict[str, np.ndarray]:
    dates = D.dates
    main_mask = ctx["univ_mask"]
    mcap = ctx["mcap"]
    ret = ctx["ret"]
    st = ctx["st_mask"]
    seas = ctx["seas"]
    amt = D.amount.reindex(index=dates, columns=D.c.columns).fillna(0.0).values

    # 1) 微盘成交额占比拥挤度（后10%主板非ST成交额 / 全部主板成交额）
    T = len(dates)
    micro_share = np.full(T, np.nan)
    limdn_ratio = np.zeros(T)
    for i in range(T):
        val = main_mask & (~st[i]) & seas[i] & np.isfinite(mcap[i]) & (mcap[i] > 0)
        n_val = val.sum()
        if n_val >= 50:
            q10 = np.quantile(mcap[i, val], 0.10)
            micro_m = val & (mcap[i] <= q10)
            tot_amt = amt[i, val].sum()
            if tot_amt > 0:
                micro_share[i] = amt[i, micro_m].sum() / tot_amt
            r_val = ret[i, val]
            limdn_ratio[i] = float(np.sum(np.isfinite(r_val) & (r_val <= -0.095))) / float(n_val)

    ms_s = pd.Series(micro_share, index=dates).rolling(20, min_periods=10).mean()
    ms_pct = ms_s.rolling(250, min_periods=120).rank(pct=True).shift(1).fillna(0.5).values
    dummy = pd.Series(0.0, index=dates)
    s_m10 = ma_scale(dummy, micro_px, ma=10, cut=0.0, hyst=0.008).values

    # 拥挤且破MA10：停掉进攻腿 TS10（0只），保留防守腿 LV（2只）
    crowd_hit = (ms_pct >= 0.92) & (s_m10 < 0.5)
    limdn_prev = pd.Series(limdn_ratio, index=dates).shift(1).fillna(0.0).values
    limdn_hit = limdn_prev >= 0.03

    p15_2 = np.where(p15_arr > 0, 2, 0)
    # 4月财报季日历信号（严格基于日期，无未来函数）
    months = dates.month.values
    days = dates.day.values
    is_apr = (months == 4)
    is_apr_late = (months == 4) & (days >= 15)

    return {
        "P15_2": p15_2,
        "TS_CROWD": np.where(crowd_hit, 0, p15_2),
        "P15_LIMDN": np.where(limdn_hit, 0, p15_2),
        "TS_APR_ZERO": np.where(is_apr, 0, p15_2),
        "P15_APR_ZERO": np.where(is_apr, 0, p15_2),
        "P15_APRLATE_ZERO": np.where(is_apr_late, 0, p15_2),
    }


def main():
    t0 = time.time()
    D = Data()
    asof = str(D.dates.max().date())
    ctx = prepare_ctx(D)
    main_mask = ctx["univ_mask"]
    micro_px = build_microcap_index(D, main_mask)
    v3_fac = build_v3_factors(D)
    s3_fac = build_stage3_factors(D)
    timings = build_stage2_timings(D, micro_px, main_mask)
    ohlc_fac = build_ohlc_factors(D)
    sigs = build_extra_signals(D, ctx, micro_px, timings["P15"])
    print(f"因子与信号构建完成 ({time.time()-t0:.1f}s)", flush=True)

    p15_2 = sigs["P15_2"]
    ts_base = dict(score_mat=s3_fac["TS10"], slot_target_arr=p15_2, n_slots=2, hold_buffer=12, size=(0.0, 0.10), min_trad20=18, min_adv20=3e6)
    lv_base = dict(score_mat=v3_fac["SL_AMI_LV"], slot_target_arr=p15_2, n_slots=2, hold_buffer=20, size=(0.0, 0.10))
    lv_tp   = {**lv_base, "stop_loss": -0.12, "take_profit": 0.30}

    tests = [
        # 基准对照
        ("0_BASE_2TS10_2LV",        ts_base, lv_base),
        ("0_BASE_2TS10_2LV_TP",     ts_base, lv_tp),

        # 方向一：补齐 LV 腿流动性门槛（解决 0.4% 滑点短板）
        ("1_LIQ3M_PURE",            ts_base, {**lv_base, "min_trad20": 18, "min_adv20": 3e6}),
        ("1_LIQ3M_TP",              ts_base, {**lv_tp,   "min_trad20": 18, "min_adv20": 3e6}),
        ("1_LIQ5M_TP",              {**ts_base, "min_adv20": 5e6}, {**lv_tp, "min_trad20": 18, "min_adv20": 5e6}),

        # 方向二：OHLC 新量价因子（单因子消融）
        ("2_OHLC_AMP_BOTH",         {**ts_base, "score_mat": ohlc_fac["TS10_AMP"]},     {**lv_tp, "score_mat": ohlc_fac["LV_AMP"],     "min_trad20": 18, "min_adv20": 3e6}),
        ("2_OHLC_NOINTRA_BOTH",     {**ts_base, "score_mat": ohlc_fac["TS10_NOINTRA"]}, {**lv_tp, "score_mat": ohlc_fac["LV_NOINTRA"], "min_trad20": 18, "min_adv20": 3e6}),
        ("2_OHLC_PVCORR_BOTH",      {**ts_base, "score_mat": ohlc_fac["TS10_PV"]},      {**lv_tp, "score_mat": ohlc_fac["LV_PV"],      "min_trad20": 18, "min_adv20": 3e6}),
        ("2_OHLC_USHAD_BOTH",       {**ts_base, "score_mat": ohlc_fac["TS10_USHAD"]},   {**lv_tp, "score_mat": ohlc_fac["LV_USHAD"],   "min_trad20": 18, "min_adv20": 3e6}),
        ("2_OHLC_COMBO_BOTH",       {**ts_base, "score_mat": ohlc_fac["TS10_OHLC"]},    {**lv_tp, "score_mat": ohlc_fac["LV_OHLC"],    "min_trad20": 18, "min_adv20": 3e6}),

        # 方向三：微盘拥挤度 & 跌停恐慌择时
        ("3_CROWD_CUT_TS",          {**ts_base, "slot_target_arr": sigs["TS_CROWD"]},   {**lv_tp, "min_trad20": 18, "min_adv20": 3e6}),
        ("3_LIMDN3_BRAKE",          {**ts_base, "slot_target_arr": sigs["P15_LIMDN"]},  {**lv_tp, "slot_target_arr": sigs["P15_LIMDN"], "min_trad20": 18, "min_adv20": 3e6}),

        # 方向四：4月财报季日历风控
        ("4_APR_HALF_LVONLY",       {**ts_base, "slot_target_arr": sigs["TS_APR_ZERO"]}, {**lv_tp, "min_trad20": 18, "min_adv20": 3e6}),
        ("4_APR_ALL_FLAT",          {**ts_base, "slot_target_arr": sigs["P15_APR_ZERO"]},{**lv_tp, "slot_target_arr": sigs["P15_APR_ZERO"], "min_trad20": 18, "min_adv20": 3e6}),
        ("4_APRLATE_FLAT",          {**ts_base, "slot_target_arr": sigs["P15_APRLATE_ZERO"]}, {**lv_tp, "slot_target_arr": sigs["P15_APRLATE_ZERO"], "min_trad20": 18, "min_adv20": 3e6}),
    ]

    results = []
    print("\n================ V5 网络量化思路消融实证 (5相位中位数, clean_val=True) ================", flush=True)
    for name, la, lb in tests:
        r = audit_runner(asof, name, lambda off, sl, a=la, b=lb: simulate_split_shared(ctx, a, b, check_offset=off, slip=sl))
        results.append(r)
        f, d, o, p = r["full"], r["design"], r["oos_2307"], r["p22_26"]
        y24, y25, y26 = r["yearly_med"]["2024"], r["yearly_med"]["2025"], r["yearly_med"]["2026"]
        print(
            f"  {name:22s} ({r['trades_yr']:4.0f}笔) | "
            f"全 {f['ann']*100:4.1f}%/{f['mdd']*100:5.1f}%/C{f['calmar']:.2f} | "
            f"设 {d['ann']*100:4.1f}%/{d['mdd']*100:5.1f}% | "
            f"OOS {o['ann']*100:4.1f}%/{o['mdd']*100:5.1f}% | "
            f"22-26 {p['ann']*100:4.1f}%/{p['mdd']*100:5.1f}% (0.4%:{r['slip04_off0']['p22_26_ann']*100:4.1f}%) | "
            f"24:{y24['ret']*100:+.0f}% 25:{y25['ret']*100:+.0f}% 26:{y26['ret']*100:+.1f}%/{y26['mdd']*100:.1f}%",
            flush=True,
        )

    out_path = ROOT / "results" / f"v5_web_ideas_{asof.replace('-', '')}.json"
    out_path.write_text(json.dumps({"asof": asof, "results": results}, ensure_ascii=False, indent=2))
    print(f"\n已保存: {out_path} ({time.time()-t0:.1f}s)", flush=True)


if __name__ == "__main__":
    main()
