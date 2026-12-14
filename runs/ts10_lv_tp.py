#!/usr/bin/env python3
"""
原版 2 TS10 + 2 LV_TP 独立策略（SPLIT_2TS10_2LV_TP）
===================================================
完全自包含实现，不依赖 archive/ 或任何其他策略：
  - 股票池：纯沪深主板（剔除 688/689/300/301/8/4/920），上市 >= 250 日，非 ST，股价 [2.5, 60.0] 元，流通市值 0~10% 分位
  - 择时：主板非 ST 后 10% 市值等权微盘指数 P15（MA15±1.2% 滞回 + 5日急跌 <= -6% 恐慌熔断）
  - Leg A（2 TS10）：0.42*小市值 + 0.23*低价 + 0.25*Amihud60 + 0.10*低换手波动；hold_buffer=12，min_trad20=18，min_adv20=300万
  - Leg B（2 LV_TP）：0.40*小市值 + 0.20*低价 + 0.25*Amihud60 + 0.15*低波动20；hold_buffer=20，止盈 +30%，止损 -12%
  - 资金池：共享初始资金（默认 50,000 元），4 槽等权，100 股整手，跨腿去重，闲置现金按年化 2% 计息
  - 严格无未来函数：所有选股排名、择时与止盈止损判定均基于 t-1 日收盘数据，t 日撮合执行
"""
from __future__ import annotations

import threading
from typing import Any

import numpy as np
import pandas as pd

STRATEGY_META: dict[str, Any] = {
    "id": "ts10_lv_tp",
    "name": "2 TS10 + 2 LV_TP (原版)",
    "short_name": "2 TS10 + 2 LV_TP",
    "version": "1.0",
    "description": (
        "纯主板微盘双腿轮动：2只 TS10 进攻腿（换手稳态+流动性过滤，BUF12）"
        " + 2只 LV_TP 防守腿（低波+止盈30%/止损-12%，BUF20），叠加微盘 P15 择时。"
    ),
    "default_params": {
        "start_date": "2026-01-01",
        "end_date": "",
        "capital": 50000.0,
        "slip": 0.002,
        "check_offset": 0,
    },
    "params_schema": [
        {"key": "start_date", "label": "起始日期", "type": "date", "default": "2026-01-01"},
        {"key": "end_date", "label": "结束日期", "type": "date", "default": ""},
        {"key": "capital", "label": "初始本金(元)", "type": "number", "default": 50000, "min": 10000, "step": 1000},
        {"key": "slip", "label": "单边滑点", "type": "number", "default": 0.002, "min": 0.0, "max": 0.02, "step": 0.0005},
        {"key": "check_offset", "label": "调仓相位(0-4)", "type": "integer", "default": 0, "min": 0, "max": 4},
    ],
}

COMMON_START = "2011-09-27"
MIN_PRICE = 2.5
MAX_PRICE = 60.0
CHECK_EVERY = 5
MMF_ANN = 0.02

_CTX_LOCK = threading.RLock()
_CTX_CACHE: dict[str, Any] = {"mtime": None, "ctx": None}
_SIM_LOCK = threading.RLock()
_SIM_CACHE: dict[tuple[Any, ...], dict[str, Any]] = {}
_SIM_CACHE_MAX = 16


def _filter_mainboard_mask(cols: pd.Index) -> np.ndarray:
    mask = np.zeros(len(cols), dtype=bool)
    for j, c in enumerate(cols):
        s = str(c)
        if s.startswith(("688", "689", "8", "4", "920", "300", "301")):
            continue
        mask[j] = True
    return mask


def _ma_scale_hyst(idx: pd.Series, ma: int = 15, cut: float = 0.0, hyst: float = 0.012) -> np.ndarray:
    m = idx.rolling(ma).mean()
    prev_i = idx.shift(1).to_numpy(dtype=np.float64)
    prev_m = m.shift(1).to_numpy(dtype=np.float64)
    state = 1.0
    out = np.empty(len(idx), dtype=np.float64)
    for j in range(len(idx)):
        pi, pm = prev_i[j], prev_m[j]
        if np.isfinite(pi) and np.isfinite(pm):
            if state >= 1.0 and pi < pm * (1.0 - hyst):
                state = cut
            elif state < 1.0 and pi > pm * (1.0 + hyst):
                state = 1.0
        out[j] = state
    return out


def _build_microcap_index(
    dates: pd.DatetimeIndex,
    main_mask: np.ndarray,
    mcap: np.ndarray,
    ret_fill0: np.ndarray,
    st_mask: np.ndarray,
    amt: np.ndarray,
    seas: np.ndarray,
) -> pd.Series:
    T = len(dates)
    idx_ret = np.zeros(T, dtype=np.float64)
    for i in range(1, T):
        mc = mcap[i - 1]
        valid = main_mask & (~st_mask[i - 1]) & seas[i - 1] & (amt[i - 1] > 0) & np.isfinite(mc) & (mc > 0)
        if valid.sum() < 50:
            continue
        q10 = np.quantile(mc[valid], 0.10)
        pool = valid & (mc <= q10)
        if pool.sum() > 0:
            idx_ret[i] = float(np.nanmean(np.clip(ret_fill0[i, pool], -0.11, 0.11)))
    return pd.Series(np.cumprod(1.0 + idx_ret), index=dates)


