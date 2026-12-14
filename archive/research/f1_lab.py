"""
F1 研究实验室：可复用回测 + 风控 overlay + 多相位 cohort
=========================================================
- 选股：amihud_60 high，N 只，R 日换仓，size 分位，adv20 过滤
- 市值：默认用当日 mktcap（raw_close × outstanding_share），可选 static（旧口径）
- 成本：股票单边 cost；择时成本单独按 |Δ仓位| × timing_cost 扣除
- overlay：MA / 滞回 MA / 波动率目标 / 回撤刹车 / 静态仓位
- cohort：多个换仓相位等权组合，降低单相位噪声
"""
import os
import sys
from pathlib import Path

import numpy as np
import pandas as pd

BASE = Path(__file__).resolve().parents[1]
os.chdir(BASE)
sys.path.insert(0, str(BASE))

import engine as E
import risk_control as R

CACHE = BASE / "results" / "_cache"


class Data:
    def __init__(self):
        p = E.piv()
        self.p = p
        self.c = p["close"]
        self.mktcap = p["mktcap"]
        self.amount = p["amount"]
        self.adv20 = self.amount.rolling(20, min_periods=10).mean()
        self.seasoned = self.c.shift(250).notna()
        self.dates = self.c.index
        self.ret = self.c.pct_change(fill_method=None)
        self.st = self.ret.abs().rolling(250, min_periods=120).max() <= 0.055
        f = CACHE / "fac_amihud60_lab.pkl"
        if f.exists() and f.stat().st_mtime >= (BASE / "data" / "pivots_2020_clean.pkl").stat().st_mtime:
            self.fac = pd.read_pickle(f)
        else:
            self.fac = E.FACTORS["amihud_60"](p)
            self.fac.to_pickle(f)
        self.idx = R._index_series("000852")
        self.idx_ret = (
            self.idx.reindex(self.dates.union(self.idx.index))
            .ffill()
            .pct_change()
            .reindex(self.dates)
            .fillna(0.0)
        )
        # Precompute daily price-limit threshold (0.195 for 20% boards, 0.095 for 10% boards)
        cols = self.c.columns
        is_star = np.array([str(x).startswith("688") for x in cols])
        is_gem = np.array([str(x).startswith("30") for x in cols])
        gem_20 = np.asarray(self.dates >= pd.Timestamp("2020-08-24"))[:, None]
        is_20 = np.broadcast_to(is_star[None, :], self.c.shape) | (gem_20 & is_gem[None, :])
        self.lim = pd.DataFrame(
            np.where(is_20, 0.195, 0.095), index=self.dates, columns=cols
        )


def board_of(code):
    code = str(code)
    if code.startswith("688"):
        return "STAR"
    if code.startswith("30"):
        return "GEM"
    return "MAIN"


def _board_norm_scores(fac_row: pd.Series, lim_row: pd.Series, codes) -> pd.Series:
    """Rank-normalize factor within 20%-limit vs 10%-limit stocks on the signal date."""
    s = fac_row.loc[codes]
    is_20 = lim_row.loc[codes] > 0.15
    out = pd.Series(np.nan, index=s.index)
    for mask in (is_20, ~is_20):
        sub = s[mask]
        if len(sub) >= 5:
            out.loc[sub.index] = sub.rank(pct=True)
        elif len(sub) > 0:
            out.loc[sub.index] = 0.5
    return out


def _select_picks(data: Data, t, n: int, size=(0.02, 0.15), min_adv=5e6,
                  board_cap=None, star_cap=None, cap_mode="daily",
                  st_filter=False, board_norm=False):
    c, mktcap = data.c, data.mktcap
    valid = (data.seasoned.loc[t] & (data.adv20.loc[t] > min_adv)
             & c.loc[t].notna() & data.fac.loc[t].notna())
    if st_filter:
        valid &= (~data.st.loc[t]).fillna(False)
    cp = (c.loc[t] * data.p["shares"]) if cap_mode == "static" else mktcap.loc[t]
    lo, hi = cp.quantile(size[0]), cp.quantile(size[1])
    valid &= ((cp >= lo) & (cp <= hi)).fillna(False)
    pool = valid[valid].index
    if len(pool) < n:
        return []
    scores = (
        _board_norm_scores(data.fac.loc[t], data.lim.loc[t], pool)
        if board_norm else data.fac.loc[t, pool]
    )
    ranked = scores.nlargest(min(len(pool), max(n * 8, 40)))
    picks, cnt = [], {}
    for code in ranked.index:
        b = board_of(code)
        if board_cap is not None and cnt.get(b, 0) >= board_cap:
            continue
        if star_cap is not None and b == "STAR" and cnt.get("STAR", 0) >= star_cap:
            continue
        picks.append(code)
        cnt[b] = cnt.get(b, 0) + 1
        if len(picks) == n:
            break
    return picks if len(picks) == n else []


