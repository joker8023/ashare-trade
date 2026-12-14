#!/usr/bin/env python3
"""
V4 研究 Stage 3：严格在设计集 (<= 2023-06-30) 上围绕 Stage 2 优胜主线
  (TS10 / TS12 / TS08 × N=3/4 × size=0~8%/0~10% × LAD_15_20/P15/BR25 × 止盈止损)
做精细稳健性筛选（5 相位中位数），严禁查看 OOS！
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from research.f1_lab import Data
from research.ashare_5w_n4_v2 import build_microcap_index
from research.research_v4_stage2_design import (
    build_stage2_timings, prepare_ctx, eval_5p,
)


def build_stage3_factors(D: Data) -> dict[str, np.ndarray]:
    dates, cols = D.dates, D.c.columns
    ret = D.ret.reindex(index=dates, columns=cols)
    amt = D.amount.reindex(index=dates, columns=cols).replace(0, np.nan)
    mcap = D.mktcap.reindex(index=dates, columns=cols).replace(0, np.nan)
    raw_c = D.p["raw_close"].reindex(index=dates, columns=cols).replace(0, np.nan)

    r_size = (-np.log(mcap)).rank(axis=1, pct=True)
    r_lowpx = (-np.log(raw_c)).rank(axis=1, pct=True)
    r_ami60 = D.fac.reindex(index=dates, columns=cols).rank(axis=1, pct=True)
    turn = (amt / mcap).clip(0, 1.0)
    r_turnstd = (-turn.rolling(20, min_periods=10).std()).rank(axis=1, pct=True)
    r_lowturn = (-turn.rolling(20, min_periods=10).mean()).rank(axis=1, pct=True)
    r_nomax20 = (-ret.rolling(20, min_periods=10).max()).rank(axis=1, pct=True)

    return {
        "TS08": (0.43 * r_size + 0.24 * r_lowpx + 0.25 * r_ami60 + 0.08 * r_turnstd).values,
        "TS10": (0.42 * r_size + 0.23 * r_lowpx + 0.25 * r_ami60 + 0.10 * r_turnstd).values,
        "TS12": (0.41 * r_size + 0.22 * r_lowpx + 0.25 * r_ami60 + 0.12 * r_turnstd).values,
        "TS15": (0.40 * r_size + 0.20 * r_lowpx + 0.25 * r_ami60 + 0.15 * r_turnstd).values,
        "TS08_LT05": (0.42 * r_size + 0.22 * r_lowpx + 0.23 * r_ami60 + 0.08 * r_turnstd + 0.05 * r_lowturn).values,
        "TS10_MAX05": (0.42 * r_size + 0.20 * r_lowpx + 0.23 * r_ami60 + 0.10 * r_turnstd + 0.05 * r_nomax20).values,
    }


def main():
    t0 = time.time()
    D = Data()
    ctx = prepare_ctx(D)
    main_mask = ctx["univ_mask"]
    micro_px = build_microcap_index(D, main_mask)
    factors = build_stage3_factors(D)
    timings = build_stage2_timings(D, micro_px, main_mask)

    # 额外测试：LAD_15_20 + 广度BR22保护；以及 N=3 的对应梯子
    p15 = timings["P15"]
    lad1520 = timings["LAD_15_20"]
    c_main = D.c.loc[:, main_mask]
    br20 = ((c_main > c_main.rolling(20, min_periods=10).mean()).sum(axis=1) / c_main.notna().sum(axis=1)).shift(1).fillna(0.5).values
    timings["LAD1520_BR22"] = np.where(br20 < 0.22, 0, lad1520)
    # N=3 对应的 15/20 梯子 (3 / 2 / 0)
    timings["LAD1520_N3"] = np.where(lad1520 == 4, 3, lad1520)
    timings["LAD1520_N3_BR22"] = np.where(br20 < 0.22, 0, timings["LAD1520_N3"])

    tests = [
        # N=4 家族
        ("TS08_N4_B12_P15",       "TS08",       "P15",            4, 5, 12, (0.00, 0.10), None,  None, 18, 3e6),
        ("TS10_N4_B12_P15",       "TS10",       "P15",            4, 5, 12, (0.00, 0.10), None,  None, 18, 3e6),
        ("TS12_N4_B12_P15",       "TS12",       "P15",            4, 5, 12, (0.00, 0.10), None,  None, 18, 3e6),
        ("TS10_N4_B15_P15",       "TS10",       "P15",            4, 5, 15, (0.00, 0.10), None,  None, 18, 3e6),
        ("TS10_N4_B12_sz08_P15",  "TS10",       "P15",            4, 5, 12, (0.00, 0.08), None,  None, 18, 3e6),
        ("TS10_N4_B12_LAD1520",   "TS10",       "LAD_15_20",      4, 5, 12, (0.00, 0.10), None,  None, 18, 3e6),
        ("TS10_N4_B12_L1520_BR",  "TS10",       "LAD1520_BR22",   4, 5, 12, (0.00, 0.10), None,  None, 18, 3e6),
        ("TS10_N4_B12_BR25",      "TS10",       "P15_BR25",       4, 5, 12, (0.00, 0.10), None,  None, 18, 3e6),
        ("TS10_N4_B12_P15_TP35",  "TS10",       "P15",            4, 5, 12, (0.00, 0.10), -0.12, 0.35, 18, 3e6),
        ("TS10_N4_B12_P15_TP40",  "TS10",       "P15",            4, 5, 12, (0.00, 0.10), -0.15, 0.40, 18, 3e6),
        ("TS08_LT05_N4_B12_P15",  "TS08_LT05",  "P15",            4, 5, 12, (0.00, 0.10), None,  None, 18, 3e6),
        ("TS10_MAX05_N4_B12_P15", "TS10_MAX05", "P15",            4, 5, 12, (0.00, 0.10), None,  None, 18, 3e6),
        # N=3 家族
        ("TS10_N3_B10_sz08_P15",  "TS10",       "P15",            3, 5, 10, (0.00, 0.08), None,  None, 18, 3e6),
        ("TS10_N3_B12_sz08_P15",  "TS10",       "P15",            3, 5, 12, (0.00, 0.08), None,  None, 18, 3e6),
        ("TS10_N3_B10_sz10_P15",  "TS10",       "P15",            3, 5, 10, (0.00, 0.10), None,  None, 18, 3e6),
        ("TS10_N3_B10_sz08_L1520","TS10",       "LAD1520_N3",     3, 5, 10, (0.00, 0.08), None,  None, 18, 3e6),
        ("TS10_N3_B10_sz08_L_BR", "TS10",       "LAD1520_N3_BR22",3, 5, 10, (0.00, 0.08), None,  None, 18, 3e6),
        ("TS15_N3_B10_sz08_L1520","TS15",       "LAD1520_N3",     3, 5, 10, (0.00, 0.08), None,  None, 18, 3e6),
        ("TS08_LT05_N3_B10_sz08", "TS08_LT05",  "P15",            3, 5, 10, (0.00, 0.08), None,  None, 18, 3e6),
        # N=4 + chk=3 / trad20=20 对照
        ("TS10_N4_B12_T20",       "TS10",       "P15",            4, 5, 12, (0.00, 0.10), None,  None, 20, 3e6),
        ("TS10_N4_B15_chk3",      "TS10",       "P15",            4, 3, 15, (0.00, 0.10), None,  None, 18, 3e6),
    ]

    print(f"\n=== Stage 3: 设计集 (<=2023-06-30) 精细筛选 ({len(tests)}组, 5相位中位数) ===", flush=True)
    for name, fn, tn, ns, chk, buf, sz, sl, tp, mt20, ma20 in tests:
        ac, mc, cc, ao, mo, tr = eval_5p(
            ctx, factors[fn], timings[tn], micro_px,
            n_slots=ns, check_every=chk, hold_buffer=buf, size=sz,
            stop_loss=sl, take_profit=tp, min_trad20=mt20, min_adv20=ma20,
        )
        print(
            f"  {name:24s} ({tr:4.0f}笔) | clean: {ac*100:5.1f}% / {mc*100:5.1f}% / C{cc:.2f} | "
            f"orig: {ao*100:5.1f}% / {mo*100:5.1f}%",
            flush=True,
        )
    print(f"耗时: {time.time()-t0:.1f}s", flush=True)


if __name__ == "__main__":
    main()
