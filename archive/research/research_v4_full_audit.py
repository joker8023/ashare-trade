#!/usr/bin/env python3
"""
V4 全周期 & 样本外完整审计
==========================
对 Stage 3/3b 设计集 (<=2023-06-30) 胜出的候选策略，与三套原策略 (S1/S2/S3) 在同一脚本下做严格对比审计：
  - full (2011-09-27 ~ 2026-12-09)
  - design (2011-09-27 ~ 2023-06-30)
  - oos_2307 (2023-07-01 ~ 2026-12-09)
  - p22_26 (2022-01-01 ~ 2026-12-09)
  - 1m / 3m / 6m / 1y / 2y / 3y
  - 2022 ~ 2026 分年
  - 5 相位中位数 + 相位范围 + 0.4% 严苛滑点压测
同时报告「修正停牌估值 (clean_val=True)」与「原引擎口径 (clean_val=False)」。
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
from research.ashare_5w_n4_v2 import build_microcap_index
from research.ashare_5w_n4_v3 import build_v3_factors
from research.ashare_5w_n4_opt import build_ladder_signals
from research.ashare_5w_n4_turbo import build_asymmetric_timing
from research.research_v4_stage2_design import build_stage2_timings, prepare_ctx
from research.research_v4_stage3_design import build_stage3_factors


def simulate_full(
    ctx: dict,
    score_mat: np.ndarray,
    slot_target_arr: np.ndarray,
    n_slots: int = 4,
    check_every: int = 5,
    check_offset: int = 0,
    hold_buffer: int = 12,
    size: tuple[float, float] = (0.00, 0.10),
    min_price: float = 2.5,
    max_price: float = 60.0,
    min_trad20: int = 0,
    min_adv20: float = 0.0,
    stop_loss: float | None = None,
    take_profit: float | None = None,
    nav_dd_ladder: bool = False,
    clean_val: bool = True,
    slip: float = 0.002,
) -> tuple[pd.Series, dict]:
    dates = ctx["dates"]
    T = len(dates)
    univ_mask = ctx["univ_mask"]
    adj_c, raw_c, raw_c_ff = ctx["adj_c"], ctx["raw_c"], ctx["raw_c_ff"]
    mcap, ret, trad, st_mask, seas = ctx["mcap"], ctx["ret"], ctx["trad"], ctx["st_mask"], ctx["seas"]
    trad20_cnt, adv20 = ctx["trad20_cnt"], ctx["adv20"]

    start_i = int(np.searchsorted(dates, pd.Timestamp(COMMON_START)))
    slots: list[list | None] = [None] * n_slots
    cash = 50000.0
    nav_hist = np.full(T, 50000.0, dtype=float)
    mmf_daily = 0.02 / 252.0
    trade_count = 0

    def buy_cost(v: float) -> float: return max(5.0, v * 0.00025) + v * slip
    def sell_cost(v: float) -> float: return max(5.0, v * 0.00025) + v * (0.0005 + slip)
    def can_sell(ti: int, j: int) -> bool:
        r = ret[ti, j]
        if np.isnan(raw_c[ti, j]) or raw_c[ti, j] <= 0: return False
        if not np.isnan(r) and r <= -0.095: return False
        return bool(trad[ti, j])

    for i in range(start_i, T):
        if i > start_i:
            cash *= (1.0 + mmf_daily)
            for pos in slots:
                if pos is not None:
                    j, sh, ep, pk = pos
                    pp, pn, ra = raw_c[i - 1, j], raw_c[i, j], ret[i, j]
                    if np.isfinite(pp) and pp > 0 and np.isfinite(pn) and pn > 0 and np.isfinite(ra):
                        ratio = (pp * (1.0 + ra)) / pn
                        if abs(ratio - 1.0) > 0.03:
                            pos[1] = max(100, int(round(sh * ratio / 100.0)) * 100)

        def cur_eq(ti: int) -> float:
            eq = cash
            for pos in slots:
                if pos is not None:
                    j, sh = pos[0], pos[1]
                    if clean_val:
                        px = raw_c_ff[ti, j]
                    else:
                        px = raw_c[ti, j]
                        if not np.isfinite(px) or px <= 0:
                            px = raw_c[ti - 1, j] if ti > 0 else 0.0
                    eq += sh * (px if np.isfinite(px) and px > 0 else 0.0)
            return eq

        active_slots = min(n_slots, int(slot_target_arr[i]))
        if nav_dd_ladder and i > start_i + 10:
            win_hi = nav_hist[max(start_i, i - 60):i].max()
            dd_prev = nav_hist[i - 1] / win_hi - 1.0 if win_hi > 0 else 0.0
            if dd_prev <= -0.14:
                active_slots = 0
            elif dd_prev <= -0.08:
                active_slots = min(active_slots, max(1, n_slots // 2))

        si = max(0, i - 1)
        is_chk = ((i - start_i) % check_every == check_offset % check_every)
        sold: set[int] = set()

        if i > start_i and (stop_loss is not None or take_profit is not None):
            for s in range(n_slots):
                pos = slots[s]
                if pos is None: continue
                j, sh, ep, pk = pos
                ap = adj_c[si, j]
                if np.isfinite(ap) and ap > 0:
                    pnl = ap / ep - 1.0
                    if ((stop_loss is not None and pnl <= stop_loss) or (take_profit is not None and pnl >= take_profit)) and can_sell(i, j):
                        v = sh * raw_c[i, j]; cash += v - sell_cost(v); trade_count += 1; sold.add(j); slots[s] = None

        for s in range(active_slots, n_slots):
            pos = slots[s]
            if pos is not None and can_sell(i, pos[0]):
                v = pos[1] * raw_c[i, pos[0]]; cash += v - sell_cost(v); trade_count += 1; sold.add(pos[0]); slots[s] = None

        has_empty = any(slots[s] is None for s in range(active_slots))
        if active_slots > 0 and (is_chk or has_empty):
            mc, sc, rc = mcap[si], score_mat[si], raw_c[si]
            val = (
                univ_mask & (~st_mask[si]) & seas[si]
                & np.isfinite(mc) & (mc > 0) & np.isfinite(sc)
                & np.isfinite(rc) & (rc >= min_price) & (rc <= max_price)
            )
            if min_trad20 > 0:
                val = val & (trad20_cnt[si] >= min_trad20)
            if min_adv20 > 0:
                val = val & np.isfinite(adv20[si]) & (adv20[si] >= min_adv20)
            if val.sum() >= 50:
                lo, hi = np.quantile(mc[val], [size[0], size[1]])
                idxs = np.where(val & (mc >= lo) & (mc <= hi))[0]
                if len(idxs):
                    ranked = idxs[np.argsort(-sc[idxs])]
                    keep = set(int(x) for x in ranked[:hold_buffer])
                    if is_chk:
                        for s in range(active_slots):
                            pos = slots[s]
                            if pos is not None and pos[0] not in keep and can_sell(i, pos[0]):
                                v = pos[1] * raw_c[i, pos[0]]; cash += v - sell_cost(v); trade_count += 1; sold.add(pos[0]); slots[s] = None
                    need = [s for s in range(active_slots) if slots[s] is None]
                    if need and cash > 1500.0:
                        en = cur_eq(i)
                        held = {p[0] for p in slots if p is not None} | sold
                        cands = [
                            int(j) for j in ranked[:40]
                            if int(j) not in held and trad[i, j]
                            and np.isfinite(raw_c[i, j]) and (min_price <= raw_c[i, j] <= max_price)
                            and (np.isnan(ret[i, j]) or ret[i, j] < 0.095)
                        ]
                        it = iter(cands)
                        for k, s in enumerate(need):
                            bud = min(en / n_slots, cash / max(1, len(need) - k))
                            for j in it:
                                px = raw_c[i, j]
                                msh = int((bud * 0.992) // (px * 100.0)) * 100
                                if msh >= 100:
                                    v = msh * px; fee = buy_cost(v)
                                    if v + fee <= cash:
                                        cash -= (v + fee); trade_count += 1
                                        ap = adj_c[i, j]; ap = px if not np.isfinite(ap) or ap <= 0 else ap
                                        slots[s] = [j, msh, float(ap), float(ap)]; held.add(j); break
        nav_hist[i] = cur_eq(i)

    ns = pd.Series(nav_hist[start_i:], index=dates[start_i:])
    return ns.pct_change().fillna(0.0), {"trades_yr": round(trade_count / (len(ns) / 252.0), 1)}


def audit_one(ctx, asof: str, name: str, clean_val: bool, **sim_kw) -> dict:
    reps = []
    metas = []
    tot22_list = []
    for off in range(5):
        rs, meta = simulate_full(ctx, check_offset=off, clean_val=clean_val, slip=0.002, **sim_kw)
        reps.append(pack_report(rs, asof))
        metas.append(meta)
        p22 = rs[rs.index >= pd.Timestamp("2022-01-01")]
        tot22_list.append(float((1.0 + p22).cumprod().iloc[-1] - 1.0))

    rs4, _ = simulate_full(ctx, check_offset=0, clean_val=clean_val, slip=0.004, **sim_kw)
    r4 = pack_report(rs4, asof)

    def med(arr): return float(np.median(arr))

    out = {
        "name": name,
        "clean_val": clean_val,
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
    t3_ex15_en5 = build_asymmetric_timing(micro_px, exit_ma=15, enter_ma=5, exit_hyst=0.012, enter_hyst=0.005, panic_5d=-0.06, n_slots=3)

    configs = [
        # 原三套参照
        ("REF_S1_LV_TP30SL12_DD", dict(score_mat=v3_fac["SL_AMI_LV"], slot_target_arr=timings["P15"], n_slots=4, hold_buffer=20, size=(0.0, 0.10), stop_loss=-0.12, take_profit=0.30, nav_dd_ladder=True)),
        ("REF_S2_AMI60_B12_P15",  dict(score_mat=v3_fac["SL_AMI60"],  slot_target_arr=timings["P15"], n_slots=4, hold_buffer=12, size=(0.0, 0.10))),
        ("REF_S3_N3_AMI60_EN5",   dict(score_mat=v3_fac["SL_AMI60"],  slot_target_arr=t3_ex15_en5,    n_slots=3, hold_buffer=10, size=(0.0, 0.08))),
        # 设计集优胜候选 (V4)
        ("V4_TS10_N3_B12_L1520",  dict(score_mat=s3_fac["TS10"],      slot_target_arr=timings["LAD1520_N3"], n_slots=3, hold_buffer=12, size=(0.0, 0.08), min_trad20=18, min_adv20=3e6)),
        ("V4_TS10_N3_sz10_L1520", dict(score_mat=s3_fac["TS10"],      slot_target_arr=timings["LAD1520_N3"], n_slots=3, hold_buffer=10, size=(0.0, 0.10), min_trad20=18, min_adv20=3e6)),
        ("V4_TS10_N4_B12_P15",    dict(score_mat=s3_fac["TS10"],      slot_target_arr=timings["P15"],        n_slots=4, hold_buffer=12, size=(0.0, 0.10), min_trad20=18, min_adv20=3e6)),
        ("V4_TS10_N4_B15_P15",    dict(score_mat=s3_fac["TS10"],      slot_target_arr=timings["P15"],        n_slots=4, hold_buffer=15, size=(0.0, 0.10), min_trad20=18, min_adv20=3e6)),
        ("V4_TS08LT05_N4_B15_P15",dict(score_mat=s3_fac["TS08_LT05"], slot_target_arr=timings["P15"],        n_slots=4, hold_buffer=15, size=(0.0, 0.10), min_trad20=18, min_adv20=3e6)),
    ]

    all_res = []
    for clean_val in (True, False):
        tag = "CLEAN_VAL" if clean_val else "ORIG_SIM"
        print(f"\n================ {tag} (5相位中位数) ================", flush=True)
        for name, kw in configs:
            r = audit_one(ctx, asof, name, clean_val=clean_val, **kw)
            all_res.append(r)
            f, d, o, p = r["full"], r["design"], r["oos_2307"], r["p22_26"]
            tr_s = " ".join(f"{w}:{r['trailing_med'][w]['ret']*100:+.0f}%/{r['trailing_med'][w]['mdd']*100:.0f}%" for w in ("1m", "3m", "6m", "1y", "2y", "3y"))
            print(
                f"  {name:23s} ({r['trades_yr']:4.0f}笔) | "
                f"全 {f['ann']*100:4.1f}%/{f['mdd']*100:5.1f}%/C{f['calmar']:.2f} | "
                f"设 {d['ann']*100:4.1f}%/{d['mdd']*100:5.1f}% | "
                f"OOS {o['ann']*100:4.1f}%/{o['mdd']*100:5.1f}% | "
                f"22-26 {p['ann']*100:4.1f}%/{p['mdd']*100:5.1f}% | "
                f"0.4%全 {r['slip04_off0']['full_ann']*100:4.1f}% | {tr_s}",
                flush=True,
            )

    out_path = ROOT / "results" / f"v4_full_audit_{asof.replace('-', '')}.json"
    out_path.write_text(json.dumps({"asof": asof, "results": all_res}, ensure_ascii=False, indent=2))
    print(f"\n已保存: {out_path} ({time.time()-t0:.1f}s)", flush=True)


if __name__ == "__main__":
    main()