def run(data: Data, n=4, rebal=60, size=(0.02, 0.15), cost=0.005, min_adv=5e6,
        board_cap=None, star_cap=None, offset=0, cap_mode="daily", weight="equal",
        stop=None, trail=None, st_filter=False, board_norm=False):
    c = data.c
    dates = data.dates
    rets, prev = [], set()
    for i in range(300 + offset, len(dates) - 1, rebal):
        t, t1 = dates[i], dates[i + 1]
        t2 = dates[min(i + 1 + rebal, len(dates) - 1)]
        picks = _select_picks(
            data, t, n, size=size, min_adv=min_adv,
            board_cap=board_cap, star_cap=star_cap, cap_mode=cap_mode,
            st_filter=st_filter, board_norm=board_norm,
        )
        if len(picks) < n:
            continue
        seg = c.loc[t1:t2, picks].ffill()
        if len(seg) < 2:
            continue
        norm = seg.div(seg.iloc[0])
        daily = norm.pct_change(fill_method=None).iloc[1:]
        if len(daily) == 0:
            continue
        if weight == "invvol":
            vol = c.pct_change(fill_method=None).rolling(20).std().loc[t, picks]
            if vol.notna().all() and (vol > 0).all():
                w = (1.0 / vol).astype(float)
                w = w / w.sum()
            else:
                w = pd.Series(1.0 / len(picks), index=picks)
        else:
            w = pd.Series(1.0 / len(picks), index=picks)

        if stop is not None or trail is not None:
            dead = pd.DataFrame(False, index=norm.index, columns=norm.columns)
            run_max = norm.cummax()
            for col in norm.columns:
                trig = pd.Series(False, index=norm.index)
                if stop is not None:
                    trig |= (norm[col] <= 1 - stop)
                if trail is not None:
                    trig |= (norm[col] <= run_max[col] * (1 - trail))
                trig = trig.fillna(False)
                if trig.any():
                    first = trig.idxmax()
                    dead.loc[first:, col] = True
            wd = (~dead).astype(float).shift(1).fillna(1.0)
            pr = (daily * wd * w).sum(axis=1) / (wd * w).sum(axis=1).replace(0, np.nan)
            pr = pr.dropna()
        elif weight == "invvol":
            # 买入持有：按初始权重组合归一化价格，再取收益（与 engine 的 mean(norm) 同口径）
            port = (norm * w).sum(axis=1)
            pr = port.pct_change(fill_method=None).dropna()
        else:
            # 与 engine.returns_series 完全一致：等权买入持有，不做每日再平衡
            pr = norm.mean(axis=1).pct_change(fill_method=None).dropna()

        cur = set(picks)
        to = 1.0 if not prev else len(cur - prev) / max(len(cur), 1)
        if len(pr):
            pr.iloc[0] -= to * 2 * cost
        prev = cur
        rets.append(pr)
    if not rets:
        return pd.Series(dtype=float)
    r = pd.concat(rets).sort_index()
    return r[~r.index.duplicated(keep="first")]


def run_cohorts(data: Data, offsets=(0, 20, 40), **kw):
    ss = []
    for off in offsets:
        r = run(data, offset=off, **kw)
        if len(r):
            ss.append(r.rename(off))
    if not ss:
        return pd.Series(dtype=float)
    df = pd.concat(ss, axis=1)
    # 从所有 cohort 都可用之日起等权；之后某个 cohort 结束则按现金 0 处理
    full = df.dropna(how="any")
    if len(full) == 0:
        return pd.Series(dtype=float)
    df = df.loc[full.index.min():]
    return df.fillna(0.0).mean(axis=1)


