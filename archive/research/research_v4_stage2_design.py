#!/usr/bin/env python3
"""
V4 研究 Stage 2：严格在设计集 (2011-09-27 ~ 2023-06-30) 上系统筛选：
  A) 稳健高 alpha 因子组合（TS10 / TS15 / TS+MAX / TS+LT）与持仓结构 (N=3/4, BUF, size)
  B) 择时梯子（半仓抢反弹 / MA10 快接回 / 微盘波动率降仓 / 市场广度刹车）
  C) 智能净值回撤刹车（趋势确认即恢复，解决 S1 NAV_DD 踏空 60 天的问题）+ 宽止盈止损
全部用 5 相位中位数在设计集排序，严禁触碰 OOS (2023-07-01~)。
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from research.f1_lab import Data, ma_scale, slice_stats
from research.f1_v3_hedge_guard import COMMON_START, DESIGN_END
from research.ashare_5w_n4 import filter_universe_codes
from research.ashare_5w_n4_v2 import build_microcap_index
from research.ashare_5w_n4_opt import build_ladder_signals


def build_stage2_factors(D: Data) -> dict[str, np.ndarray]:
    dates, cols = D.dates, D.c.columns
    ret = D.ret.reindex(index=dates, columns=cols)
    amt = D.amount.reindex(index=dates, columns=cols).replace(0, np.nan)
    mcap = D.mktcap.reindex(index=dates, columns=cols).replace(0, np.nan)
    raw_c = D.p["raw_close"].reindex(index=dates, columns=cols).replace(0, np.nan)

    r_size = (-np.log(mcap)).rank(axis=1, pct=True)
    r_lowpx = (-np.log(raw_c)).rank(axis=1, pct=True)
    r_ami60 = D.fac.reindex(index=dates, columns=cols).rank(axis=1, pct=True)
    r_nomax20 = (-ret.rolling(20, min_periods=10).max()).rank(axis=1, pct=True)
    turn = (amt / mcap).clip(0, 1.0)
    r_lowturn = (-turn.rolling(20, min_periods=10).mean()).rank(axis=1, pct=True)
    r_turnstd = (-turn.rolling(20, min_periods=10).std()).rank(axis=1, pct=True)
    r_turnstd60 = (-turn.rolling(60, min_periods=20).std()).rank(axis=1, pct=True)

    return {
        "SL_AMI60": (0.45 * r_size + 0.25 * r_lowpx + 0.30 * r_ami60).values,
        "TS10": (0.42 * r_size + 0.23 * r_lowpx + 0.25 * r_ami60 + 0.10 * r_turnstd).values,
        "TS15": (0.40 * r_size + 0.20 * r_lowpx + 0.25 * r_ami60 + 0.15 * r_turnstd).values,
        "TS20": (0.38 * r_size + 0.20 * r_lowpx + 0.22 * r_ami60 + 0.20 * r_turnstd).values,
        "TS60_15": (0.40 * r_size + 0.20 * r_lowpx + 0.25 * r_ami60 + 0.15 * r_turnstd60).values,
        "TS10_MAX10": (0.40 * r_size + 0.20 * r_lowpx + 0.20 * r_ami60 + 0.10 * r_turnstd + 0.10 * r_nomax20).values,
        "TS10_LT10": (0.40 * r_size + 0.20 * r_lowpx + 0.20 * r_ami60 + 0.10 * r_turnstd + 0.10 * r_lowturn).values,
        "TS_LT_MAX": (0.38 * r_size + 0.20 * r_lowpx + 0.20 * r_ami60 + 0.10 * r_turnstd + 0.06 * r_lowturn + 0.06 * r_nomax20).values,
    }


def build_stage2_timings(D: Data, micro_px: pd.Series, main_mask: np.ndarray) -> dict[str, np.ndarray]:
    ladders = build_ladder_signals(micro_px, panic_5d=-0.06)
    p15 = ladders["ORIG_P15"]
    n = len(micro_px)

    dummy = pd.Series(0.0, index=micro_px.index)
    s_m8 = ma_scale(dummy, micro_px, ma=8, cut=0.0, hyst=0.008).values
    s_m10 = ma_scale(dummy, micro_px, ma=10, cut=0.0, hyst=0.010).values
    s_m15 = ma_scale(dummy, micro_px, ma=15, cut=0.0, hyst=0.012).values
    s_m20 = ma_scale(dummy, micro_px, ma=20, cut=0.0, hyst=0.015).values
    r5 = (micro_px / micro_px.shift(5) - 1.0).shift(1).fillna(0.0).values
    mret = micro_px.pct_change().fillna(0.0)
    mvol20 = (mret.rolling(20, min_periods=10).std() * np.sqrt(252)).shift(1).fillna(0.0).values

    # 1) 半仓快接回：p15 为 4；若处于空仓但站上 MA8 且 5 日未急跌 -> 给 2 只试探；MA15 恢复给 4 只
    p15_half_en8 = np.where(p15 > 0, 4, np.where((s_m8 > 0.5) & (r5 > -0.02), 2, 0))

    # 2) 非对称 MA15 出 / MA10 进（比 MA5 更稳，避免 2015/2018 假反弹）
    ex15_en10 = np.ones(n, dtype=int) * 4
    st = 1
    ma15 = micro_px.rolling(15, min_periods=15).mean().shift(1).values
    ma10 = micro_px.rolling(10, min_periods=10).mean().shift(1).values
    px_prev = micro_px.shift(1).values
    for i in range(n):
        if np.isnan(ma15[i]) or np.isnan(ma10[i]):
            ex15_en10[i] = 4
            continue
        if st == 1:
            if (px_prev[i] < ma15[i] * 0.988) or (r5[i] <= -0.06):
                st = 0
        else:
            if (px_prev[i] > ma10[i] * 1.005) and (r5[i] > 0.0):
                st = 1
        ex15_en10[i] = 4 if st == 1 else 0

    # 3) 高波降仓 P15_VOL35: 微盘20日年化波动 > 35% 时最多半仓(2只)
    p15_vol35 = np.where((p15 > 0) & (mvol20 > 0.35), 2, p15)
    p15_vol30 = np.where((p15 > 0) & (mvol20 > 0.30), 2, p15)

    # 4) 市场广度保护（主板非ST收盘 > MA20 占比，严格 t-1）
    c_main = D.c.loc[:, main_mask]
    br20 = ((c_main > c_main.rolling(20, min_periods=10).mean()).sum(axis=1) / c_main.notna().sum(axis=1)).shift(1).fillna(0.5).values
    p15_br25 = np.where(br20 < 0.22, 0, np.where((p15 > 0) & (br20 < 0.32), 2, p15))
    p15_br_only = np.where(br20 < 0.22, 0, p15)

    # 5) M15/M20 双均线阶梯：双上=4，仅站上M15或M20=2，双破或急跌=0
    panic = np.zeros(n, dtype=bool)
    in_p = False
    for i in range(n):
        if r5[i] <= -0.06:
            in_p = True
        elif in_p and r5[i] >= 0.0 and s_m15[i] > 0.5:
            in_p = False
        panic[i] = in_p
    lad_15_20 = np.where(panic | ((s_m15 < 0.5) & (s_m20 < 0.5)), 0, np.where((s_m15 > 0.5) & (s_m20 > 0.5), 4, 2))

    return {
        "P15": p15,
        "P15_HALF_EN8": p15_half_en8,
        "EX15_EN10": ex15_en10,
        "P15_VOL35": p15_vol35,
        "P15_VOL30": p15_vol30,
        "P15_BR25": p15_br25,
        "P15_BR22": p15_br_only,
        "LAD_15_20": lad_15_20,
    }


def prepare_ctx(D: Data):
    dates, cols = D.dates, D.c.columns
    univ_mask = filter_universe_codes(cols, allow_cyb=False)
    adj_c = D.c.reindex(index=dates, columns=cols).values
    raw_c_df = D.p["raw_close"].reindex(index=dates, columns=cols)
    raw_c = raw_c_df.values
    raw_c_ff = raw_c_df.ffill().values
    mcap = D.mktcap.reindex(index=dates, columns=cols).values
    ret = D.ret.reindex(index=dates, columns=cols).values
    amt_df = D.amount.reindex(index=dates, columns=cols).fillna(0.0)
    amt = amt_df.values
    seas = D.seasoned.reindex(index=dates, columns=cols).fillna(False).values
    trad = (amt > 0) & seas & np.isfinite(raw_c) & (raw_c > 0)
    st_mask = D.st.reindex(index=dates, columns=cols).fillna(False).values
    trad20_cnt = pd.DataFrame(trad, index=dates, columns=cols).rolling(20, min_periods=1).sum().values
    adv20 = amt_df.rolling(20, min_periods=10).mean().values
    return {
        "dates": dates, "cols": cols, "univ_mask": univ_mask,
        "adj_c": adj_c, "raw_c": raw_c, "raw_c_ff": raw_c_ff,
        "mcap": mcap, "ret": ret, "trad": trad, "st_mask": st_mask, "seas": seas,
        "trad20_cnt": trad20_cnt, "adv20": adv20,
    }


def sim_fast_design(
    ctx: dict,
    score_mat: np.ndarray,
    slot_target_arr: np.ndarray,
    micro_px: pd.Series,
    n_slots: int = 4,
    check_every: int = 5,
    check_offset: int = 0,
    hold_buffer: int = 12,
    size: tuple[float, float] = (0.00, 0.10),
    min_price: float = 2.5,
    max_price: float = 60.0,
    min_trad20: int = 18,
    min_adv20: float = 3e6,
    stop_loss: float | None = None,
    take_profit: float | None = None,
    # 智能净值回撤控制: 'none' | 'smart_dd' (跌破-12%空仓，微盘回MA10且5日正收益即重置) | 'nav_ma25'
    dd_mode: str = "none",
    dd_trig: float = -0.12,
    dd_half: float = -0.08,
    clean_val: bool = True,
    slip: float = 0.002,
) -> tuple[pd.Series, float]:
    dates = ctx["dates"]
    T = len(dates)
    univ_mask = ctx["univ_mask"]
    adj_c, raw_c, raw_c_ff = ctx["adj_c"], ctx["raw_c"], ctx["raw_c_ff"]
    mcap, ret, trad, st_mask, seas = ctx["mcap"], ctx["ret"], ctx["trad"], ctx["st_mask"], ctx["seas"]
    trad20_cnt, adv20 = ctx["trad20_cnt"], ctx["adv20"]

    m_px_prev = micro_px.shift(1).values
    m_ma10_prev = micro_px.rolling(10, min_periods=10).mean().shift(1).values
    m_r5_prev = (micro_px / micro_px.shift(5) - 1.0).shift(1).fillna(0.0).values

    start_i = int(np.searchsorted(dates, pd.Timestamp(COMMON_START)))
    end_i = int(np.searchsorted(dates, pd.Timestamp(DESIGN_END), side="right"))

    slots: list[list | None] = [None] * n_slots
    cash = 50000.0
    nav_hist = np.full(T, 50000.0, dtype=float)
    mmf_daily = 0.02 / 252.0
    trade_count = 0

    # smart_dd 状态
    hwm = 50000.0
    in_brake = False
    brake_days = 0

    def buy_cost(v: float) -> float: return max(5.0, v * 0.00025) + v * slip
    def sell_cost(v: float) -> float: return max(5.0, v * 0.00025) + v * (0.0005 + slip)
    def can_sell(ti: int, j: int) -> bool:
        r = ret[ti, j]
        if np.isnan(raw_c[ti, j]) or raw_c[ti, j] <= 0: return False
        if not np.isnan(r) and r <= -0.095: return False
        return bool(trad[ti, j])

    for i in range(start_i, end_i):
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
        if i > start_i + 10:
            prev_nav = nav_hist[i - 1]
            if dd_mode == "smart_dd":
                # 60日高点回撤 + 趋势恢复解锁
                win_hi = nav_hist[max(start_i, i - 60):i].max()
                hwm = max(hwm, prev_nav)
                if in_brake:
                    brake_days += 1
                    if brake_days >= 3 and np.isfinite(m_ma10_prev[i]) and m_px_prev[i] > m_ma10_prev[i] * 1.005 and m_r5_prev[i] > 0.0:
                        in_brake = False
                        brake_days = 0
                        hwm = prev_nav
                    else:
                        active_slots = 0
                else:
                    dd_60 = prev_nav / min(hwm, win_hi) - 1.0 if min(hwm, win_hi) > 0 else 0.0
                    dd_hwm = prev_nav / hwm - 1.0 if hwm > 0 else 0.0
                    # 用 60日窗口回撤避免太旧高点干扰
                    dd_use = prev_nav / win_hi - 1.0 if win_hi > 0 else 0.0
                    if dd_use <= dd_trig:
                        in_brake = True
                        brake_days = 0
                        active_slots = 0
                    elif dd_use <= dd_half:
                        active_slots = min(active_slots, max(1, n_slots // 2))
            elif dd_mode == "nav_dd_orig":
                win_hi = nav_hist[max(start_i, i - 60):i].max()
                dd_prev = prev_nav / win_hi - 1.0 if win_hi > 0 else 0.0
                if dd_prev <= dd_trig:
                    active_slots = 0
                elif dd_prev <= dd_half:
                    active_slots = min(active_slots, max(1, n_slots // 2))
            elif dd_mode == "nav_ma25":
                if i - start_i >= 25:
                    ma25 = nav_hist[i - 25:i].mean()
                    if prev_nav < ma25 * 0.985:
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
                & (trad20_cnt[si] >= min_trad20)
                & np.isfinite(adv20[si]) & (adv20[si] >= min_adv20)
            )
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

    ns = pd.Series(nav_hist[start_i:end_i], index=dates[start_i:end_i])
    return ns.pct_change().fillna(0.0), trade_count / (len(ns) / 252.0)


def eval_5p(ctx, fm, tarr, micro_px, **kw):
    ac, mc, cc, ao, mo, tr = [], [], [], [], [], []
    for off in range(5):
        rs, ty = sim_fast_design(ctx, fm, tarr, micro_px, check_offset=off, clean_val=True, **kw)
        s = slice_stats(rs, COMMON_START, DESIGN_END)
        ac.append(s["ann"]); mc.append(s["mdd"]); cc.append(s["calmar"]); tr.append(ty)
        rso, _ = sim_fast_design(ctx, fm, tarr, micro_px, check_offset=off, clean_val=False, **kw)
        so = slice_stats(rso, COMMON_START, DESIGN_END)
        ao.append(so["ann"]); mo.append(so["mdd"])
    return float(np.median(ac)), float(np.median(mc)), float(np.median(cc)), float(np.median(ao)), float(np.median(mo)), float(np.median(tr))


def main():
    t0 = time.time()
    D = Data()
    ctx = prepare_ctx(D)
    main_mask = ctx["univ_mask"]
    micro_px = build_microcap_index(D, main_mask)
    factors = build_stage2_factors(D)
    timings = build_stage2_timings(D, micro_px, main_mask)
    print(f"准备完成 ({time.time()-t0:.1f}s)", flush=True)

    tests = [
        # 1) 因子微调 + N=3/4 + buf + size (固定 P15)
        ("TS10_N4_B12_P15",       "TS10",       "P15",          4, 5, 12, (0.00, 0.10), None,  None, "none", -0.12, -0.08),
        ("TS15_N4_B12_P15",       "TS15",       "P15",          4, 5, 12, (0.00, 0.10), None,  None, "none", -0.12, -0.08),
        ("TS20_N4_B12_P15",       "TS20",       "P15",          4, 5, 12, (0.00, 0.10), None,  None, "none", -0.12, -0.08),
        ("TS60_15_N4_B12_P15",    "TS60_15",    "P15",          4, 5, 12, (0.00, 0.10), None,  None, "none", -0.12, -0.08),
        ("TS10_MAX10_N4_B12",     "TS10_MAX10", "P15",          4, 5, 12, (0.00, 0.10), None,  None, "none", -0.12, -0.08),
        ("TS10_LT10_N4_B12",      "TS10_LT10",  "P15",          4, 5, 12, (0.00, 0.10), None,  None, "none", -0.12, -0.08),
        ("TS_LT_MAX_N4_B12",      "TS_LT_MAX",  "P15",          4, 5, 12, (0.00, 0.10), None,  None, "none", -0.12, -0.08),
        ("TS15_N4_B15_P15",       "TS15",       "P15",          4, 5, 15, (0.00, 0.10), None,  None, "none", -0.12, -0.08),
        ("TS15_N4_B12_sz08",      "TS15",       "P15",          4, 5, 12, (0.00, 0.08), None,  None, "none", -0.12, -0.08),
        ("TS15_N3_B10_sz08",      "TS15",       "P15",          3, 5, 10, (0.00, 0.08), None,  None, "none", -0.12, -0.08),
        # 2) 择时与风控组合 (在 TS15 / TS_LT_MAX 上)
        ("TS15_HALF_EN8",         "TS15",       "P15_HALF_EN8", 4, 5, 12, (0.00, 0.10), None,  None, "none", -0.12, -0.08),
        ("TS15_EX15_EN10",        "TS15",       "EX15_EN10",    4, 5, 12, (0.00, 0.10), None,  None, "none", -0.12, -0.08),
        ("TS15_VOL35",            "TS15",       "P15_VOL35",    4, 5, 12, (0.00, 0.10), None,  None, "none", -0.12, -0.08),
        ("TS15_VOL30",            "TS15",       "P15_VOL30",    4, 5, 12, (0.00, 0.10), None,  None, "none", -0.12, -0.08),
        ("TS15_BR25",             "TS15",       "P15_BR25",     4, 5, 12, (0.00, 0.10), None,  None, "none", -0.12, -0.08),
        ("TS15_BR22",             "TS15",       "P15_BR22",     4, 5, 12, (0.00, 0.10), None,  None, "none", -0.12, -0.08),
        ("TS15_LAD15_20",         "TS15",       "LAD_15_20",    4, 5, 12, (0.00, 0.10), None,  None, "none", -0.12, -0.08),
        # 3) 智能净值回撤控制 & 止盈止损
        ("TS15_SMART_DD12",       "TS15",       "P15",          4, 5, 12, (0.00, 0.10), None,  None, "smart_dd", -0.12, -0.08),
        ("TS15_SMART_DD14",       "TS15",       "P15",          4, 5, 12, (0.00, 0.10), None,  None, "smart_dd", -0.14, -0.08),
        ("TS15_ORIG_DD14",        "TS15",       "P15",          4, 5, 12, (0.00, 0.10), None,  None, "nav_dd_orig", -0.14, -0.08),
        ("TS15_NAV_MA25",         "TS15",       "P15",          4, 5, 12, (0.00, 0.10), None,  None, "nav_ma25", -0.14, -0.08),
        ("TS15_TP35_SL12",        "TS15",       "P15",          4, 5, 12, (0.00, 0.10), -0.12, 0.35, "none", -0.12, -0.08),
        ("TS15_TP35_SL12_SDD12",  "TS15",       "P15",          4, 5, 12, (0.00, 0.10), -0.12, 0.35, "smart_dd", -0.12, -0.08),
        ("TS15_VOL35_SDD12",      "TS15",       "P15_VOL35",    4, 5, 12, (0.00, 0.10), None,  None, "smart_dd", -0.12, -0.08),
        ("TSLTM_VOL35_SDD12",     "TS_LT_MAX",  "P15_VOL35",    4, 5, 12, (0.00, 0.10), None,  None, "smart_dd", -0.12, -0.08),
        ("TSLTM_HALF_EN8_VOL35",  "TS_LT_MAX",  "P15_HALF_EN8", 4, 5, 12, (0.00, 0.10), None,  None, "smart_dd", -0.12, -0.08),
    ]

    print("\n=== Stage 2: 设计集 (<=2023-06-30) 5相位中位数 ===", flush=True)
    for name, fn, tn, ns, chk, buf, sz, sl, tp, ddm, ddt, ddh in tests:
        ac, mc, cc, ao, mo, tr = eval_5p(
            ctx, factors[fn], timings[tn], micro_px,
            n_slots=ns, check_every=chk, hold_buffer=buf, size=sz,
            stop_loss=sl, take_profit=tp, dd_mode=ddm, dd_trig=ddt, dd_half=ddh,
        )
        print(
            f"  {name:22s} ({tr:4.0f}笔) | clean: {ac*100:5.1f}% / {mc*100:5.1f}% / C{cc:.2f} | "
            f"orig: {ao*100:5.1f}% / {mo*100:5.1f}%",
            flush=True,
        )


if __name__ == "__main__":
    main()