def _build_p15_signal(micro_px: pd.Series) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    s_m15 = _ma_scale_hyst(micro_px, ma=15, cut=0.0, hyst=0.012)
    r5 = (micro_px / micro_px.shift(5) - 1.0).shift(1).fillna(0.0).to_numpy(dtype=np.float64)
    ma15_prev = micro_px.rolling(15).mean().shift(1).to_numpy(dtype=np.float64)
    px_prev = micro_px.shift(1).to_numpy(dtype=np.float64)

    n = len(micro_px)
    panic = np.zeros(n, dtype=bool)
    in_p = False
    for i in range(n):
        if r5[i] <= -0.06:
            in_p = True
        elif in_p and r5[i] >= 0.0 and s_m15[i] > 0.5:
            in_p = False
        panic[i] = in_p

    p15_total = np.where((s_m15 > 0.5) & (~panic), 4, 0)
    return p15_total, panic, px_prev, ma15_prev


def _prepare_context(market_data: Any) -> dict[str, Any]:
    mtime = getattr(market_data, "mtime", None)
    with _CTX_LOCK:
        if mtime is not None and _CTX_CACHE["mtime"] == mtime and _CTX_CACHE["ctx"] is not None:
            return _CTX_CACHE["ctx"]

        piv = market_data.piv
        dates = market_data.dates
        cols = market_data.cols
        names = getattr(market_data, "names", {})

        univ_mask = _filter_mainboard_mask(cols)
        close_df = piv["close"].reindex(index=dates, columns=cols)
        raw_c_df = piv["raw_close"].reindex(index=dates, columns=cols)
        mcap_df = piv["mktcap"].reindex(index=dates, columns=cols)
        amt_df = piv["amount"].reindex(index=dates, columns=cols)

        ret_df = close_df.pct_change(fill_method=None)
        seas_df = close_df.shift(250).notna()
        st_df = ret_df.abs().rolling(250, min_periods=120).max() <= 0.055

        amt_nz = amt_df.replace(0, np.nan)
        mcap_nz = mcap_df.replace(0, np.nan)
        raw_c_nz = raw_c_df.replace(0, np.nan)

        fac_ami60 = (ret_df.abs() / (amt_nz / 1e8)).rolling(60).mean()
        r_size = (-np.log(mcap_nz)).rank(axis=1, pct=True)
        r_lowpx = (-np.log(raw_c_nz)).rank(axis=1, pct=True)
        r_ami60 = fac_ami60.rank(axis=1, pct=True)
        turn = (amt_nz / mcap_nz).clip(0, 1.0)
        r_turnstd = (-turn.rolling(20, min_periods=10).std()).rank(axis=1, pct=True)
        r_lowvol = (-ret_df.rolling(20, min_periods=10).std()).rank(axis=1, pct=True)

        score_ts10 = (0.42 * r_size + 0.23 * r_lowpx + 0.25 * r_ami60 + 0.10 * r_turnstd).to_numpy(dtype=np.float64)
        score_lv = (0.40 * r_size + 0.20 * r_lowpx + 0.25 * r_ami60 + 0.15 * r_lowvol).to_numpy(dtype=np.float64)

        adj_c = close_df.to_numpy(dtype=np.float64)
        raw_c = raw_c_df.to_numpy(dtype=np.float64)
        raw_c_ff = raw_c_df.ffill().to_numpy(dtype=np.float64)
        mcap = mcap_df.to_numpy(dtype=np.float64)
        ret = ret_df.to_numpy(dtype=np.float64)
        ret_fill0 = ret_df.fillna(0.0).to_numpy(dtype=np.float64)
        amt_f0_df = amt_df.fillna(0.0)
        amt = amt_f0_df.to_numpy(dtype=np.float64)
        seas = seas_df.fillna(False).to_numpy(dtype=bool)
        st_mask = st_df.fillna(False).to_numpy(dtype=bool)
        trad = (amt > 0) & seas & np.isfinite(raw_c) & (raw_c > 0)
        trad20_cnt = pd.DataFrame(trad, index=dates, columns=cols).rolling(20, min_periods=1).sum().to_numpy(dtype=np.float64)
        adv20 = amt_f0_df.rolling(20, min_periods=10).mean().to_numpy(dtype=np.float64)

        micro_px = _build_microcap_index(dates, univ_mask, mcap, ret_fill0, st_mask, amt, seas)
        p15_total, panic_arr, micro_prev, ma15_prev = _build_p15_signal(micro_px)
        p15_2 = np.where(p15_total > 0, 2, 0)
        val_base = (
            univ_mask[None, :]
            & (~st_mask)
            & seas
            & np.isfinite(mcap)
            & (mcap > 0)
            & np.isfinite(raw_c)
            & (raw_c >= MIN_PRICE)
            & (raw_c <= MAX_PRICE)
        )

        ctx = {
            "mtime": mtime,
            "dates": dates,
            "cols": cols,
            "codes": [str(c).zfill(6) for c in cols],
            "names": names,
            "univ_mask": univ_mask,
            "adj_c": adj_c,
            "raw_c": raw_c,
            "raw_c_ff": raw_c_ff,
            "mcap": mcap,
            "ret": ret,
            "trad": trad,
            "st_mask": st_mask,
            "seas": seas,
            "val_base": val_base,
            "trad20_cnt": trad20_cnt,
            "adv20": adv20,
            "score_ts10": score_ts10,
            "score_lv": score_lv,
            "micro_px": micro_px,
            "p15_2": p15_2,
            "p15_total": p15_total,
            "panic_arr": panic_arr,
            "micro_prev": micro_prev,
            "ma15_prev": ma15_prev,
        }
        if mtime is not None:
            _CTX_CACHE["mtime"] = mtime
            _CTX_CACHE["ctx"] = ctx
            with _SIM_LOCK:
                _SIM_CACHE.clear()
        return ctx