def run_realistic(data: Data, n=7, rebal=60, size=(0.02, 0.15), cost=0.005, min_adv=5e6,
                  board_cap=None, star_cap=None, offset=0, cap_mode="daily",
                  st_filter=True, board_norm=False, tradable=True):
    """Daily NAV & holdings simulator with suspension/limit-up/limit-down handling.

    Returns (ret_series, nav_series, stock_turn_series, diag_dict).
    """
    c_df = data.c
    ret_df = data.ret
    lim_df = data.lim
    dates = data.dates
    c_arr = c_df.to_numpy(dtype=np.float64)
    ret_arr = ret_df.to_numpy(dtype=np.float64)
    lim_arr = lim_df.to_numpy(dtype=np.float64)
    col_idx = {code: idx for idx, code in enumerate(c_df.columns)}

    start_sig = 300 + offset
    if start_sig + 1 >= len(dates):
        empty = pd.Series(dtype=float)
        return empty, empty, empty, {}

    sig_set = set(range(start_sig, len(dates) - 1, rebal))
    first_exec = start_sig + 1

    cash = 1.0
    shares = {}
    last_px = {}
    pending_target = {}

    nav_list = []
    turn_list = []
    idx_list = []
    diag = {"buy_blocked": 0, "sell_blocked": 0, "delayed_sells": 0, "rebals": 0}

    for d_idx in range(first_exec, len(dates)):
        d = dates[d_idx]
        # 1. Mark-to-market pre-trade
        mv = {}
        for code, sh in shares.items():
            j = col_idx[code]
            px = c_arr[d_idx, j]
            if np.isfinite(px):
                last_px[code] = float(px)
            mv[code] = sh * last_px[code]
        nav_pre = cash + sum(mv.values())
        traded_val = 0.0

        # 2. Rebalance execution if d_idx - 1 was signal day
        if (d_idx - 1) in sig_set:
            t = dates[d_idx - 1]
            picks = _select_picks(
                data, t, n, size=size, min_adv=min_adv,
                board_cap=board_cap, star_cap=star_cap, cap_mode=cap_mode,
                st_filter=st_filter, board_norm=board_norm,
            )
            if len(picks) == n:
                diag["rebals"] += 1
                target_mv = {code: nav_pre / n for code in picks}
                pending_target = {}

                # Pass A: Sells / trims
                for code in list(shares.keys()):
                    cur_mv = mv[code]
                    tgt = target_mv.get(code, 0.0)
                    if cur_mv <= tgt + 1e-12:
                        continue
                    j = col_idx[code]
                    px = c_arr[d_idx, j]
                    r_d = ret_arr[d_idx, j]
                    lim_d = lim_arr[d_idx, j]
                    can_sell = (not tradable) or (np.isfinite(px) and (not np.isfinite(r_d) or r_d > -lim_d))
                    if can_sell and np.isfinite(last_px[code]) and last_px[code] > 0:
                        sell_val = cur_mv - tgt
                        shares[code] -= sell_val / last_px[code]
                        if shares[code] <= 1e-12:
                            del shares[code]
                        cash += sell_val * (1.0 - cost)
                        traded_val += sell_val
                    else:
                        pending_target[code] = tgt
                        diag["sell_blocked"] += 1

                # Pass B: Buys / adds
                buy_orders = []
                for code in picks:
                    cur_mv = shares.get(code, 0.0) * last_px.get(code, 0.0) if code in shares else 0.0
                    need = target_mv[code] - cur_mv
                    if need <= 1e-12:
                        continue
                    j = col_idx[code]
                    px = c_arr[d_idx, j]
                    r_d = ret_arr[d_idx, j]
                    lim_d = lim_arr[d_idx, j]
                    can_buy = (np.isfinite(px) and px > 0) and (
                        (not tradable) or (not np.isfinite(r_d) or r_d < lim_d)
                    )
                    if can_buy:
                        buy_orders.append((code, need, float(px)))
                    else:
                        diag["buy_blocked"] += 1

                if buy_orders:
                    total_need = sum(x[1] for x in buy_orders)
                    max_notional = max(0.0, cash / (1.0 + cost))
                    fill_ratio = min(1.0, max_notional / total_need) if total_need > 0 else 0.0
                    for code, need, px in buy_orders:
                        buy_val = need * fill_ratio
                        if buy_val <= 1e-12:
                            continue
                        last_px[code] = px
                        shares[code] = shares.get(code, 0.0) + buy_val / px
                        cash -= buy_val * (1.0 + cost)
                        traded_val += buy_val

        # 3. Retry pending locked sells on subsequent days
        elif pending_target:
            for code in list(pending_target.keys()):
                if code not in shares:
                    del pending_target[code]
                    continue
                j = col_idx[code]
                px = c_arr[d_idx, j]
                r_d = ret_arr[d_idx, j]
                lim_d = lim_arr[d_idx, j]
                if np.isfinite(px) and (not np.isfinite(r_d) or r_d > -lim_d):
                    last_px[code] = float(px)
                    cur_mv = shares[code] * last_px[code]
                    tgt = pending_target[code]
                    if cur_mv > tgt + 1e-12:
                        sell_val = cur_mv - tgt
                        shares[code] -= sell_val / last_px[code]
                        if shares[code] <= 1e-12:
                            del shares[code]
                        cash += sell_val * (1.0 - cost)
                        traded_val += sell_val
                        diag["delayed_sells"] += 1
                    del pending_target[code]

        nav_post = cash + sum(shares[c] * last_px[c] for c in shares)
        nav_list.append(nav_post)
        turn_list.append(0.5 * traded_val / nav_pre if nav_pre > 0 else 0.0)
        idx_list.append(d)

    nav_s = pd.Series(nav_list, index=pd.DatetimeIndex(idx_list))
    turn_s = pd.Series(turn_list, index=nav_s.index)
    ret_s = nav_s.pct_change().iloc[1:]
    return ret_s, nav_s, turn_s, diag


