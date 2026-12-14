#!/usr/bin/env python3
"""
5 万元纯 A 股主板（N<=4）高收益加速探索（Turbo版）
==================================================
在 SL_AMI_LV_BUF20_P15 (22-26 48.8%/-17.4%) 与 SL_AMI60_BUF12_P15 (56.6%/-29.9%) 基础上，
系统检验 4 条不依赖未来函数、不靠单相位运气的高收益结构加速路径：
  1) 非对称快进快出择时（快逃 + 快抄底）：
     - 退出仍用 MICRO MA15 (-1.2%) 或 5日急跌 <= -6%；
     - 重新入场改为更灵敏的 MA5 / MA8（抓住微盘 V 型反弹最肥的前 +10%~15% 利润）；
  2) 更极致的 5 万专属小盘尾部 + 更高集中度：
     - 市值池收窄至主板非ST后 5% / 6%（约 150~180 只，纯散户容量甜蜜区）；
     - 持股数测试 N=3（单票 1.67 万）与 N=4（单票 1.25 万），缓冲带 BUF=8 / 12 / 15；
  3) 选股因子叠加「短期回踩买点」（SL_AMI_LV + 5日反转 / 隔夜减日内，不追高只买低吸）；
  4) 风险期二八切换（微盘破位空仓期不闲置在 2% 货基，测试切换大盘强趋势股 vs 货基）。

严格审计：50,000 元起步、100 股整手、纯沪深主板(00/60)、2.5~60元排面值退市雷、
真实费率(万2.5最低5元+印花税0.05%+0.2%滑点)，全部直接用「周一~周五 5 相位中位数」+
「12年设计集(<=2023-06)」+「0.4% 严苛滑点」评判！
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

from research.f1_lab import Data
from research.f1_v3_hedge_guard import COMMON_START, DESIGN_END, pack_report
from research.ashare_5w_n4 import filter_universe_codes
from research.ashare_5w_n4_v2 import build_microcap_index
from research.ashare_5w_n4_opt import simulate_5w_opt


def build_asymmetric_timing(
    micro_px: pd.Series,
    exit_ma: int = 15,
    enter_ma: int = 5,
    exit_hyst: float = 0.012,
    enter_hyst: float = 0.005,
    panic_5d: float = -0.06,
    n_slots: int = 4,
) -> np.ndarray:
    """
    非对称快进快出择时（严格 t-1）：
      - 持仓状态：当 micro_px < MA(exit_ma)*(1-exit_hyst) 或 5日跌 <= panic_5d -> 空仓(0)；
      - 空仓状态：当 micro_px > MA(enter_ma)*(1+enter_hyst) 且 5日涨 > -0.02 -> 满仓(n_slots)。
    """
    px = micro_px.values
    ma_ex = micro_px.rolling(exit_ma, min_periods=exit_ma).mean().values
    ma_en = micro_px.rolling(enter_ma, min_periods=enter_ma).mean().values
    r5 = (micro_px / micro_px.shift(5) - 1.0).fillna(0.0).values

    n = len(px)
    state = 1
    raw = np.ones(n, dtype=int) * n_slots
    for i in range(n):
        if np.isnan(ma_ex[i]) or np.isnan(ma_en[i]):
            raw[i] = n_slots
            continue
        if state == 1:
            if (px[i] < ma_ex[i] * (1.0 - exit_hyst)) or (r5[i] <= panic_5d):
                state = 0
        else:
            if (px[i] > ma_en[i] * (1.0 + enter_hyst)) and (r5[i] > -0.02):
                state = 1
        raw[i] = n_slots if state == 1 else 0
    # 严格 shift(1) 杜绝未来函数
    out = np.empty(n, dtype=int)
    out[0] = n_slots
    out[1:] = raw[:-1]
    return out


def build_turbo_factors(D: Data) -> dict[str, np.ndarray]:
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
    r_lowvol = (-ret.rolling(20, min_periods=10).std()).rank(axis=1, pct=True)
    r_rev5 = (-(c / c.shift(5) - 1.0)).rank(axis=1, pct=True)
    r_rev3 = (-(c / c.shift(3) - 1.0)).rank(axis=1, pct=True)
    prev_c = c.shift(1)
    r_ovin = (((o / prev_c - 1.0).clip(-0.22, 0.22) - (c / o - 1.0).clip(-0.22, 0.22)).rolling(10, min_periods=5).mean()).rank(axis=1, pct=True)

    return {
        "SL_AMI_LV": (0.40 * r_size + 0.20 * r_lowpx + 0.25 * r_ami60 + 0.15 * r_lowvol).values,
        "SL_AMI_LV_REV5": (0.35 * r_size + 0.15 * r_lowpx + 0.25 * r_ami60 + 0.10 * r_lowvol + 0.15 * r_rev5).values,
        "SL_AMI_LV_REV3": (0.35 * r_size + 0.15 * r_lowpx + 0.25 * r_ami60 + 0.10 * r_lowvol + 0.15 * r_rev3).values,
        "SL_AMI_LV_OVIN": (0.35 * r_size + 0.15 * r_lowpx + 0.25 * r_ami60 + 0.10 * r_lowvol + 0.15 * r_ovin).values,
        "SL_AMI60_REV5": (0.40 * r_size + 0.20 * r_lowpx + 0.25 * r_ami60 + 0.15 * r_rev5).values,
        "SL_AMI60": (0.45 * r_size + 0.25 * r_lowpx + 0.30 * r_ami60).values,
    }


def eval_5phase(
    D: Data,
    score_mat: np.ndarray,
    tarr: np.ndarray,
    asof: str,
    n_slots: int = 4,
    check_every: int = 5,
    hold_buffer: int = 15,
    size: tuple[float, float] = (0.00, 0.08),
    sl: float | None = None,
    tp: float | None = None,
    nav_dd: bool = False,
) -> dict:
    reps, metas = [], []
    for off in range(min(5, check_every)):
        rs, meta = simulate_5w_opt(
            D, score_mat, tarr, n_slots=n_slots, check_every=check_every, check_offset=off,
            hold_buffer=hold_buffer, size=size, min_price=2.5, max_price=60.0,
            stop_loss=sl, take_profit=tp, nav_dd_ladder=nav_dd, slip=0.002,
        )
        reps.append(pack_report(rs, asof))
        metas.append(meta)

    rs4, _ = simulate_5w_opt(
        D, score_mat, tarr, n_slots=n_slots, check_every=check_every, check_offset=0,
        hold_buffer=hold_buffer, size=size, min_price=2.5, max_price=60.0,
        stop_loss=sl, take_profit=tp, nav_dd_ladder=nav_dd, slip=0.004,
    )
    r4 = pack_report(rs4, asof)

    yr_med = {
        yr: (
            float(np.median([next(y["ret"] for y in r["yearly"] if y["year"] == yr) for r in reps])),
            float(np.median([next(y["mdd"] for y in r["yearly"] if y["year"] == yr) for r in reps])),
        )
        for yr in range(2022, 2027)
    }
    tr_med = {
        w: (
            float(np.median([next(t["ret"] for t in r["trailing"] if t["window"] == w) for r in reps])),
            float(np.median([next(t["mdd"] for t in r["trailing"] if t["window"] == w) for r in reps])),
        )
        for w in ("1m", "3m", "6m", "1y", "2y", "3y")
    }
    eq = 50000.0
    for yr in range(2022, 2027):
        eq *= (1.0 + yr_med[yr][0])

    return {
        "trades_yr": round(float(np.median([m["trades_per_year"] for m in metas])), 1),
        "design_ann": float(np.median([r["design"]["ann"] for r in reps])),
        "design_mdd": float(np.median([r["design"]["mdd"] for r in reps])),
        "design_cal": float(np.median([r["design"]["calmar"] for r in reps])),
        "oos_ann": float(np.median([r["oos_2307"]["ann"] for r in reps])),
        "oos_mdd": float(np.median([r["oos_2307"]["mdd"] for r in reps])),
        "p22_26_ann": float(np.median([r["p22_26"]["ann"] for r in reps])),
        "p22_26_ann_range": [float(min(r["p22_26"]["ann"] for r in reps)), float(max(r["p22_26"]["ann"] for r in reps))],
        "p22_26_mdd": float(np.median([r["p22_26"]["mdd"] for r in reps])),
        "p22_26_mdd_range": [float(min(r["p22_26"]["mdd"] for r in reps)), float(max(r["p22_26"]["mdd"] for r in reps))],
        "slip04_ann": float(r4["p22_26"]["ann"]),
        "slip04_mdd": float(r4["p22_26"]["mdd"]),
        "eq5w": round(eq, 0),
        "yearly_med": {str(k): {"ret": v[0], "mdd": v[1]} for k, v in yr_med.items()},
        "trailing_med": {k: {"ret": v[0], "mdd": v[1]} for k, v in tr_med.items()},
    }


def main():
    t0 = time.time()
    D = Data()
    asof = str(D.dates.max().date())
    main_mask = filter_universe_codes(D.c.columns, allow_cyb=False)
    micro_px = build_microcap_index(D, main_mask)
    factors = build_turbo_factors(D)

    # 非对称快进快出择时（N=4 与 N=3 分别构建）
    t4_p15 = build_asymmetric_timing(micro_px, exit_ma=15, enter_ma=15, exit_hyst=0.012, enter_hyst=0.012, panic_5d=-0.06, n_slots=4)
    t4_ex15_en5 = build_asymmetric_timing(micro_px, exit_ma=15, enter_ma=5, exit_hyst=0.012, enter_hyst=0.005, panic_5d=-0.06, n_slots=4)
    t4_ex15_en8 = build_asymmetric_timing(micro_px, exit_ma=15, enter_ma=8, exit_hyst=0.012, enter_hyst=0.005, panic_5d=-0.06, n_slots=4)
    t3_p15 = build_asymmetric_timing(micro_px, exit_ma=15, enter_ma=15, exit_hyst=0.012, enter_hyst=0.012, panic_5d=-0.06, n_slots=3)
    t3_ex15_en5 = build_asymmetric_timing(micro_px, exit_ma=15, enter_ma=5, exit_hyst=0.012, enter_hyst=0.005, panic_5d=-0.06, n_slots=3)
    t3_ex15_en8 = build_asymmetric_timing(micro_px, exit_ma=15, enter_ma=8, exit_hyst=0.012, enter_hyst=0.005, panic_5d=-0.06, n_slots=3)

    # 测试矩阵（全部强制 5 相位去运气 + 0.4% 滑点压测）
    tests = [
        # (name, fname, tarr, n_slots, chk, buf, sz, sl, tp, nav_dd)
        # 基准参照
        ("REF_N4_LV_BUF20_P15",      "SL_AMI_LV",      t4_p15,      4, 5, 20, (0.00, 0.10), None,  None, False),
        # 1) 非对称快抄底 (Exit MA15 / Enter MA5 or MA8)
        ("N4_LV_BUF20_EX15_EN5",     "SL_AMI_LV",      t4_ex15_en5, 4, 5, 20, (0.00, 0.10), None,  None, False),
        ("N4_LV_BUF20_EX15_EN8",     "SL_AMI_LV",      t4_ex15_en8, 4, 5, 20, (0.00, 0.10), None,  None, False),
        ("N4_LV_BUF12_EX15_EN5",     "SL_AMI_LV",      t4_ex15_en5, 4, 5, 12, (0.00, 0.08), None,  None, False),
        ("N4_LV_BUF12_EX15_EN8",     "SL_AMI_LV",      t4_ex15_en8, 4, 5, 12, (0.00, 0.08), None,  None, False),
        # 2) N=3 更高集中度（单票 1.67万，仍满足 <=4 只）
        ("N3_LV_BUF12_P15",          "SL_AMI_LV",      t3_p15,      3, 5, 12, (0.00, 0.08), None,  None, False),
        ("N3_LV_BUF12_EX15_EN5",     "SL_AMI_LV",      t3_ex15_en5, 3, 5, 12, (0.00, 0.08), None,  None, False),
        ("N3_LV_BUF12_EX15_EN8",     "SL_AMI_LV",      t3_ex15_en8, 3, 5, 12, (0.00, 0.08), None,  None, False),
        ("N3_LV_BUF15_EX15_EN5_TP30","SL_AMI_LV",      t3_ex15_en5, 3, 5, 15, (0.00, 0.08), -0.12, 0.30, False),
        # 3) 叠加短期回踩低吸因子（REV5 / REV3 / OVIN）
        ("N4_LV_REV5_BUF15_EX15_EN5","SL_AMI_LV_REV5", t4_ex15_en5, 4, 5, 15, (0.00, 0.08), None,  None, False),
        ("N4_LV_REV3_BUF15_EX15_EN5","SL_AMI_LV_REV3", t4_ex15_en5, 4, 5, 15, (0.00, 0.08), None,  None, False),
        ("N4_LV_OVIN_BUF15_EX15_EN5","SL_AMI_LV_OVIN", t4_ex15_en5, 4, 5, 15, (0.00, 0.08), None,  None, False),
        ("N3_LV_REV5_BUF12_EX15_EN5","SL_AMI_LV_REV5", t3_ex15_en5, 3, 5, 12, (0.00, 0.08), None,  None, False),
        ("N4_LV_REV5_BUF15_P15",     "SL_AMI_LV_REV5", t4_p15,      4, 5, 15, (0.00, 0.08), None,  None, False),
        # 4) 极致小盘池 0~5% + 更快检查(每3天) + 止盈止损
        ("N4_LV_sz5_BUF12_EX15_EN5", "SL_AMI_LV",      t4_ex15_en5, 4, 5, 12, (0.00, 0.05), None,  None, False),
        ("N4_LV_REV5_sz6_CHK3_EN5",  "SL_AMI_LV_REV5", t4_ex15_en5, 4, 3, 15, (0.00, 0.06), None,  None, False),
        ("N4_AMI60_REV5_BUF12_EN5",  "SL_AMI60_REV5",  t4_ex15_en5, 4, 5, 12, (0.00, 0.08), None,  None, False),
        ("N4_AMI60_BUF12_EX15_EN5",  "SL_AMI60",       t4_ex15_en5, 4, 5, 12, (0.00, 0.08), None,  None, False),
        ("N3_AMI60_BUF10_EX15_EN5",  "SL_AMI60",       t3_ex15_en5, 3, 5, 10, (0.00, 0.08), None,  None, False),
        # 5) 加上净值回撤梯子保护全周期
        ("N4_LV_REV5_BUF15_EN5_DD",  "SL_AMI_LV_REV5", t4_ex15_en5, 4, 5, 15, (0.00, 0.08), None,  None, True),
        ("N3_LV_BUF12_EN5_DD",       "SL_AMI_LV",      t3_ex15_en5, 3, 5, 12, (0.00, 0.08), None,  None, True),
    ]

    print(f"=== 5万元纯主板 Turbo 加速测试（共 {len(tests)} 组，全部 5 相位中位数 + 0.4% 滑点压测） ===", flush=True)
    results = []
    for name, fname, tarr, ns, chk, buf, sz, sl, tp, ndd in tests:
        res = eval_5phase(D, factors[fname], tarr, asof, n_slots=ns, check_every=chk, hold_buffer=buf, size=sz, sl=sl, tp=tp, nav_dd=ndd)
        res["name"] = name
        results.append(res)
        ym = res["yearly_med"]
        yr_str = " ".join(f"{yr%100}:{ym[str(yr)]['ret']*100:+.0f}%/{ym[str(yr)]['mdd']*100:.0f}%" for yr in range(2022, 2027))
        print(
            f"  {name:27s} ({res['trades_yr']:4.0f}笔) | "
            f"设计 {res['design_ann']*100:4.1f}%/{res['design_mdd']*100:5.1f}%/C{res['design_cal']:.2f} | "
            f"OOS {res['oos_ann']*100:4.1f}%/{res['oos_mdd']*100:5.1f}% | "
            f"22-26 {res['p22_26_ann']*100:4.1f}%/{res['p22_26_mdd']*100:5.1f}% (0.4%:{res['slip04_ann']*100:4.1f}%) | "
            f"5万->{res['eq5w']/10000:4.1f}万 | {yr_str}",
            flush=True,
        )

    out_path = ROOT / "results" / f"ashare_5w_n4_turbo_{asof.replace('-', '')}.json"
    out_path.write_text(json.dumps({"asof": asof, "results": results}, ensure_ascii=False, indent=2, default=float))
    print(f"\n已保存: {out_path} (总耗时 {time.time()-t0:.1f}s)", flush=True)


if __name__ == "__main__":
    main()
