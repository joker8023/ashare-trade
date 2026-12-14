#!/usr/bin/env python3
"""
统一对比回测三套策略：
  1. SL_AMI_LV_BUF20_P15 + TP30_SL12 + NAV_DD
  2. SL_AMI60_BUF12_P15
  3. N3_AMI60_BUF10_EX15_EN5
统计 1m / 3m / 6m / 1y / 2y / 3y 以及 2022~2026 分年与全区间收益率和最大回撤（5相位中位数 + 相位范围 + 0.4%滑点压测）。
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

from research.f1_lab import Data, slice_stats
from research.f1_v3_hedge_guard import COMMON_START, DESIGN_END, WINDOWS, pack_report
from research.ashare_5w_n4 import filter_universe_codes
from research.ashare_5w_n4_v2 import build_microcap_index
from research.ashare_5w_n4_v3 import build_v3_factors
from research.ashare_5w_n4_opt import build_ladder_signals, simulate_5w_opt
from research.ashare_5w_n4_turbo import build_asymmetric_timing


def extra_period_metrics(ret_s: pd.Series, asof: str) -> dict:
    p22 = ret_s[ret_s.index >= pd.Timestamp("2022-01-01")]
    eq22 = (1.0 + p22).cumprod()
    tot_22_26 = float(eq22.iloc[-1] - 1.0)
    mdd_22_26 = float((eq22 / eq22.cummax() - 1.0).min())
    st_22_26 = slice_stats(ret_s, "2022-01-01", asof)

    tr = {}
    for lab, nd in WINDOWS:
        x = ret_s.iloc[-nd:] if len(ret_s) >= nd else ret_s
        eq = (1.0 + x).cumprod()
        tot = float(eq.iloc[-1] - 1.0)
        mdd = float((eq / eq.cummax() - 1.0).min())
        ann = float(eq.iloc[-1] ** (252.0 / len(x)) - 1.0) if eq.iloc[-1] > 0 else float("nan")
        tr[lab] = {
            "ret": tot,
            "ann": ann,
            "mdd": mdd,
            "start": str(x.index[0].date()),
            "end": str(x.index[-1].date()),
            "n_days": int(len(x)),
        }

    yr = {}
    for y in range(2022, 2027):
        x = ret_s[ret_s.index.year == y]
        eq = (1.0 + x).cumprod()
        yr[str(y)] = {
            "ret": float(eq.iloc[-1] - 1.0),
            "mdd": float((eq / eq.cummax() - 1.0).min()),
            "start": str(x.index[0].date()),
            "end": str(x.index[-1].date()),
            "n_days": int(len(x)),
        }

    return {
        "p22_26_tot": tot_22_26,
        "p22_26_ann": st_22_26["ann"],
        "p22_26_mdd": mdd_22_26,
        "p22_26_sharpe": st_22_26["sharpe"],
        "p22_26_calmar": st_22_26["calmar"],
        "eq5w_22_26": 50000.0 * (1.0 + tot_22_26),
        "trailing": tr,
        "yearly": yr,
    }


def eval_strategy(D: Data, asof: str, name: str, score_mat: np.ndarray, tarr: np.ndarray,
                  n_slots: int, hold_buffer: int, size: tuple[float, float],
                  sl: float | None, tp: float | None, nav_dd: bool) -> dict:
    phase_reports = []
    phase_extra = []
    metas = []
    for off in range(5):
        rs, meta = simulate_5w_opt(
            D, score_mat, tarr,
            n_slots=n_slots, check_every=5, check_offset=off,
            hold_buffer=hold_buffer, size=size,
            min_price=2.5, max_price=60.0,
            stop_loss=sl, take_profit=tp, nav_dd_ladder=nav_dd,
            slip=0.002,
        )
        phase_reports.append(pack_report(rs, asof))
        phase_extra.append(extra_period_metrics(rs, asof))
        metas.append(meta)

    rs4, meta4 = simulate_5w_opt(
        D, score_mat, tarr,
        n_slots=n_slots, check_every=5, check_offset=0,
        hold_buffer=hold_buffer, size=size,
        min_price=2.5, max_price=60.0,
        stop_loss=sl, take_profit=tp, nav_dd_ladder=nav_dd,
        slip=0.004,
    )
    rep4 = pack_report(rs4, asof)
    ext4 = extra_period_metrics(rs4, asof)

    def med(vals):
        return float(np.median(vals))

    trailing_med = {}
    for lab, _ in WINDOWS:
        trailing_med[lab] = {
            "ret": med([pe["trailing"][lab]["ret"] for pe in phase_extra]),
            "ret_range": [float(min(pe["trailing"][lab]["ret"] for pe in phase_extra)),
                          float(max(pe["trailing"][lab]["ret"] for pe in phase_extra))],
            "ann": med([pe["trailing"][lab]["ann"] for pe in phase_extra]),
            "mdd": med([pe["trailing"][lab]["mdd"] for pe in phase_extra]),
            "mdd_range": [float(min(pe["trailing"][lab]["mdd"] for pe in phase_extra)),
                          float(max(pe["trailing"][lab]["mdd"] for pe in phase_extra))],
            "start": phase_extra[0]["trailing"][lab]["start"],
            "end": phase_extra[0]["trailing"][lab]["end"],
            "n_days": phase_extra[0]["trailing"][lab]["n_days"],
        }

    yearly_med = {}
    for y in range(2022, 2027):
        ys = str(y)
        yearly_med[ys] = {
            "ret": med([pe["yearly"][ys]["ret"] for pe in phase_extra]),
            "ret_range": [float(min(pe["yearly"][ys]["ret"] for pe in phase_extra)),
                          float(max(pe["yearly"][ys]["ret"] for pe in phase_extra))],
            "mdd": med([pe["yearly"][ys]["mdd"] for pe in phase_extra]),
            "mdd_range": [float(min(pe["yearly"][ys]["mdd"] for pe in phase_extra)),
                          float(max(pe["yearly"][ys]["mdd"] for pe in phase_extra))],
        }

    return {
        "name": name,
        "params": {
            "n_slots": n_slots,
            "hold_buffer": hold_buffer,
            "size": list(size),
            "stop_loss": sl,
            "take_profit": tp,
            "nav_dd_ladder": nav_dd,
        },
        "trades_yr": round(med([m["trades_per_year"] for m in metas]), 1),
        "tp_hits_med": round(med([m["tp_hits"] for m in metas]), 1),
        "sl_hits_med": round(med([m["sl_hits"] for m in metas]), 1),
        "design": {
            "ann": med([pr["design"]["ann"] for pr in phase_reports]),
            "mdd": med([pr["design"]["mdd"] for pr in phase_reports]),
            "calmar": med([pr["design"]["calmar"] for pr in phase_reports]),
        },
        "oos_2307": {
            "ann": med([pr["oos_2307"]["ann"] for pr in phase_reports]),
            "mdd": med([pr["oos_2307"]["mdd"] for pr in phase_reports]),
            "calmar": med([pr["oos_2307"]["calmar"] for pr in phase_reports]),
        },
        "p22_26": {
            "tot": med([pe["p22_26_tot"] for pe in phase_extra]),
            "tot_range": [float(min(pe["p22_26_tot"] for pe in phase_extra)),
                          float(max(pe["p22_26_tot"] for pe in phase_extra))],
            "ann": med([pe["p22_26_ann"] for pe in phase_extra]),
            "ann_range": [float(min(pe["p22_26_ann"] for pe in phase_extra)),
                          float(max(pe["p22_26_ann"] for pe in phase_extra))],
            "mdd": med([pe["p22_26_mdd"] for pe in phase_extra]),
            "mdd_range": [float(min(pe["p22_26_mdd"] for pe in phase_extra)),
                          float(max(pe["p22_26_mdd"] for pe in phase_extra))],
            "sharpe": med([pe["p22_26_sharpe"] for pe in phase_extra]),
            "calmar": med([pe["p22_26_calmar"] for pe in phase_extra]),
            "eq5w": round(med([pe["eq5w_22_26"] for pe in phase_extra]), 0),
        },
        "slip04_off0": {
            "p22_26_tot": ext4["p22_26_tot"],
            "p22_26_ann": rep4["p22_26"]["ann"],
            "p22_26_mdd": rep4["p22_26"]["mdd"],
        },
        "trailing_med": trailing_med,
        "yearly_med": yearly_med,
    }


def main():
    t0 = time.time()
    D = Data()
    asof = str(D.dates.max().date())
    main_mask = filter_universe_codes(D.c.columns, allow_cyb=False)
    micro_px = build_microcap_index(D, main_mask)
    factors = build_v3_factors(D)
    ladders = build_ladder_signals(micro_px, panic_5d=-0.06)
    t3_ex15_en5 = build_asymmetric_timing(
        micro_px, exit_ma=15, enter_ma=5, exit_hyst=0.012, enter_hyst=0.005, panic_5d=-0.06, n_slots=3
    )

    configs = [
        (
            "SL_AMI_LV_BUF20_P15 + TP30_SL12 + NAV_DD",
            factors["SL_AMI_LV"],
            ladders["ORIG_P15"],
            4, 20, (0.00, 0.10), -0.12, 0.30, True,
        ),
        (
            "SL_AMI60_BUF12_P15",
            factors["SL_AMI60"],
            ladders["ORIG_P15"],
            4, 12, (0.00, 0.10), None, None, False,
        ),
        (
            "N3_AMI60_BUF10_EX15_EN5",
            factors["SL_AMI60"],
            t3_ex15_en5,
            3, 10, (0.00, 0.08), None, None, False,
        ),
    ]

    out = []
    for name, fmat, tarr, ns, buf, sz, sl, tp, ndd in configs:
        res = eval_strategy(D, asof, name, fmat, tarr, ns, buf, sz, sl, tp, ndd)
        out.append(res)
        print(f"\n=== {name} ===", flush=True)
        print(
            f"  22-26: 累计 {res['p22_26']['tot']*100:.1f}% | 年化 {res['p22_26']['ann']*100:.1f}% "
            f"| MDD {res['p22_26']['mdd']*100:.1f}% | 5万->{res['p22_26']['eq5w']/10000:.2f}万 "
            f"| Sharpe {res['p22_26']['sharpe']:.2f} | Calmar {res['p22_26']['calmar']:.2f} "
            f"| 年交易 {res['trades_yr']:.1f}笔",
            flush=True,
        )
        print(
            f"  Design(<=2306): {res['design']['ann']*100:.1f}%/{res['design']['mdd']*100:.1f}% | "
            f"OOS(2307~): {res['oos_2307']['ann']*100:.1f}%/{res['oos_2307']['mdd']*100:.1f}% | "
            f"0.4%滑点(22-26): {res['slip04_off0']['p22_26_ann']*100:.1f}%/{res['slip04_off0']['p22_26_mdd']*100:.1f}%",
            flush=True,
        )
        tr_str = " | ".join(
            f"{w}: {res['trailing_med'][w]['ret']*100:+.1f}%/{res['trailing_med'][w]['mdd']*100:.1f}%"
            for w in ("1m", "3m", "6m", "1y", "2y", "3y")
        )
        print(f"  Trailing: {tr_str}", flush=True)
        yr_str = " | ".join(
            f"{y}: {res['yearly_med'][str(y)]['ret']*100:+.1f}%/{res['yearly_med'][str(y)]['mdd']*100:.1f}%"
            for y in range(2022, 2027)
        )
        print(f"  Yearly  : {yr_str}", flush=True)

    out_path = ROOT / "results" / f"backtest_3strats_{asof.replace('-', '')}.json"
    out_path.write_text(json.dumps({"asof": asof, "results": out}, ensure_ascii=False, indent=2))
    print(f"\nSaved: {out_path} ({time.time()-t0:.1f}s)", flush=True)


if __name__ == "__main__":
    main()
