#!/usr/bin/env python3
"""
TS10 嫁接 NAV_DD_LAD / TP30_SL12 严格全周期 + 5 相位审计
=========================================================
在完全相同的 V4 引擎（clean_val=True, 5万本金, 100股整手, 实盘佣金+印花税+0.2%滑点, 0.4%严苛压测）下，
对三套 TS10 策略分别测试：
  - BASE
  - +NAV_DD         (距60日高点回撤 -8% 降半仓, -14% 空仓)
  - +TP30_SL12      (个股硬止盈 +30% / 硬止损 -12%)
  - +TP30_SL12+DD   (联合)
并附带 REF_S1_LV_TP30SL12_DD 对照，以及 1m/2m/3m/6m/1y/2y/3y 与 2022~2026 分年指标。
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
from research.f1_v3_hedge_guard import WINDOWS, pack_report
from research.ashare_5w_n4_v2 import build_microcap_index
from research.ashare_5w_n4_v3 import build_v3_factors
from research.research_v4_stage2_design import build_stage2_timings, prepare_ctx
from research.research_v4_stage3_design import build_stage3_factors
from research.research_v4_full_audit import simulate_full


def audit_with_2m(ctx, asof: str, name: str, **sim_kw) -> dict:
    reps = []
    metas = []
    tot22_list = []
    t2m_rets, t2m_mdds = [], []
    end_ts = pd.Timestamp(asof)
    start_2m = end_ts - pd.DateOffset(months=2)

    for off in range(5):
        rs, meta = simulate_full(ctx, check_offset=off, clean_val=True, slip=0.002, **sim_kw)
        reps.append(pack_report(rs, asof))
        metas.append(meta)
        p22 = rs[rs.index >= pd.Timestamp("2022-01-01")]
        tot22_list.append(float((1.0 + p22).cumprod().iloc[-1] - 1.0))
        sub2m = rs[rs.index >= start_2m]
        eq2m = (1.0 + sub2m).cumprod()
        t2m_rets.append(float(eq2m.iloc[-1] - 1.0))
        t2m_mdds.append(float((eq2m / eq2m.cummax().clip(lower=1.0) - 1.0).min()))

    rs4, _ = simulate_full(ctx, check_offset=0, clean_val=True, slip=0.004, **sim_kw)
    r4 = pack_report(rs4, asof)

    def med(arr): return float(np.median(arr))

    out = {
        "name": name,
        "trades_yr": round(med([m["trades_yr"] for m in metas]), 1),
    }
    for sec in ("full", "design", "oos_2307", "p22_26"):
        out[sec] = {
            "ann": med([r[sec]["ann"] for r in reps]),
            "ann_range": [float(min(r[sec]["ann"] for r in reps)), float(max(r[sec]["ann"] for r in reps))],
            "mdd": med([r[sec]["mdd"] for r in reps]),
            "mdd_range": [float(min(r[sec]["mdd"] for r in reps)), float(max(r[sec]["mdd"] for r in reps))],
            "calmar": med([r[sec]["calmar"] for r in reps]),
            "sharpe": med([r[sec]["sharpe"] for r in reps]),
        }
    out["p22_26"]["tot"] = med(tot22_list)
    out["p22_26"]["eq5w"] = round(50000.0 * (1.0 + med(tot22_list)), 0)
    out["slip04_off0"] = {
        "full_ann": r4["full"]["ann"], "full_mdd": r4["full"]["mdd"],
        "p22_26_ann": r4["p22_26"]["ann"], "p22_26_mdd": r4["p22_26"]["mdd"],
    }
    out["trailing_med"] = {
        w: {
            "ret": med([next(t["ret"] for t in r["trailing"] if t["window"] == w) for r in reps]),
            "mdd": med([next(t["mdd"] for t in r["trailing"] if t["window"] == w) for r in reps]),
        }
        for w, _ in WINDOWS
    }
    out["trailing_med"]["2m"] = {"ret": med(t2m_rets), "mdd": med(t2m_mdds)}
    out["yearly_med"] = {
        str(y): {
            "ret": med([next(yr["ret"] for yr in r["yearly"] if yr["year"] == y) for r in reps]),
            "mdd": med([next(yr["mdd"] for yr in r["yearly"] if yr["year"] == y) for r in reps]),
        }
        for y in range(2022, 2027)
    }
    return out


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
    timings["LAD1520_N3"] = np.where(timings["LAD_15_20"] == 4, 3, timings["LAD_15_20"])

    bases = [
        ("TS10_N4_B15_P15", dict(score_mat=s3_fac["TS10"], slot_target_arr=timings["P15"], n_slots=4, hold_buffer=15, size=(0.0, 0.10), min_trad20=18, min_adv20=3e6)),
        ("TS10_N4_B12_P15", dict(score_mat=s3_fac["TS10"], slot_target_arr=timings["P15"], n_slots=4, hold_buffer=12, size=(0.0, 0.10), min_trad20=18, min_adv20=3e6)),
        ("TS10_N3_B12_L1520", dict(score_mat=s3_fac["TS10"], slot_target_arr=timings["LAD1520_N3"], n_slots=3, hold_buffer=12, size=(0.0, 0.08), min_trad20=18, min_adv20=3e6)),
    ]

    mods = [
        ("BASE", {}),
        ("NAV_DD", dict(nav_dd_ladder=True)),
        ("TP30_SL12", dict(take_profit=0.30, stop_loss=-0.12)),
        ("TP30_SL12_DD", dict(take_profit=0.30, stop_loss=-0.12, nav_dd_ladder=True)),
    ]

    results = []
    # Reference S1
    ref_r = audit_with_2m(
        ctx, asof, "REF_S1_LV_TP30SL12_DD",
        score_mat=v3_fac["SL_AMI_LV"], slot_target_arr=timings["P15"],
        n_slots=4, hold_buffer=20, size=(0.0, 0.10),
        stop_loss=-0.12, take_profit=0.30, nav_dd_ladder=True,
    )
    results.append(ref_r)

    for bname, bkw in bases:
        print(f"\n================ {bname} ================", flush=True)
        for mname, mkw in mods:
            name = f"{bname}__{mname}"
            kw = {**bkw, **mkw}
            r = audit_with_2m(ctx, asof, name, **kw)
            results.append(r)
            f, d, o, p = r["full"], r["design"], r["oos_2307"], r["p22_26"]
            y26 = r["yearly_med"]["2026"]
            y25 = r["yearly_med"]["2025"]
            y24 = r["yearly_med"]["2024"]
            print(
                f"  {mname:13s} ({r['trades_yr']:4.0f}笔) | "
                f"全 {f['ann']*100:4.1f}%/{f['mdd']*100:5.1f}%/C{f['calmar']:.2f} | "
                f"设 {d['ann']*100:4.1f}%/{d['mdd']*100:5.1f}% | "
                f"OOS {o['ann']*100:4.1f}%/{o['mdd']*100:5.1f}% | "
                f"22-26 {p['ann']*100:4.1f}%/{p['mdd']*100:5.1f}% (0.4%:{r['slip04_off0']['p22_26_ann']*100:4.1f}%) | "
                f"24:{y24['ret']*100:+.0f}% 25:{y25['ret']*100:+.0f}% 26:{y26['ret']*100:+.1f}%/{y26['mdd']*100:.1f}%",
                flush=True,
            )

    f, d, o, p = ref_r["full"], ref_r["design"], ref_r["oos_2307"], ref_r["p22_26"]
    y26 = ref_r["yearly_med"]["2026"]
    print(
        f"\n  REF_S1_LV_DD  ({ref_r['trades_yr']:4.0f}笔) | "
        f"全 {f['ann']*100:4.1f}%/{f['mdd']*100:5.1f}%/C{f['calmar']:.2f} | "
        f"设 {d['ann']*100:4.1f}%/{d['mdd']*100:5.1f}% | "
        f"OOS {o['ann']*100:4.1f}%/{o['mdd']*100:5.1f}% | "
        f"22-26 {p['ann']*100:4.1f}%/{p['mdd']*100:5.1f}% (0.4%:{ref_r['slip04_off0']['p22_26_ann']*100:4.1f}%) | "
        f"26:{y26['ret']*100:+.1f}%/{y26['mdd']*100:.1f}%",
        flush=True,
    )

    out_path = ROOT / "results" / f"v4_graft_audit_{asof.replace('-', '')}.json"
    out_path.write_text(json.dumps({"asof": asof, "results": results}, ensure_ascii=False, indent=2))
    print(f"\n已保存: {out_path} ({time.time()-t0:.1f}s)", flush=True)


if __name__ == "__main__":
    main()