def _perf_stats(ret_s: pd.Series) -> dict[str, Any]:
    r = ret_s.dropna()
    if len(r) < 2:
        return {"tot_ret": 0.0, "ann": 0.0, "mdd": 0.0, "sharpe": 0.0, "calmar": 0.0, "vol": 0.0, "n_days": int(len(r))}
    eq = (1.0 + r).cumprod()
    yrs = len(r) / 252.0
    tot = float(eq.iloc[-1] - 1.0)
    ann = float(eq.iloc[-1] ** (1.0 / yrs) - 1.0) if eq.iloc[-1] > 0 and yrs > 0 else 0.0
    mdd = float((eq / eq.cummax() - 1.0).min())
    vol = float(r.std() * np.sqrt(252.0))
    sharpe = float(r.mean() * 252.0 / vol) if vol > 0 else 0.0
    calmar = float(ann / abs(mdd)) if mdd < 0 else 0.0
    return {
        "tot_ret": round(tot, 6),
        "ann": round(ann, 6),
        "mdd": round(mdd, 6),
        "sharpe": round(sharpe, 4),
        "calmar": round(calmar, 4),
        "vol": round(vol, 6),
        "n_days": int(len(r)),
    }


def _top_candidates(ctx: dict[str, Any], si: int, leg_cfg: dict[str, Any], top_k: int = 10) -> list[dict[str, Any]]:
    mc = ctx["mcap"][si]
    sc = leg_cfg["score_mat"][si]
    rc = ctx["raw_c"][si]
    val = (
        ctx["univ_mask"]
        & (~ctx["st_mask"][si])
        & ctx["seas"][si]
        & np.isfinite(mc)
        & (mc > 0)
        & np.isfinite(sc)
        & np.isfinite(rc)
        & (rc >= MIN_PRICE)
        & (rc <= MAX_PRICE)
    )
    if leg_cfg.get("min_trad20", 0) > 0:
        val = val & (ctx["trad20_cnt"][si] >= leg_cfg["min_trad20"])
    if leg_cfg.get("min_adv20", 0.0) > 0:
        val = val & np.isfinite(ctx["adv20"][si]) & (ctx["adv20"][si] >= leg_cfg["min_adv20"])
    if val.sum() < 50:
        return []
    lo, hi = np.quantile(mc[val], [0.0, 0.10])
    idxs = np.where(val & (mc >= lo) & (mc <= hi))[0]
    if len(idxs) == 0:
        return []
    ranked = idxs[np.argsort(-sc[idxs])][:top_k]
    out = []
    for rank_i, j in enumerate(ranked, 1):
        code = ctx["codes"][int(j)]
        out.append(
            {
                "rank": rank_i,
                "code": code,
                "name": ctx["names"].get(code, ""),
                "close": round(float(rc[j]), 2),
                "mktcap_yi": round(float(mc[j]) / 1e8, 2),
                "adv20_wan": round(float(ctx["adv20"][si, j]) / 1e4, 1) if np.isfinite(ctx["adv20"][si, j]) else None,
                "score": round(float(sc[j]), 4),
            }
        )
    return out


def _next_weekday_str(dt: pd.Timestamp) -> str:
    cur = dt + pd.Timedelta(days=1)
    while cur.weekday() >= 5:
        cur += pd.Timedelta(days=1)
    return str(cur.date())


