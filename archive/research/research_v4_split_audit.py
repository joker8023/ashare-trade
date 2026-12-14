#!/usr/bin/env python3
"""
TS10 + SL_AMI_LV 拆槽混搭（2+2 / 3+1 / 独立子账户 / 因子融合）严格全周期 + 5 相位审计
===================================================================================
硬约束保持不变：总本金 5 万元、纯主板、最多 4 只股、100 股整手、实盘佣金+印花税+0.2%滑点（含0.4%压测）、clean_val=True。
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
from research.f1_v3_hedge_guard import COMMON_START, WINDOWS, pack_report
from research.ashare_5w_n4_v2 import build_microcap_index
from research.ashare_5w_n4_v3 import build_v3_factors
from research.research_v4_stage2_design import build_stage2_timings, prepare_ctx
from research.research_v4_stage3_design import build_stage3_factors
from research.research_v4_full_audit import simulate_full


def cs_pct_rank(mat: np.ndarray) -> np.ndarray:
    df = pd.DataFrame(mat)
    return df.rank(axis=1, pct=True).values


def simulate_split_shared(
    ctx: dict,
    leg_a: dict,
    leg_b: dict,
    check_every: int = 5,
    check_offset: int = 0,
    min_price: float = 2.5,
    max_price: float = 60.0,
    slip: float = 0.002,
    init_cash: float = 50000.0,
) -> tuple[pd.Series, dict]:
    """共享 5 万元资金池的 4 槽位双腿拆分引擎（自动跨腿去重，不重复买同一只票）。"""
    dates = ctx["dates"]
    T = len(dates)
    univ_mask = ctx["univ_mask"]
    adj_c, raw_c, raw_c_ff = ctx["adj_c"], ctx["raw_c"], ctx["raw_c_ff"]
    mcap, ret, trad, st_mask, seas = ctx["mcap"], ctx["ret"], ctx["trad"], ctx["st_mask"], ctx["seas"]
    trad20_cnt, adv20 = ctx["trad20_cnt"], ctx["adv20"]

    n_a = leg_a["n_slots"]
    n_b = leg_b["n_slots"]
    n_total = n_a + n_b
    legs = [
        (range(0, n_a), leg_a),
        (range(n_a, n_total), leg_b),
    ]

    start_i = int(np.searchsorted(dates, pd.Timestamp(COMMON_START)))
    slots: list[list | None] = [None] * n_total
    cash = init_cash
    nav_hist = np.full(T, init_cash, dtype=float)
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
                    px = raw_c_ff[ti, j]
                    eq += sh * (px if np.isfinite(px) and px > 0 else 0.0)
            return eq

        si = max(0, i - 1)
        is_chk = ((i - start_i) % check_every == check_offset % check_every)
        sold: set[int] = set()

        # 1) 各腿止盈止损 + 仓位降仓
        leg_active = []
        for s_rng, cfg in legs:
            s_list = list(s_rng)
            act = min(cfg["n_slots"], int(cfg["slot_target_arr"][i]))
            leg_active.append((s_list, cfg, act))

            sl, tp = cfg.get("stop_loss"), cfg.get("take_profit")
            if i > start_i and (sl is not None or tp is not None):
                for s in s_list:
                    pos = slots[s]
                    if pos is None: continue
                    j, sh, ep, pk = pos
                    ap = adj_c[si, j]
                    if np.isfinite(ap) and ap > 0:
                        pnl = ap / ep - 1.0
                        if ((sl is not None and pnl <= sl) or (tp is not None and pnl >= tp)) and can_sell(i, j):
                            v = sh * raw_c[i, j]; cash += v - sell_cost(v); trade_count += 1; sold.add(j); slots[s] = None

            for s in s_list[act:]:
                pos = slots[s]
                if pos is not None and can_sell(i, pos[0]):
                    v = pos[1] * raw_c[i, pos[0]]; cash += v - sell_cost(v); trade_count += 1; sold.add(pos[0]); slots[s] = None

        # 2) 各腿检查日淘汰 + 收集空位与候选
        leg_ranked = []
        for s_list, cfg, act in leg_active:
            active_s = s_list[:act]
            has_empty = any(slots[s] is None for s in active_s)
            ranked = np.array([], dtype=int)
            if act > 0 and (is_chk or has_empty):
                mc, sc, rc = mcap[si], cfg["score_mat"][si], raw_c[si]
                val = (
                    univ_mask & (~st_mask[si]) & seas[si]
                    & np.isfinite(mc) & (mc > 0) & np.isfinite(sc)
                    & np.isfinite(rc) & (rc >= min_price) & (rc <= max_price)
                )
                if cfg.get("min_trad20", 0) > 0:
                    val = val & (trad20_cnt[si] >= cfg["min_trad20"])
                if cfg.get("min_adv20", 0.0) > 0:
                    val = val & np.isfinite(adv20[si]) & (adv20[si] >= cfg["min_adv20"])
                if val.sum() >= 50:
                    sz = cfg.get("size", (0.0, 0.10))
                    lo, hi = np.quantile(mc[val], [sz[0], sz[1]])
                    idxs = np.where(val & (mc >= lo) & (mc <= hi))[0]
                    if len(idxs):
                        ranked = idxs[np.argsort(-sc[idxs])]
                        keep = set(int(x) for x in ranked[:cfg["hold_buffer"]])
                        if is_chk:
                            for s in active_s:
                                pos = slots[s]
                                if pos is not None and pos[0] not in keep and can_sell(i, pos[0]):
                                    v = pos[1] * raw_c[i, pos[0]]; cash += v - sell_cost(v); trade_count += 1; sold.add(pos[0]); slots[s] = None
            leg_ranked.append((active_s, cfg, ranked))

        # 3) 统一补仓（均分总权益/4，跨腿去重）
        total_need = sum(sum(1 for s in active_s if slots[s] is None) for active_s, _, _ in leg_ranked)
        if total_need > 0 and cash > 1500.0:
            en = cur_eq(i)
            held = {p[0] for p in slots if p is not None} | sold
            rem_need = total_need
            for active_s, cfg, ranked in leg_ranked:
                need = [s for s in active_s if slots[s] is None]
                if not need or len(ranked) == 0:
                    continue
                cands = [
                    int(j) for j in ranked[:40]
                    if int(j) not in held and trad[i, j]
                    and np.isfinite(raw_c[i, j]) and (min_price <= raw_c[i, j] <= max_price)
                    and (np.isnan(ret[i, j]) or ret[i, j] < 0.095)
                ]
                it = iter(cands)
                for s in need:
                    bud = min(en / n_total, cash / max(1, rem_need))
                    for j in it:
                        px = raw_c[i, j]
                        msh = int((bud * 0.992) // (px * 100.0)) * 100
                        if msh >= 100:
                            v = msh * px; fee = buy_cost(v)
                            if v + fee <= cash:
                                cash -= (v + fee); trade_count += 1
                                ap = adj_c[i, j]; ap = px if not np.isfinite(ap) or ap <= 0 else ap
                                slots[s] = [j, msh, float(ap), float(ap)]; held.add(j); break
                    rem_need -= 1

        nav_hist[i] = cur_eq(i)

    ns = pd.Series(nav_hist[start_i:], index=dates[start_i:])
    return ns.pct_change().fillna(0.0), {"trades_yr": round(trade_count / (len(ns) / 252.0), 1)}


def simulate_indep_half(ctx: dict, kw_a: dict, kw_b: dict, check_offset: int = 0, slip: float = 0.002) -> tuple[pd.Series, dict]:
    """2.5万 + 2.5万 独立双子账户（各持最多 2 只，合起来 5 万元最多 4 只；两条腿各自独立风控互不干扰）。"""
    # 借用 simulate_full（里面 init_cash=50000，2槽位时单槽 2.5w；而 2.5w 2槽位单槽 1.25w）
    # 为严格模拟单槽 1.25w 整手限制，写轻量包装，直接调用 simulate_split_shared(n_b=0, init_cash=25000)？
    # 需支持 nav_dd_ladder，因此直接独立跑两段 25000 现金的微型模拟（与 simulate_full 100% 同逻辑）。
    def run_sub(cfg: dict) -> tuple[pd.Series, float]:
        dates = ctx["dates"]; T = len(dates); univ_mask = ctx["univ_mask"]
        adj_c, raw_c, raw_c_ff = ctx["adj_c"], ctx["raw_c"], ctx["raw_c_ff"]
        mcap, ret, trad, st_mask, seas = ctx["mcap"], ctx["ret"], ctx["trad"], ctx["st_mask"], ctx["seas"]
        trad20_cnt, adv20 = ctx["trad20_cnt"], ctx["adv20"]
        n_slots = cfg["n_slots"]
        start_i = int(np.searchsorted(dates, pd.Timestamp(COMMON_START)))
        slots: list[list | None] = [None] * n_slots
        cash = 25000.0
        nav_hist = np.full(T, 25000.0, dtype=float)
        mmf_daily = 0.02 / 252.0
        tc = 0
        def buy_cost(v): return max(5.0, v * 0.00025) + v * slip
        def sell_cost(v): return max(5.0, v * 0.00025) + v * (0.0005 + slip)
        def can_sell(ti, j):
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
            def cur_eq(ti):
                eq = cash
                for pos in slots:
                    if pos is not None:
                        px = raw_c_ff[ti, pos[0]]
                        eq += pos[1] * (px if np.isfinite(px) and px > 0 else 0.0)
                return eq
            act = min(n_slots, int(cfg["slot_target_arr"][i]))
            if cfg.get("nav_dd_ladder", False) and i > start_i + 10:
                win_hi = nav_hist[max(start_i, i - 60):i].max()
                dd_prev = nav_hist[i - 1] / win_hi - 1.0 if win_hi > 0 else 0.0
                if dd_prev <= -0.14: act = 0
                elif dd_prev <= -0.08: act = min(act, max(1, n_slots // 2))
            si = max(0, i - 1); is_chk = ((i - start_i) % 5 == check_offset % 5); sold = set()
            sl, tp = cfg.get("stop_loss"), cfg.get("take_profit")
            if i > start_i and (sl is not None or tp is not None):
                for s in range(n_slots):
                    pos = slots[s]
                    if pos is None: continue
                    j, sh, ep, pk = pos; ap = adj_c[si, j]
                    if np.isfinite(ap) and ap > 0:
                        pnl = ap / ep - 1.0
                        if ((sl is not None and pnl <= sl) or (tp is not None and pnl >= tp)) and can_sell(i, j):
                            v = sh * raw_c[i, j]; cash += v - sell_cost(v); tc += 1; sold.add(j); slots[s] = None
            for s in range(act, n_slots):
                pos = slots[s]
                if pos is not None and can_sell(i, pos[0]):
                    v = pos[1] * raw_c[i, pos[0]]; cash += v - sell_cost(v); tc += 1; sold.add(pos[0]); slots[s] = None
            has_empty = any(slots[s] is None for s in range(act))
            if act > 0 and (is_chk or has_empty):
                mc, sc, rc = mcap[si], cfg["score_mat"][si], raw_c[si]
                val = univ_mask & (~st_mask[si]) & seas[si] & np.isfinite(mc) & (mc > 0) & np.isfinite(sc) & np.isfinite(rc) & (rc >= 2.5) & (rc <= 60.0)
                if cfg.get("min_trad20", 0) > 0: val = val & (trad20_cnt[si] >= cfg["min_trad20"])
                if cfg.get("min_adv20", 0.0) > 0: val = val & np.isfinite(adv20[si]) & (adv20[si] >= cfg["min_adv20"])
                if val.sum() >= 50:
                    sz = cfg.get("size", (0.0, 0.10))
                    lo, hi = np.quantile(mc[val], [sz[0], sz[1]])
                    idxs = np.where(val & (mc >= lo) & (mc <= hi))[0]
                    if len(idxs):
                        ranked = idxs[np.argsort(-sc[idxs])]
                        keep = set(int(x) for x in ranked[:cfg["hold_buffer"]])
                        if is_chk:
                            for s in range(act):
                                pos = slots[s]
                                if pos is not None and pos[0] not in keep and can_sell(i, pos[0]):
                                    v = pos[1] * raw_c[i, pos[0]]; cash += v - sell_cost(v); tc += 1; sold.add(pos[0]); slots[s] = None
                        need = [s for s in range(act) if slots[s] is None]
                        if need and cash > 1500.0:
                            en = cur_eq(i); held = {p[0] for p in slots if p is not None} | sold
                            cands = [int(j) for j in ranked[:40] if int(j) not in held and trad[i, j] and np.isfinite(raw_c[i, j]) and (2.5 <= raw_c[i, j] <= 60.0) and (np.isnan(ret[i, j]) or ret[i, j] < 0.095)]
                            it = iter(cands)
                            for k, s in enumerate(need):
                                bud = min(en / n_slots, cash / max(1, len(need) - k))
                                for j in it:
                                    px = raw_c[i, j]; msh = int((bud * 0.992) // (px * 100.0)) * 100
                                    if msh >= 100:
                                        v = msh * px; fee = buy_cost(v)
                                        if v + fee <= cash:
                                            cash -= (v + fee); tc += 1
                                            ap = adj_c[i, j]; ap = px if not np.isfinite(ap) or ap <= 0 else ap
                                            slots[s] = [j, msh, float(ap), float(ap)]; held.add(j); break
            nav_hist[i] = cur_eq(i)
        ns = pd.Series(nav_hist[start_i:], index=dates[start_i:])
        return ns, tc / (len(ns) / 252.0)

    na, tca = run_sub(kw_a)
    nb, tcb = run_sub(kw_b)
    tot_nav = na + nb
    return tot_nav.pct_change().fillna(0.0), {"trades_yr": round(tca + tcb, 1)}


def audit_runner(asof: str, name: str, fn) -> dict:
    reps, metas, tot22_list, t2m_rets, t2m_mdds = [], [], [], [], []
    start_2m = pd.Timestamp(asof) - pd.DateOffset(months=2)
    for off in range(5):
        rs, meta = fn(off, 0.002)
        reps.append(pack_report(rs, asof)); metas.append(meta)
        p22 = rs[rs.index >= pd.Timestamp("2022-01-01")]
        tot22_list.append(float((1.0 + p22).cumprod().iloc[-1] - 1.0))
        sub2m = rs[rs.index >= start_2m]
        eq2m = (1.0 + sub2m).cumprod()
        t2m_rets.append(float(eq2m.iloc[-1] - 1.0))
        t2m_mdds.append(float((eq2m / eq2m.cummax().clip(lower=1.0) - 1.0).min()))

    rs4, _ = fn(0, 0.004)
    r4 = pack_report(rs4, asof)
    med = lambda arr: float(np.median(arr))

    out = {"name": name, "trades_yr": round(med([m["trades_yr"] for m in metas]), 1)}
    for sec in ("full", "design", "oos_2307", "p22_26"):
        out[sec] = {
            "ann": med([r[sec]["ann"] for r in reps]),
            "mdd": med([r[sec]["mdd"] for r in reps]),
            "calmar": med([r[sec]["calmar"] for r in reps]),
        }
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

    p15_2 = np.where(timings["P15"] > 0, 2, 0)
    p15_3 = np.where(timings["P15"] > 0, 3, 0)
    p15_1 = np.where(timings["P15"] > 0, 1, 0)
    l1520_2 = np.where(timings["LAD_15_20"] >= 4, 2, np.where(timings["LAD_15_20"] >= 2, 1, 0))

    r_ts10 = cs_pct_rank(s3_fac["TS10"])
    r_lv = cs_pct_rank(v3_fac["SL_AMI_LV"])
    blend_70_30 = 0.70 * r_ts10 + 0.30 * r_lv
    blend_50_50 = 0.50 * r_ts10 + 0.50 * r_lv

    tests = [
        # 1) 共享 5 万资金池拆槽（跨腿去重）
        ("SPLIT_2TS10_2LV_P15", lambda off, sl: simulate_split_shared(
            ctx,
            dict(score_mat=s3_fac["TS10"], slot_target_arr=p15_2, n_slots=2, hold_buffer=12, size=(0.0, 0.10), min_trad20=18, min_adv20=3e6),
            dict(score_mat=v3_fac["SL_AMI_LV"], slot_target_arr=p15_2, n_slots=2, hold_buffer=20, size=(0.0, 0.10)),
            check_offset=off, slip=sl,
        )),
        ("SPLIT_2TS10_2LV_TP", lambda off, sl: simulate_split_shared(
            ctx,
            dict(score_mat=s3_fac["TS10"], slot_target_arr=p15_2, n_slots=2, hold_buffer=12, size=(0.0, 0.10), min_trad20=18, min_adv20=3e6),
            dict(score_mat=v3_fac["SL_AMI_LV"], slot_target_arr=p15_2, n_slots=2, hold_buffer=20, size=(0.0, 0.10), stop_loss=-0.12, take_profit=0.30),
            check_offset=off, slip=sl,
        )),
        ("SPLIT_3TS10_1LV_TP", lambda off, sl: simulate_split_shared(
            ctx,
            dict(score_mat=s3_fac["TS10"], slot_target_arr=p15_3, n_slots=3, hold_buffer=12, size=(0.0, 0.10), min_trad20=18, min_adv20=3e6),
            dict(score_mat=v3_fac["SL_AMI_LV"], slot_target_arr=p15_1, n_slots=1, hold_buffer=20, size=(0.0, 0.10), stop_loss=-0.12, take_profit=0.30),
            check_offset=off, slip=sl,
        )),
        # 2) 2.5万 + 2.5万 独立双子账户（Leg B 保留独立 NAV_DD + TP30_SL12）
        ("INDEP_25kTS10P15_25kLVDD", lambda off, sl: simulate_indep_half(
            ctx,
            dict(score_mat=s3_fac["TS10"], slot_target_arr=p15_2, n_slots=2, hold_buffer=12, size=(0.0, 0.10), min_trad20=18, min_adv20=3e6),
            dict(score_mat=v3_fac["SL_AMI_LV"], slot_target_arr=p15_2, n_slots=2, hold_buffer=20, size=(0.0, 0.10), stop_loss=-0.12, take_profit=0.30, nav_dd_ladder=True),
            check_offset=off, slip=sl,
        )),
        ("INDEP_25kTS10L1520_25kLVDD", lambda off, sl: simulate_indep_half(
            ctx,
            dict(score_mat=s3_fac["TS10"], slot_target_arr=l1520_2, n_slots=2, hold_buffer=12, size=(0.0, 0.08), min_trad20=18, min_adv20=3e6),
            dict(score_mat=v3_fac["SL_AMI_LV"], slot_target_arr=p15_2, n_slots=2, hold_buffer=20, size=(0.0, 0.10), stop_loss=-0.12, take_profit=0.30, nav_dd_ladder=True),
            check_offset=off, slip=sl,
        )),
        # 3) 因子融合（单 4 槽位）
        ("BLEND_70TS10_30LV_N4", lambda off, sl: simulate_full(
            ctx, score_mat=blend_70_30, slot_target_arr=timings["P15"],
            n_slots=4, hold_buffer=15, size=(0.0, 0.10), min_trad20=18, min_adv20=3e6,
            check_offset=off, clean_val=True, slip=sl,
        )),
        ("BLEND_50TS10_50LV_N4", lambda off, sl: simulate_full(
            ctx, score_mat=blend_50_50, slot_target_arr=timings["P15"],
            n_slots=4, hold_buffer=15, size=(0.0, 0.10), min_trad20=18, min_adv20=3e6,
            check_offset=off, clean_val=True, slip=sl,
        )),
    ]

    results = []
    print("\n================ TS10 + SL_AMI_LV 拆槽/融合 5 相位中位数审计 ================", flush=True)
    for name, fn in tests:
        r = audit_runner(asof, name, fn)
        results.append(r)
        f, d, o, p = r["full"], r["design"], r["oos_2307"], r["p22_26"]
        y24, y25, y26 = r["yearly_med"]["2024"], r["yearly_med"]["2025"], r["yearly_med"]["2026"]
        print(
            f"  {name:27s} ({r['trades_yr']:4.0f}笔) | "
            f"全 {f['ann']*100:4.1f}%/{f['mdd']*100:5.1f}%/C{f['calmar']:.2f} | "
            f"设 {d['ann']*100:4.1f}%/{d['mdd']*100:5.1f}% | "
            f"OOS {o['ann']*100:4.1f}%/{o['mdd']*100:5.1f}% | "
            f"22-26 {p['ann']*100:4.1f}%/{p['mdd']*100:5.1f}% (0.4%:{r['slip04_off0']['p22_26_ann']*100:4.1f}%) | "
            f"24:{y24['ret']*100:+.0f}% 25:{y25['ret']*100:+.0f}% 26:{y26['ret']*100:+.1f}%/{y26['mdd']*100:.1f}%",
            flush=True,
        )

    out_path = ROOT / "results" / f"v4_split_audit_{asof.replace('-', '')}.json"
    out_path.write_text(json.dumps({"asof": asof, "results": results}, ensure_ascii=False, indent=2))
    print(f"\n已保存: {out_path} ({time.time()-t0:.1f}s)", flush=True)


if __name__ == "__main__":
    main()