def run_cohorts_realistic(data: Data, offsets=(0, 20, 40), **kw):
    """Independent equal-initial-capital sleeves across offsets (no daily cross-sleeve rebalancing).

    Returns (ret_series, stock_turn_series, combined_diag).
    """
    navs, turns = [], []
    diags = []
    for off in offsets:
        _, nav, trn, dg = run_realistic(data, offset=off, **kw)
        if len(nav):
            navs.append(nav.rename(off))
            turns.append(trn.rename(off))
            diags.append(dg)
    if not navs:
        empty = pd.Series(dtype=float)
        return empty, empty, {}
    nav_df = pd.concat(navs, axis=1)
    common = nav_df.dropna(how="any").index.min()
    nav_df = nav_df.loc[common:]
    # Normalize each sleeve to 1.0 at common_start so they start with equal 1/K capital
    nav_norm = nav_df.div(nav_df.iloc[0])
    port_nav = nav_norm.mean(axis=1)
    port_ret = port_nav.pct_change().iloc[1:]

    # Approximate portfolio-level one-way stock turnover weighted by sleeve weights
    w_df = nav_norm.div(nav_norm.sum(axis=1), axis=0)
    turn_df = pd.concat(turns, axis=1).reindex(port_ret.index).fillna(0.0)
    port_turn = (turn_df * w_df.reindex(port_ret.index)).sum(axis=1)

    agg_diag = {k: sum(d.get(k, 0) for d in diags) for k in ("buy_blocked", "sell_blocked", "delayed_sells", "rebals")}
    return port_ret, port_turn, agg_diag


def ma_scale(r, idx, ma=15, cut=0.2, hyst=0.0, check_freq=1):
    i = idx.reindex(r.index.union(idx.index)).ffill().reindex(r.index)
    m = i.rolling(ma).mean()
    if hyst <= 0 and check_freq <= 1:
        sig = (i > m).shift(1)
        return sig.map({True: 1.0, False: cut}).astype(float).fillna(1.0)
    prev_i, prev_m = i.shift(1), m.shift(1)
    state = 1.0
    out = []
    for j in range(len(r)):
        if check_freq <= 1 or (j % check_freq == 0):
            pi, pm = prev_i.iloc[j], prev_m.iloc[j]
            if pd.notna(pi) and pd.notna(pm):
                if state >= 1.0 and pi < pm * (1 - hyst):
                    state = cut
                elif state < 1.0 and pi > pm * (1 + hyst):
                    state = 1.0
        out.append(state)
    return pd.Series(out, index=r.index)


def vol_scale(r, target=0.25, window=20, floor=0.2):
    rv = r.rolling(window).std() * np.sqrt(252)
    s = (target / rv).clip(lower=floor, upper=1.0).shift(1).fillna(1.0)
    return s


def ma_scale_confirm(r, idx, ma=15, cut=0.2, down=1, up=1):
    """连续 down 日低于 MA 才降仓，连续 up 日高于 MA 才恢复。"""
    i = idx.reindex(r.index.union(idx.index)).ffill().reindex(r.index)
    m = i.rolling(ma).mean()
    pi, pm = i.shift(1), m.shift(1)
    state = 1.0
    below = above = 0
    out = []
    for j in range(len(r)):
        a, b = pi.iloc[j], pm.iloc[j]
        if pd.notna(a) and pd.notna(b):
            if a < b:
                below += 1
                above = 0
            elif a > b:
                above += 1
                below = 0
        if state >= 1.0 and below >= down:
            state = cut
        elif state < 1.0 and above >= up:
            state = 1.0
        out.append(state)
    return pd.Series(out, index=r.index)