def _build_next_day_plan(
    ctx: dict[str, Any],
    last_idx: int,
    start_i: int,
    check_offset: int,
    slip: float,
    legs: list[tuple[range, dict[str, Any]]],
    slots: list[list[Any] | None],
    cash: float,
    nav_last: float,
    next_on: bool,
) -> dict[str, Any]:
    """Preview exact next-trading-day buy/sell/hold instructions based on last_idx close."""
    dates = ctx["dates"]
    codes = ctx["codes"]
    names = ctx["names"]
    adj_c, raw_c, raw_c_ff = ctx["adj_c"], ctx["raw_c"], ctx["raw_c_ff"]
    mcap, univ_mask = ctx["mcap"], ctx["univ_mask"]
    st_mask, seas = ctx["st_mask"], ctx["seas"]
    trad20_cnt, adv20 = ctx["trad20_cnt"], ctx["adv20"]

    next_i = last_idx + 1
    next_is_chk = ((next_i - start_i) % CHECK_EVERY) == (check_offset % CHECK_EVERY)
    next_date_est = _next_weekday_str(dates[last_idx])

    def sell_cost(v: float) -> float:
        return max(5.0, v * 0.00025) + v * (0.0005 + slip)

    def buy_cost(v: float) -> float:
        return max(5.0, v * 0.00025) + v * slip

    sim_slots: list[list[Any] | None] = [list(p) if p is not None else None for p in slots]
    est_cash = float(cash)
    sells: list[dict[str, Any]] = []
    buys: list[dict[str, Any]] = []
    holds: list[dict[str, Any]] = []
    sold_indices: set[int] = set()

    # 1) TP / SL + P15 timing exit
    leg_state: list[tuple[list[int], dict[str, Any], int]] = []
    for s_rng, cfg in legs:
        s_list = list(s_rng)
        act = cfg["n_slots"] if next_on else 0
        leg_state.append((s_list, cfg, act))

        sl, tp = cfg.get("stop_loss"), cfg.get("take_profit")
        if sl is not None or tp is not None:
            for s in s_list:
                pos = sim_slots[s]
                if pos is None:
                    continue
                j, sh, ep, pk, td = pos
                ap = adj_c[last_idx, j]
                ref_px = float(raw_c_ff[last_idx, j])
                if np.isfinite(ap) and ap > 0:
                    pnl = ap / ep - 1.0
                    reason = None
                    if sl is not None and pnl <= sl:
                        reason = f"触发止损({sl*100:.0f}%)"
                    elif tp is not None and pnl >= tp:
                        reason = f"触发止盈(+{tp*100:.0f}%)"
                    if reason is not None:
                        px_use = ref_px if np.isfinite(ref_px) and ref_px > 0 else td["rec_buy_px"]
                        v = sh * px_use
                        est_cash += v - sell_cost(v)
                        sold_indices.add(j)
                        sim_slots[s] = None
                        sells.append(
                            {
                                "leg": cfg["leg"],
                                "slot": s,
                                "code": codes[j],
                                "name": names.get(codes[j], ""),
                                "shares": int(sh),
                                "ref_px": round(px_use, 4),
                                "reason": reason,
                            }
                        )

        for s in s_list[act:]:
            pos = sim_slots[s]
            if pos is None:
                continue
            j, sh, ep, pk, td = pos
            ref_px = float(raw_c_ff[last_idx, j])
            px_use = ref_px if np.isfinite(ref_px) and ref_px > 0 else td["rec_buy_px"]
            v = sh * px_use
            est_cash += v - sell_cost(v)
            sold_indices.add(j)
            sim_slots[s] = None
            sells.append(
                {
                    "leg": cfg["leg"],
                    "slot": s,
                    "code": codes[j],
                    "name": names.get(codes[j], ""),
                    "shares": int(sh),
                    "ref_px": round(px_use, 4),
                    "reason": "P15择时清仓",
                }
            )

    # 2) Rank pool at last_idx and check hold_buffer if next_is_chk
    leg_ranked: list[tuple[list[int], dict[str, Any], np.ndarray, dict[int, int]]] = []
    for s_list, cfg, act in leg_state:
        active_s = s_list[:act]
        mc, sc, rc = mcap[last_idx], cfg["score_mat"][last_idx], raw_c[last_idx]
        val = (
            univ_mask
            & (~st_mask[last_idx])
            & seas[last_idx]
            & np.isfinite(mc)
            & (mc > 0)
            & np.isfinite(sc)
            & np.isfinite(rc)
            & (rc >= MIN_PRICE)
            & (rc <= MAX_PRICE)
        )
        if cfg.get("min_trad20", 0) > 0:
            val = val & (trad20_cnt[last_idx] >= cfg["min_trad20"])
        if cfg.get("min_adv20", 0.0) > 0:
            val = val & np.isfinite(adv20[last_idx]) & (adv20[last_idx] >= cfg["min_adv20"])

        ranked = np.array([], dtype=int)
        rank_map: dict[int, int] = {}
        if val.sum() >= 50:
            sz = cfg.get("size", (0.0, 0.10))
            lo, hi = np.quantile(mc[val], [sz[0], sz[1]])
            idxs = np.where(val & (mc >= lo) & (mc <= hi))[0]
            if len(idxs):
                ranked = idxs[np.argsort(-sc[idxs])]
                rank_map = {int(j): r_i for r_i, j in enumerate(ranked, 1)}
                if act > 0 and next_is_chk:
                    keep = set(int(x) for x in ranked[: cfg["hold_buffer"]])
                    for s in active_s:
                        pos = sim_slots[s]
                        if pos is not None and pos[0] not in keep:
                            j, sh, ep, pk, td = pos
                            ref_px = float(raw_c_ff[last_idx, j])
                            px_use = ref_px if np.isfinite(ref_px) and ref_px > 0 else td["rec_buy_px"]
                            v = sh * px_use
                            est_cash += v - sell_cost(v)
                            sold_indices.add(j)
                            sim_slots[s] = None
                            cur_rk = rank_map.get(j)
                            rk_note = f"第{cur_rk}名" if cur_rk is not None else "已出池"
                            sells.append(
                                {
                                    "leg": cfg["leg"],
                                    "slot": s,
                                    "code": codes[j],
                                    "name": names.get(codes[j], ""),
                                    "shares": int(sh),
                                    "ref_px": round(px_use, 4),
                                    "reason": f"跌出前{cfg['hold_buffer']}淘汰({rk_note})",
                                }
                            )
        leg_ranked.append((active_s, cfg, ranked, rank_map))

    # 3) Expected buys for empty active slots & remaining holds
    n_total = sum(cfg["n_slots"] for _, cfg in legs)
    total_need = sum(sum(1 for s in active_s if sim_slots[s] is None) for active_s, _, _, _ in leg_ranked)
    held_or_sold = {p[0] for p in sim_slots if p is not None} | sold_indices

    if total_need > 0 and est_cash > 1500.0:
        rem_need = total_need
        en = float(nav_last)
        for active_s, cfg, ranked, _ in leg_ranked:
            need = [s for s in active_s if sim_slots[s] is None]
            if not need or len(ranked) == 0:
                continue
            cands = [
                int(j)
                for j in ranked[:40]
                if int(j) not in held_or_sold
                and np.isfinite(raw_c[last_idx, j])
                and (MIN_PRICE <= raw_c[last_idx, j] <= MAX_PRICE)
            ]
            it = iter(cands)
            for s in need:
                bud = min(en / n_total, est_cash / max(1, rem_need))
                for j in it:
                    px = float(raw_c[last_idx, j])
                    msh = int((bud * 0.992) // (px * 100.0)) * 100
                    if msh >= 100:
                        v = msh * px
                        fee = buy_cost(v)
                        if v + fee <= est_cash:
                            est_cash -= v + fee
                            held_or_sold.add(j)
                            buys.append(
                                {
                                    "leg": cfg["leg"],
                                    "slot": s,
                                    "code": codes[j],
                                    "name": names.get(codes[j], ""),
                                    "est_shares": int(msh),
                                    "ref_px": round(px, 4),
                                    "est_amount": round(v, 2),
                                    "reason": f"{cfg['leg']} 补仓",
                                }
                            )
                            break
                rem_need -= 1

    for active_s, cfg, _, rank_map in leg_ranked:
        for s in active_s:
            pos = sim_slots[s]
            if pos is None:
                continue
            j, sh, ep, pk, td = pos
            ref_px = float(raw_c_ff[last_idx, j])
            px_use = ref_px if np.isfinite(ref_px) and ref_px > 0 else td["rec_buy_px"]
            holds.append(
                {
                    "leg": cfg["leg"],
                    "slot": s,
                    "code": codes[j],
                    "name": names.get(codes[j], ""),
                    "shares": int(sh),
                    "ref_px": round(px_use, 4),
                    "pool_rank": rank_map.get(j),
                    "hold_buffer": cfg["hold_buffer"],
                }
            )

    return {
        "signal_asof": str(dates[last_idx].date()),
        "next_trade_date_est": next_date_est,
        "is_check_day": bool(next_is_chk),
        "target_slots": 4 if next_on else 0,
        "has_actions": bool(sells or buys),
        "sells": sells,
        "buys": buys,
        "holds": holds,
        "est_cash_after": round(est_cash, 2),
    }


def simulate_ts10_lv_tp(
    ctx: dict[str, Any],
    start_date: str = COMMON_START,
    end_date: str = "",
    init_cash: float = 50000.0,
    slip: float = 0.002,
    check_offset: int = 0,
    clean_val: bool = True,
) -> dict[str, Any]:
    """Run original 2 TS10 + 2 LV_TP simulation and emit complete trade ledger & analytics."""
    dates = ctx["dates"]
    codes = ctx["codes"]
    names = ctx["names"]
    T = len(dates)

    start_ts = pd.Timestamp(start_date or COMMON_START)
    start_i = int(np.searchsorted(dates, start_ts))
    if start_i >= T:
        start_i = max(0, T - 1)
    if end_date:
        end_i = int(np.searchsorted(dates, pd.Timestamp(end_date), side="right"))
    else:
        end_i = T
    end_i = max(start_i + 1, min(end_i, T))

    univ_mask = ctx["univ_mask"]
    adj_c, raw_c, raw_c_ff = ctx["adj_c"], ctx["raw_c"], ctx["raw_c_ff"]
    mcap, ret, trad, st_mask, seas = ctx["mcap"], ctx["ret"], ctx["trad"], ctx["st_mask"], ctx["seas"]
    val_base = ctx["val_base"]
    trad20_cnt, adv20 = ctx["trad20_cnt"], ctx["adv20"]
    p15_2 = ctx["p15_2"]

    leg_a = {
        "leg": "TS10",
        "score_mat": ctx["score_ts10"],
        "slot_target_arr": p15_2,
        "n_slots": 2,
        "hold_buffer": 12,
        "size": (0.0, 0.10),
        "min_trad20": 18,
        "min_adv20": 3e6,
        "stop_loss": None,
        "take_profit": None,
    }
    leg_b = {
        "leg": "LV_TP",
        "score_mat": ctx["score_lv"],
        "slot_target_arr": p15_2,
        "n_slots": 2,
        "hold_buffer": 20,
        "size": (0.0, 0.10),
        "min_trad20": 0,
        "min_adv20": 0.0,
        "stop_loss": -0.12,
        "take_profit": 0.30,
    }

    n_a = leg_a["n_slots"]
    n_b = leg_b["n_slots"]
    n_total = n_a + n_b
    legs = [
        (range(0, n_a), leg_a),
        (range(n_a, n_total), leg_b),
    ]

    # Each active slot stores [j, shares, entry_adj_px, peak_adj_px, trade_dict]
    slots: list[list[Any] | None] = [None] * n_total
    cash = float(init_cash)
    nav_hist = np.full(T, float(init_cash), dtype=np.float64)
    cash_hist = np.full(T, float(init_cash), dtype=np.float64)
    active_cnt_hist = np.zeros(T, dtype=int)
    mmf_daily = MMF_ANN / 252.0
    trade_count = 0
    total_fees = 0.0

    trades: list[dict[str, Any]] = []
    rebalance_map: dict[str, dict[str, Any]] = {}

    def buy_cost(v: float) -> float:
        return max(5.0, v * 0.00025) + v * slip

    def sell_cost(v: float) -> float:
        return max(5.0, v * 0.00025) + v * (0.0005 + slip)

    def can_sell(ti: int, j: int) -> bool:
        r = ret[ti, j]
        if np.isnan(raw_c[ti, j]) or raw_c[ti, j] <= 0:
            return False
        if not np.isnan(r) and r <= -0.095:
            return False
        return bool(trad[ti, j])

    def record_rebal_event(date_str: str, action: dict[str, Any], target_slots: int) -> None:
        ev = rebalance_map.get(date_str)
        if ev is None:
            ev = {
                "date": date_str,
                "target_slots": target_slots,
                "actions": [],
            }
            rebalance_map[date_str] = ev
        ev["actions"].append(action)

    def close_slot(s: int, ti: int, reason: str, target_slots: int) -> None:
        nonlocal cash, trade_count, total_fees
        pos = slots[s]
        if pos is None:
            return
        j, sh, ep, pk, td = pos
        sell_px = float(raw_c[ti, j])
        v = sh * sell_px
        fee = sell_cost(v)
        cash += v - fee
        trade_count += 1
        total_fees += fee
        slots[s] = None

        d_str = str(dates[ti].date())
        buy_val = td["buy_shares"] * td["rec_buy_px"]
        total_t_fee = td["buy_fee"] + fee
        net_pnl = v - buy_val - total_t_fee
        net_ret = net_pnl / (buy_val + td["buy_fee"]) if (buy_val + td["buy_fee"]) > 0 else 0.0

        td["sell_date"] = d_str
        td["rec_sell_px"] = round(sell_px, 4)
        td["latest_px"] = round(sell_px, 4)
        td["shares"] = int(sh)
        td["sell_reason"] = reason
        td["sell_fee"] = round(fee, 2)
        td["total_fee"] = round(total_t_fee, 2)
        td["rec_ret"] = round(net_ret, 6)
        td["rec_pnl"] = round(net_pnl, 2)
        td["status"] = "closed"

        record_rebal_event(
            d_str,
            {
                "type": "SELL",
                "leg": td["leg"],
                "slot": s,
                "code": td["code"],
                "name": td["name"],
                "price": td["rec_sell_px"],
                "shares": int(sh),
                "reason": reason,
                "trade_id": td["trade_id"],
            },
            target_slots,
        )

    for i in range(start_i, end_i):
        if i > start_i:
            cash *= 1.0 + mmf_daily
            for pos in slots:
                if pos is not None:
                    j, sh, ep, pk, td = pos
                    pp, pn, ra = raw_c[i - 1, j], raw_c[i, j], ret[i, j]
                    if np.isfinite(pp) and pp > 0 and np.isfinite(pn) and pn > 0 and np.isfinite(ra):
                        ratio = (pp * (1.0 + ra)) / pn
                        if abs(ratio - 1.0) > 0.03:
                            new_sh = max(100, int(round(sh * ratio / 100.0)) * 100)
                            pos[1] = new_sh
                            td["shares"] = int(new_sh)
                            td["split_adjusted"] = True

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

        si = max(0, i - 1)
        is_chk = (i - start_i) % CHECK_EVERY == (check_offset % CHECK_EVERY)
        sold: set[int] = set()
        total_act_target = sum(min(cfg["n_slots"], int(cfg["slot_target_arr"][i])) for _, cfg in legs)

        # 1) 止盈止损 + 择时缩仓
        leg_active = []
        for s_rng, cfg in legs:
            s_list = list(s_rng)
            act = min(cfg["n_slots"], int(cfg["slot_target_arr"][i]))
            leg_active.append((s_list, cfg, act))

            sl, tp = cfg.get("stop_loss"), cfg.get("take_profit")
            if i > start_i and (sl is not None or tp is not None):
                for s in s_list:
                    pos = slots[s]
                    if pos is None:
                        continue
                    j, sh, ep, pk, td = pos
                    ap = adj_c[si, j]
                    if np.isfinite(ap) and ap > 0:
                        pnl = ap / ep - 1.0
                        if sl is not None and pnl <= sl and can_sell(i, j):
                            sold.add(j)
                            close_slot(s, i, f"止损({sl*100:.0f}%)", total_act_target)
                        elif tp is not None and pnl >= tp and can_sell(i, j):
                            sold.add(j)
                            close_slot(s, i, f"止盈(+{tp*100:.0f}%)", total_act_target)

            for s in s_list[act:]:
                pos = slots[s]
                if pos is not None and can_sell(i, pos[0]):
                    sold.add(pos[0])
                    close_slot(s, i, "P15择时清仓", total_act_target)

        # 2) 检查日缓冲淘汰 + 候选排序
        leg_ranked = []
        for s_list, cfg, act in leg_active:
            active_s = s_list[:act]
            has_empty = any(slots[s] is None for s in active_s)
            ranked = np.array([], dtype=int)
            if act > 0 and (is_chk or has_empty):
                mc, sc = mcap[si], cfg["score_mat"][si]
                val = val_base[si] & np.isfinite(sc)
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
                        keep = set(int(x) for x in ranked[: cfg["hold_buffer"]])
                        if is_chk:
                            for s in active_s:
                                pos = slots[s]
                                if pos is not None and pos[0] not in keep and can_sell(i, pos[0]):
                                    sold.add(pos[0])
                                    close_slot(s, i, f"跌出前{cfg['hold_buffer']}淘汰", total_act_target)
            leg_ranked.append((active_s, cfg, ranked))

        # 3) 统一补仓（均分总权益/4，跨腿去重）
        total_need = sum(sum(1 for s in active_s if slots[s] is None) for active_s, _, _ in leg_ranked)
        if total_need > 0 and cash > 1500.0:
            en = cur_eq(i)
            held = {p[0] for p in slots if p is not None} | sold
            rem_need = total_need
            d_str = str(dates[i].date())
            for active_s, cfg, ranked in leg_ranked:
                need = [s for s in active_s if slots[s] is None]
                if not need or len(ranked) == 0:
                    continue
                cands = [
                    int(j)
                    for j in ranked[:40]
                    if int(j) not in held
                    and trad[i, j]
                    and np.isfinite(raw_c[i, j])
                    and (MIN_PRICE <= raw_c[i, j] <= MAX_PRICE)
                    and (np.isnan(ret[i, j]) or ret[i, j] < 0.095)
                ]
                it = iter(cands)
                for s in need:
                    bud = min(en / n_total, cash / max(1, rem_need))
                    for j in it:
                        px = float(raw_c[i, j])
                        msh = int((bud * 0.992) // (px * 100.0)) * 100
                        if msh >= 100:
                            v = msh * px
                            fee = buy_cost(v)
                            if v + fee <= cash:
                                cash -= v + fee
                                trade_count += 1
                                total_fees += fee
                                ap = float(adj_c[i, j]) if np.isfinite(adj_c[i, j]) and adj_c[i, j] > 0 else px
                                code = codes[j]
                                name = names.get(code, "")
                                tid = f"{cfg['leg']}|{d_str}|{code}|s{s}"
                                tp_px = round(px * (1.0 + cfg["take_profit"]), 4) if cfg["take_profit"] is not None else None
                                sl_px = round(px * (1.0 + cfg["stop_loss"]), 4) if cfg["stop_loss"] is not None else None
                                td = {
                                    "trade_id": tid,
                                    "leg": cfg["leg"],
                                    "slot": s,
                                    "code": code,
                                    "name": name,
                                    "buy_date": d_str,
                                    "rec_buy_px": round(px, 4),
                                    "buy_shares": int(msh),
                                    "shares": int(msh),
                                    "sell_date": None,
                                    "rec_sell_px": None,
                                    "latest_px": round(px, 4),
                                    "sell_reason": "持仓中",
                                    "tp_px": tp_px,
                                    "sl_px": sl_px,
                                    "buy_fee": round(fee, 2),
                                    "sell_fee": 0.0,
                                    "total_fee": round(fee, 2),
                                    "rec_ret": 0.0,
                                    "rec_pnl": -round(fee, 2),
                                    "status": "holding",
                                    "split_adjusted": False,
                                }
                                trades.append(td)
                                slots[s] = [j, msh, ap, ap, td]
                                held.add(j)
                                record_rebal_event(
                                    d_str,
                                    {
                                        "type": "BUY",
                                        "leg": cfg["leg"],
                                        "slot": s,
                                        "code": code,
                                        "name": name,
                                        "price": td["rec_buy_px"],
                                        "shares": int(msh),
                                        "reason": f"{cfg['leg']} 选股开仓",
                                        "trade_id": tid,
                                    },
                                    total_act_target,
                                )
                                break
                    rem_need -= 1

        nav_hist[i] = cur_eq(i)
        cash_hist[i] = cash
        active_cnt_hist[i] = sum(1 for p in slots if p is not None)

    last_idx = end_i - 1
    last_date_str = str(dates[last_idx].date())

    # Update mark-to-market for still-open positions
    current_holdings: list[dict[str, Any]] = []
    for s, pos in enumerate(slots):
        if pos is None:
            continue
        j, sh, ep, pk, td = pos
        px = float(raw_c_ff[last_idx, j]) if clean_val else float(raw_c[last_idx, j])
        if not np.isfinite(px) or px <= 0:
            px = td["rec_buy_px"]
        buy_val = td["buy_shares"] * td["rec_buy_px"]
        cur_val = sh * px
        unreal_pnl = cur_val - buy_val - td["buy_fee"]
        unreal_ret = unreal_pnl / (buy_val + td["buy_fee"]) if (buy_val + td["buy_fee"]) > 0 else 0.0
        td["latest_px"] = round(px, 4)
        td["rec_ret"] = round(unreal_ret, 6)
        td["rec_pnl"] = round(unreal_pnl, 2)

        ap = float(adj_c[last_idx, j]) if np.isfinite(adj_c[last_idx, j]) and adj_c[last_idx, j] > 0 else px
        adj_pnl = ap / ep - 1.0
        current_holdings.append(
            {
                "trade_id": td["trade_id"],
                "leg": td["leg"],
                "slot": s,
                "code": td["code"],
                "name": td["name"],
                "buy_date": td["buy_date"],
                "rec_buy_px": td["rec_buy_px"],
                "latest_px": td["latest_px"],
                "shares": int(sh),
                "market_value": round(cur_val, 2),
                "tp_px": td["tp_px"],
                "sl_px": td["sl_px"],
                "adj_pnl_pct": round(float(adj_pnl), 4),
                "rec_ret": td["rec_ret"],
                "rec_pnl": td["rec_pnl"],
            }
        )

    ns = pd.Series(nav_hist[start_i:end_i], index=dates[start_i:end_i])
    ret_s = ns.pct_change().fillna(0.0)
    perf = _perf_stats(ret_s)

    closed_trades = [t for t in trades if t["status"] == "closed"]
    win_cnt = sum(1 for t in closed_trades if t["rec_pnl"] > 0)
    years_len = max(len(ns) / 252.0, 1e-6)

    micro_sub = ctx["micro_px"].iloc[start_i:end_i]
    micro_base = float(micro_sub.iloc[0]) if len(micro_sub) and micro_sub.iloc[0] > 0 else 1.0
    nav_base = float(ns.iloc[0]) if len(ns) and ns.iloc[0] > 0 else float(init_cash)

    # Downsample equity curve only if ultra-long (>1200 points) for lightweight frontend transfer, or keep all if reasonable
    eq_indices = list(range(start_i, end_i))
    if len(eq_indices) > 1200:
        step = max(1, len(eq_indices) // 900)
        eq_indices = eq_indices[::step]
        if eq_indices[-1] != end_i - 1:
            eq_indices.append(end_i - 1)

    equity_curve = [
        {
            "date": str(dates[k].date()),
            "nav": round(float(nav_hist[k]), 2),
            "nav_norm": round(float(nav_hist[k] / nav_base), 4),
            "micro_norm": round(float(ctx["micro_px"].iloc[k] / micro_base), 4),
            "cash": round(float(cash_hist[k]), 2),
            "holdings_cnt": int(active_cnt_hist[k]),
            "target_slots": int(ctx["p15_total"][k]),
        }
        for k in eq_indices
    ]

    rebalance_dates = sorted(rebalance_map.values(), key=lambda x: x["date"], reverse=True)
    for ev in rebalance_dates:
        ev["buy_count"] = sum(1 for a in ev["actions"] if a["type"] == "BUY")
        ev["sell_count"] = sum(1 for a in ev["actions"] if a["type"] == "SELL")

    # Latest P15 regime info (at last_idx and preview for next trading day using last_idx close)
    micro_series = ctx["micro_px"].iloc[: end_i]
    ma15_latest = float(micro_series.rolling(15).mean().iloc[-1]) if len(micro_series) >= 15 else float(micro_series.iloc[-1])
    px_latest = float(micro_series.iloc[-1])
    r5_latest = float(px_latest / micro_series.iloc[-6] - 1.0) if len(micro_series) >= 6 else 0.0
    prev_state_on = bool(ctx["p15_total"][last_idx] > 0)
    next_is_panic = bool(ctx["panic_arr"][last_idx]) or (r5_latest <= -0.06)
    if prev_state_on and (px_latest < ma15_latest * (1.0 - 0.012) or r5_latest <= -0.06):
        next_on = False
    elif (not prev_state_on) and (not next_is_panic) and (px_latest > ma15_latest * (1.0 + 0.012)) and r5_latest >= 0.0:
        next_on = True
    else:
        next_on = prev_state_on

    last_rebal_date = rebalance_dates[0]["date"] if rebalance_dates else None
    days_since_chk = (last_idx - start_i) % CHECK_EVERY
    next_chk_in_days = (check_offset - days_since_chk) % CHECK_EVERY
    if next_chk_in_days == 0:
        next_chk_in_days = CHECK_EVERY

    summary = {
        **perf,
        "init_cash": round(float(init_cash), 2),
        "final_equity": round(float(nav_hist[last_idx]), 2),
        "cash": round(float(cash), 2),
        "holdings_mv": round(float(nav_hist[last_idx] - cash), 2),
        "total_pnl": round(float(nav_hist[last_idx] - init_cash), 2),
        "total_fees": round(float(total_fees), 2),
        "trade_count": int(trade_count),
        "trades_yr": round(trade_count / years_len, 1),
        "positions_count": len(trades),
        "closed_count": len(closed_trades),
        "holding_count": len(current_holdings),
        "win_rate": round(win_cnt / len(closed_trades), 4) if closed_trades else None,
        "rebalance_count": len(rebalance_dates),
        "last_rebalance_date": last_rebal_date,
        "start_date": str(dates[start_i].date()),
        "end_date": last_date_str,
    }

    next_day_plan = _build_next_day_plan(
        ctx=ctx,
        last_idx=last_idx,
        start_i=start_i,
        check_offset=check_offset,
        slip=slip,
        legs=legs,
        slots=slots,
        cash=cash,
        nav_last=float(nav_hist[last_idx]),
        next_on=next_on,
    )

    return {
        "strategy": STRATEGY_META,
        "params": {
            "start_date": str(dates[start_i].date()),
            "end_date": last_date_str,
            "capital": float(init_cash),
            "slip": float(slip),
            "check_offset": int(check_offset),
        },
        "summary": summary,
        "regime": {
            "asof": last_date_str,
            "active_on_last_day": prev_state_on,
            "next_day_signal": "全仓(2 TS10 + 2 LV_TP)" if next_on else "空仓避险(货基)",
            "next_day_target_slots": 4 if next_on else 0,
            "micro_px": round(px_latest, 4),
            "micro_ma15": round(ma15_latest, 4),
            "micro_r5_pct": round(r5_latest * 100.0, 2),
            "next_check_in_days": int(next_chk_in_days),
        },
        "next_day_plan": next_day_plan,
        "latest_candidates": {
            "TS10": _top_candidates(ctx, last_idx, leg_a, top_k=8),
            "LV_TP": _top_candidates(ctx, last_idx, leg_b, top_k=8),
        },
        "current_holdings": current_holdings,
        "rebalance_dates": rebalance_dates,
        "trades": list(reversed(trades)),
        "equity_curve": equity_curve,
        "_ret_series": ret_s,
    }


def run_strategy(market_data: Any, params: dict[str, Any] | None = None) -> dict[str, Any]:
    """Unified public entry point called by the backend API and CLI."""
    p = dict(STRATEGY_META["default_params"])
    if params:
        p.update({k: v for k, v in params.items() if v is not None and v != ""})

    sd = str(p["start_date"])
    ed = str(p["end_date"])
    cap = float(p["capital"])
    sl = float(p["slip"])
    off = int(p["check_offset"])
    mtime = getattr(market_data, "mtime", None)

    ctx = _prepare_context(market_data)
    cache_key = (mtime, sd, ed, cap, sl, off)
    if mtime is not None:
        with _SIM_LOCK:
            cached = _SIM_CACHE.get(cache_key)
            if cached is not None:
                return {
                    **cached,
                    "trades": [dict(t) for t in cached["trades"]],
                    "current_holdings": [dict(h) for h in cached["current_holdings"]],
                }

    res = simulate_ts10_lv_tp(
        ctx,
        start_date=sd,
        end_date=ed,
        init_cash=cap,
        slip=sl,
        check_offset=off,
        clean_val=True,
    )
    res.pop("_ret_series", None)
    if mtime is not None:
        with _SIM_LOCK:
            if len(_SIM_CACHE) >= _SIM_CACHE_MAX:
                _SIM_CACHE.pop(next(iter(_SIM_CACHE)))
            _SIM_CACHE[cache_key] = res
            return {
                **res,
                "trades": [dict(t) for t in res["trades"]],
                "current_holdings": [dict(h) for h in res["current_holdings"]],
            }
    return res


def prewarm(market_data: Any) -> None:
    """Precompute factor context and common range presets in background at startup."""
    for sd in ("2026-01-01", "2022-01-01", COMMON_START):
        run_strategy(market_data, {**STRATEGY_META["default_params"], "start_date": sd})