def dd_scale(r, trigger=-0.15, recover=-0.08, cut=0.5):
    state = 1.0
    eq = peak = 1.0
    out = []
    for x in r.fillna(0.0):
        dd = eq / peak - 1
        if state >= 1.0 and dd <= trigger:
            state = cut
        elif state < 1.0 and dd >= recover:
            state = 1.0
        out.append(state)
        eq *= (1 + x * state)
        peak = max(peak, eq)
    return pd.Series(out, index=r.index)


def overlay(r, idx, kind="ma15", cut=0.2, ma=15, hyst=0.0,
            vol_target=None, vol_window=20, dd=None):
    if kind == "none":
        s = pd.Series(1.0, index=r.index)
    elif kind == "static":
        s = pd.Series(cut, index=r.index)
    else:
        s = ma_scale(r, idx, ma=ma, cut=cut, hyst=hyst)
    if vol_target is not None:
        s = np.minimum(s, vol_scale(r, target=vol_target, window=vol_window, floor=cut))
    if dd is not None:
        s = s * dd_scale(r * s, trigger=dd[0], recover=dd[1], cut=dd[2])
    return s


def stats(r):
    r = r.dropna()
    if len(r) < 2:
        return dict(ann=np.nan, mdd=np.nan, sharpe=np.nan, calmar=np.nan, vol=np.nan, n=len(r))
    eq = (1 + r).cumprod()
    yrs = len(r) / 252.0
    ann = eq.iloc[-1] ** (1 / yrs) - 1 if eq.iloc[-1] > 0 else np.nan
    mdd = (eq / eq.cummax() - 1).min()
    vol = r.std() * np.sqrt(252)
    sharpe = r.mean() * 252 / vol if vol > 0 else np.nan
    calmar = ann / abs(mdd) if mdd < 0 else np.nan
    return dict(ann=float(ann), mdd=float(mdd), sharpe=float(sharpe),
                calmar=float(calmar), vol=float(vol), n=int(len(r)))


def slice_stats(r, start=None, end=None):
    x = r
    if start is not None:
        x = x[x.index >= pd.Timestamp(start)]
    if end is not None:
        x = x[x.index <= pd.Timestamp(end)]
    if len(x) == 0:
        return stats(x)
    return stats(x)


def evaluate(r, scale, timing_cost=0.0, mode="cash", idx_ret=None, basis_ann=0.0):
    turn = scale.diff().abs().fillna(0.0)
    if mode == "hedge":
        if idx_ret is None:
            raise ValueError("idx_ret is required when mode='hedge'")
        ir = idx_ret.reindex(r.index).fillna(0.0)
        gross = r - (1.0 - scale) * ir
        net = gross - turn * timing_cost - (1.0 - scale) * (basis_ann / 252.0)
    else:
        gross = r * scale
        net = gross - turn * timing_cost
    return gross, net, turn


def survivorship_stress(r, n_slots=21, annual_delist_prob=0.03, delist_loss=-0.60,
                        n_sims=200, seed=42):
    """Monte Carlo stress test for missing delisted microcaps in survivoring universe.

    Each holding slot experiences an independent daily delisting hazard corresponding to
    `annual_delist_prob` (approx 252 trading days/yr), inflicting `delist_loss / n_slots`.
    """
    rng = np.random.default_rng(seed)
    p_day = 1.0 - (1.0 - annual_delist_prob) ** (1.0 / 252.0)
    vals = r.to_numpy(dtype=np.float64)
    anns, mdds, sharpes = [], [], []
    for _ in range(n_sims):
        hits = rng.binomial(n_slots, p_day, size=len(vals))
        shock = hits * (delist_loss / n_slots)
        stressed = pd.Series(vals + shock, index=r.index)
        st = stats(stressed)
        anns.append(st["ann"])
        mdds.append(st["mdd"])
        sharpes.append(st["sharpe"])
    return {
        "ann_median": float(np.median(anns)),
        "ann_p10": float(np.quantile(anns, 0.10)),
        "mdd_median": float(np.median(mdds)),
        "mdd_p10": float(np.quantile(mdds, 0.10)),
        "sharpe_median": float(np.median(sharpes)),
    }
