#!/usr/bin/env python3
"""
Goal-5 FINAL: five verified >40% annual / <20% max-drawdown strategies.

All five share one causal risk shell:
  A-share microcap alpha (T+1, limit/suspension blocked, ST excluded, 0.5% one-way)
  + 000852 futures dual-beta hedge + 000300 large-cap style rotation (LROT80, 0.8% timing)
  + cross-asset risk-parity trend overlay (Gold/Nasdaq/SP500/5Y bond, 0.03% cost)
  + causal 20d vol-target + drawdown brake implemented only on futures/ETF overlay.

They differ in the stock-selection engine:
  S1 CORE     : 4-sleeve blend (amihud60 + illiq_hl/turn_std + R20 buffer)
  S2 AMIHUD   : pure amihud_60 microcap
  S3 CORE-FAST: 0.6*F0_0212 + 0.4*F0_R20_buf35 (faster rebalance + buffer)
  S4 CORE-ILLIQ: 0.7*F0_0212 + 0.3*C2 (illiq_hl/turn_std)
  S5 CORE-REV : 0.7*EQ_B + 0.3*EQ_C5 (liquidity + in-vol reversal + pv corr)

Data corrections (found by independent verifiers):
  - 511880's 13 distribution days are treated as total return 0 (cash total ~2.53%/yr),
    not as negative price returns that inflate the CA excess return.
  - 513100 (2022-01-14) and 513500 (2022-03-30) share splits are back-adjusted.
  - IM 000852 futures only launched 2022-07-22; the pre-2022 short hedge is simulated.

Outputs:
  results/goal5_final_<asof>.json
  results/goal5_final_daily_<asof>.csv
  results/GOAL5_5_STRATEGIES.md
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

from research.f1_lab import Data, ma_scale, stats, slice_stats, survivorship_stress
from research.step1_factor_scan import build_all_factors, cs_rank, DESIGN_END
from research.step2_alpha_architecture import load_industry_dict, run_buffered_cohorts
from research.step3_regime_and_hedge import build_causal_market_signals
from research.step4_breakthrough_search import eval_multi_index_hedge
from research.f1_v3_hedge_guard import spread_dd_gross, spread_ret_gross
from research.goal5_sleeves import build_equity_overlays, ETF_START

CACHE = ROOT / "results" / "_cache" / "goal5_sleeves.pkl"
ASOF_FALLBACK = "2026-12-09"

# ---------------------------------------------------------------------------
# Causal cross-asset RP trend, with configurable cost.
# ---------------------------------------------------------------------------
def prepare_etfs(etfs: dict):
    """Split-adjust ETF prices and reconstruct the money-market total return.

    - 513100 2022-01-14 and 513500 2022-03-30 are share splits (~5:1 / 2:1), not -80%/-49% losses.
      Back-adjust pre-split prices so the split-day return is 0 and MA signals stay continuous.
    - 511880 is a money-market ETF: its price drops ~2-3% on 13 distribution days.  The
      distribution is cash, so the total return on those days is ~0, not the negative price return.
    """
    adj = {}
    for s, p in etfs.items():
        q = p.copy()
        r = q.pct_change()
        for dt in r[r < -0.20].index:
            ratio = float(q.loc[dt] / q.shift(1).loc[dt])
            q.loc[:dt - pd.Timedelta(days=1)] = q.loc[:dt - pd.Timedelta(days=1)] * ratio
        adj[s] = q
    cash = etfs["sh511880"]
    r_cash = cash.pct_change()
    r_cash[r_cash < -0.005] = 0.0
    return adj, r_cash


def build_rp_ca(etfs: dict, dates: pd.DatetimeIndex, target_vol: float = 0.18, cost: float = 0.0003,
                glob_only: bool = True, cash_ret: pd.Series | None = None):
    syms = ["sh518880", "sh513100", "sh513500", "sh511010", "sh510880"]
    px = pd.DataFrame({s: etfs[s].reindex(dates).ffill() for s in syms})
    ret = px.pct_change().fillna(0.0)
    if cash_ret is None:
        r_cash = etfs["sh511880"].reindex(dates).ffill().pct_change().fillna(0.0)
    else:
        r_cash = cash_ret.reindex(dates).fillna(0.0)
    ex_ret = ret.sub(r_cash, axis=0)
    sigs = [(px > px.rolling(w).mean()).astype(float) for w in (10, 20, 60, 120)]
    trend = (sum(sigs) / 4.0).shift(1).fillna(0.0)
    rv = (0.5 * ret.rolling(20).std() + 0.5 * ret.rolling(60).std()) * np.sqrt(252)
    rv = rv.shift(1).clip(lower=0.015).fillna(0.15)
    raw_w = trend.div(rv) * (target_vol / len(syms))
    for s in syms:
        cap = 4.0 if s == "sh511010" else 1.2
        raw_w[s] = raw_w[s].clip(0.0, cap)
    w_5d = raw_w.iloc[::5].reindex(dates).ffill().fillna(0.0)
    if glob_only:
        gs = ["sh518880", "sh513100", "sh513500", "sh511010"]
        w = w_5d[gs] * (len(syms) / len(gs))
    else:
        w = w_5d
    gross = (w * ex_ret[w.columns]).sum(axis=1)
    turn = w.diff().abs().sum(axis=1).fillna(0.0)
    return gross - turn * cost, w


# ---------------------------------------------------------------------------
# Causal vol-target + DD brake (same as champion), with weekly check and
# extra margin financing stress.
# ---------------------------------------------------------------------------
def apply_overlay(eq_ret: pd.Series, ca_ret: pd.Series, idx_ret: pd.Series,
                  vol_target: float = 0.18, dd_trig: float = -0.09, dd_rec: float = -0.03,
                  dd_cut: float = 0.45, step_days: int = 1, extra_margin_rate: float = 0.0):
    base = eq_ret + ca_ret
    rv20 = (base.rolling(20, min_periods=10).std() * np.sqrt(252)).shift(1).fillna(vol_target)
    vals_eq = eq_ret.to_numpy(dtype=np.float64)
    vals_ca = ca_ret.to_numpy(dtype=np.float64)
    vals_ir = idx_ret.reindex(eq_ret.index).fillna(0.0).to_numpy(dtype=np.float64)
    rv_arr = rv20.to_numpy(dtype=np.float64)
    eq = peak = 1.0
    state = 1.0
    prev_m = 1.0
    prev_h = 0.0
    m_cur = 1.0
    h_cur = 0.0
    out = np.empty(len(vals_eq))
    logs = []
    for i in range(len(vals_eq)):
        if i % step_days == 0:
            v_sc = min(1.3, max(0.35, vol_target / max(rv_arr[i], 0.05)))
            m_cur = v_sc * state
            h_cur = 0.0
            if state < 1.0:
                h_cur = 0.40
            elif rv_arr[i] > vol_target * 1.25:
                h_cur = min(0.40, (rv_arr[i] - vol_target) / vol_target * 0.4)
        cost_ca = abs(m_cur - prev_m) * 0.0003
        cost_im = abs(h_cur - prev_h) * 0.0002 + h_cur * (0.05 / 252.0)
        fin_drag = m_cur * (extra_margin_rate / 252.0)
        prev_m, prev_h = m_cur, h_cur
        r_day = vals_eq[i] + m_cur * vals_ca[i] - h_cur * vals_ir[i] - cost_ca - cost_im - fin_drag
        out[i] = r_day
        logs.append((m_cur, h_cur))
        eq *= (1.0 + r_day)
        if eq > peak:
            peak = eq
        dd = eq / peak - 1.0
        if state >= 1.0 and dd <= dd_trig:
            state = dd_cut
        elif state < 1.0 and dd >= dd_rec:
            state = 1.0
    return pd.Series(out, index=eq_ret.index), pd.DataFrame(logs, index=eq_ret.index, columns=["m_ca", "extra_short_im"])


# ---------------------------------------------------------------------------
# Sleeve builders
# ---------------------------------------------------------------------------
def build_sleeves(D, facs, ind_map, cost_stock: float = 0.005):
    g_nomax = facs["nomax_40"].rank(axis=1, pct=True) >= 0.20
    r_ami60 = cs_rank(facs["amihud_60"])
    r_ami5 = cs_rank(facs["amihud_5"])
    r_hl20 = cs_rank(facs["illiq_hl_20"])
    r_tstd = cs_rank(facs["turn_std_20"])
    r_inrev = cs_rank(facs["in_vol_w_rev_20"])
    r_pv60 = cs_rank(facs["pv_corr_60"])
    r_idio = cs_rank(facs["idio_vol_60"])
    c2 = 0.60 * r_hl20 + 0.40 * r_tstd
    c5 = 0.35 * r_ami60 + 0.25 * r_tstd + 0.20 * r_inrev + 0.20 * r_pv60
    c7 = 0.40 * r_ami5 + 0.30 * r_tstd + 0.30 * r_inrev
    c8 = 0.40 * r_tstd + 0.30 * r_idio + 0.30 * r_pv60

    def rb(fdf, offs, n, kh, reb, size, icap=None):
        r, _ = run_buffered_cohorts(D, offsets=offs, fac_df=fdf, gate_mask_df=g_nomax, n=n, k_hold=kh,
                                    rebal=reb, size=size, cost=cost_stock, star_cap=5, ind_cap=icap,
                                    ind_map=ind_map, st_filter=True, tradable=True, end_date=None)
        return r

    f0_0110 = rb(facs["amihud_60"], (0, 20, 40), 15, 15, 60, (0.01, 0.10))
    f0_0212 = rb(facs["amihud_60"], (0, 20, 40), 15, 15, 60, (0.02, 0.12))
    c2 = rb(c2, (0, 20, 40), 15, 15, 60, (0.02, 0.12), 3)
    r20 = rb(facs["amihud_60"], (0, 7, 14), 15, 35, 20, (0.02, 0.12), 3)
    c1 = rb(0.60 * r_ami60 + 0.40 * r_tstd, (0, 20, 40), 15, 15, 60, (0.02, 0.12), 3)
    c5 = rb(c5, (0, 20, 40), 15, 15, 60, (0.02, 0.12), 3)
    c7 = rb(c7, (0, 20, 40), 15, 15, 60, (0.02, 0.12), 3)
    c8 = rb(c8, (0, 20, 40), 15, 15, 60, (0.02, 0.12), 3)
    idx = f0_0212.index
    eq_b = (0.35 * f0_0110 + 0.25 * f0_0212 + 0.25 * c2 + 0.15 * r20).reindex(idx)
    eq_c5 = (0.55 * f0_0212 + 0.45 * c5).reindex(idx)
    out = {
        "F0_0212": f0_0212,
        "C1_ami60_tstd": c1,
        "F0_R20_buf35": r20,
        "C2_hl_tstd": c2,
        "EQ_B": eq_b,
        "EQ_MULTI": (0.30 * f0_0110 + 0.25 * c2 + 0.25 * c7 + 0.20 * c8).reindex(idx),
        "EQ_C5": eq_c5,
        "BLEND_60F0_40R20": (0.60 * f0_0212 + 0.40 * r20.reindex(idx).fillna(0.0)).reindex(idx),
        "BLEND_70F0_30C2": (0.70 * f0_0212 + 0.30 * c2.reindex(idx).fillna(0.0)).reindex(idx),
        "BLEND_70B_30C5": (0.70 * eq_b + 0.30 * eq_c5.reindex(idx).fillna(0.0)).reindex(idx),
    }
    return out


SPECS = [
    dict(key="S1_CORE_PORTABLE", eq="EQ_B", ca="GLOB22", w=1.4, vt=0.17, trig=-0.09, rec=-0.03, cut=0.45,
         title="S1 核心四腿便携阿尔法",
         idea="amihud60 + illiq_hl/turn_std + R20 buffer 四腿等风险，叠加 000852 对冲、000300 风格轮动与全球趋势。"),
    dict(key="S2_PURE_AMIHUD", eq="F0_0212", ca="GLOB22", w=1.4, vt=0.16, trig=-0.09, rec=-0.03, cut=0.45,
         title="S2 纯 Amihud 非流动性",
         idea="只买最不流动的 2%~12% 市值微盘，40 日妖股剔除；全球趋势 1.4x，用更低波动目标压回撤。"),
    dict(key="S3_CORE_FAST", eq="BLEND_60F0_40R20", ca="GLOB22", w=1.4, vt=0.18, trig=-0.07, rec=-0.03, cut=0.35,
         title="S3 核心 + 快换仓缓冲",
         idea="60% 纯 Amihud + 40% R20 缓冲换仓（k_hold=35），用更快换仓捕捉反转，同时保留核心流动性暴露。"),
    dict(key="S4_CORE_ILLIQ", eq="BLEND_70F0_30C2", ca="GLOB18", w=1.2, vt=0.17, trig=-0.09, rec=-0.03, cut=0.45,
         title="S4 核心 + 日内非流动性",
         idea="70% 纯 Amihud + 30% (illiq_hl_20/turn_std_20)，用日内振幅非流动性降低单一日频成交额因子的噪声。"),
    dict(key="S5_CORE_REVERSAL", eq="BLEND_70B_30C5", ca="GLOB22", w=1.2, vt=0.18, trig=-0.09, rec=-0.03, cut=0.45,
         title="S5 核心 + 放量反转",
         idea="70% 四腿核心 + 30% (amihud+turn_std+invol_rev+pv_corr)，在流动性溢价上叠加放量反转与量价背离。"),
]


def make_one(D, mkt, eq_ret, ca_ret, spec, stock_cost=0.008, extra_margin=0.0, step_days=1, r_large=None):
    ov = build_equity_overlays(D, mkt, eq_ret, stock_cost=stock_cost, r_large=r_large)
    lrot = ov["LROT80"]
    ir = ov["ir"]
    cw = spec["w"] * ca_ret.reindex(lrot.index).fillna(0.0)
    s, log = apply_overlay(lrot, cw, ir, vol_target=spec["vt"], dd_trig=spec["trig"],
                           dd_rec=spec["rec"], dd_cut=spec["cut"], step_days=step_days,
                           extra_margin_rate=extra_margin)
    diag = {
        "g_mean": float(ov["g_guard"].mean()), "g_max": float(ov["g_guard"].max()),
        "im_mean": float(ov["ps_dual"].mean()), "im_min": float(ov["ps_dual"].min()),
        "if_mean": float(ov["pl_80"].mean()), "if_max": float(ov["pl_80"].max()),
        "m_ca_mean": float(log["m_ca"].mean()), "m_ca_max": float(log["m_ca"].max()),
        "extra_short_mean": float(log["extra_short_im"].mean()),
    }
    return s, log, diag


def pack(name, s, asof):
    periods = {
        "full": (ETF_START, asof),
        "design": (ETF_START, DESIGN_END),
        "oos_2307": ("2023-07-01", asof),
        "p14_17": (ETF_START, "2017-12-31"),
        "p18_23": ("2018-01-01", DESIGN_END),
        "p20_26": ("2020-01-01", asof),
        "p22_26": ("2022-01-01", asof),
    }
    out = {"name": name}
    for k, (a, b) in periods.items():
        out[k] = slice_stats(s, a, b)
    yr = []
    for y in range(2014, 2027):
        x = s[s.index.year == y]
        if len(x) < 10:
            continue
        eq = (1.0 + x).cumprod()
        yr.append({"year": y, "ret": float(eq.iloc[-1] - 1.0), "mdd": float((eq / eq.cummax() - 1.0).min())})
    out["yearly"] = yr
    tr = []
    for lab, nd in [("1m", 21), ("3m", 63), ("6m", 126), ("1y", 252), ("2y", 504), ("3y", 756)]:
        x = s.iloc[-nd:] if len(s) >= nd else s
        eq = (1.0 + x).cumprod()
        st = stats(x)
        tr.append({"window": lab, "ret": float(eq.iloc[-1] - 1.0), "ann": st["ann"], "mdd": st["mdd"], "sharpe": st["sharpe"]})
    out["trailing"] = tr
    return out


def main():
    t0 = time.time()
    D = Data()
    asof = str(D.dates.max().date()) if str(D.dates.max().date()) else ASOF_FALLBACK
    assets = pd.read_pickle(ROOT / "data/research_assets.pkl")
    adj_etfs, cash_ret = prepare_etfs(assets["etfs"])
    ind_map = load_industry_dict()
    facs = build_all_factors(D)
    mkt = build_causal_market_signals(D)
    idx300 = assets["indices"]["000300"].pct_change()

    # Base sleeves: cache if available, otherwise rebuild.
    if CACHE.exists():
        P = pd.read_pickle(CACHE)
        eqs = dict(P["eq"])
        _idx = eqs["F0_0212"].index
        eqs["BLEND_60F0_40R20"] = (0.60 * eqs["F0_0212"] + 0.40 * eqs["F0_R20_buf35"].reindex(_idx).fillna(0.0)).reindex(_idx)
        eqs["BLEND_70F0_30C2"] = (0.70 * eqs["F0_0212"] + 0.30 * eqs["C2_hl_tstd"].reindex(_idx).fillna(0.0)).reindex(_idx)
        eqs["BLEND_70B_30C5"] = (0.70 * eqs["EQ_B"] + 0.30 * eqs["EQ_C5"].reindex(_idx).fillna(0.0)).reindex(_idx)
    else:
        eqs = build_sleeves(D, facs, ind_map, cost_stock=0.005)
    # Always rebuild CA from split-adjusted prices + money-market total return.
    ca = {}
    for vt in (0.18, 0.22, 0.25):
        ca[f"GLOB{int(vt * 100)}"], _ = build_rp_ca(adj_etfs, D.dates, target_vol=vt, cost=0.0003, cash_ret=cash_ret)

    base = {}
    diags = {}
    for spec in SPECS:
        s, log, dg = make_one(D, mkt, eqs[spec["eq"]], ca[spec["ca"]], spec, stock_cost=0.008)
        base[spec["key"]] = s
        diags[spec["key"]] = dg
        rep = pack(spec["title"], s, asof)
        f, de, o = rep["full"], rep["design"], rep["oos_2307"]
        print(f"{spec['key']:20s} | Full {f['ann']*100:5.1f}%/{f['mdd']*100:5.1f}% Sh{f['sharpe']:4.2f} C{f['calmar']:4.2f} | "
              f"Design {de['ann']*100:5.1f}%/{de['mdd']*100:5.1f}% | OOS {o['ann']*100:5.1f}%/{o['mdd']*100:5.1f}%", flush=True)

    # Correlation matrix
    corr = pd.DataFrame(base).corr()

    # Stress tests
    print("\n== stress tests ==", flush=True)
    # cost stress: rebuild sleeves at 1.0% stock cost + 1.0% timing + 0.05% CA cost + 2.5% financing
    eqs_stress = build_sleeves(D, facs, ind_map, cost_stock=0.010)
    ca_stress = {}
    for vt in (0.18, 0.22, 0.25):
        ca_stress[f"GLOB{int(vt * 100)}"], _ = build_rp_ca(adj_etfs, D.dates, target_vol=vt, cost=0.0005, cash_ret=cash_ret)
    stress_cost = {}
    for spec in SPECS:
        s, _, _ = make_one(D, mkt, eqs_stress[spec["eq"]], ca_stress[spec["ca"]], spec,
                           stock_cost=0.010, extra_margin=0.025)
        stress_cost[spec["key"]] = s
        st = stats(s.loc[ETF_START:])
        print(f"  COST {spec['key']:20s} Full {st['ann']*100:5.1f}%/{st['mdd']*100:5.1f}% Sh{st['sharpe']:4.2f}", flush=True)

    stress_weekly = {}
    for spec in SPECS:
        s, _, _ = make_one(D, mkt, eqs[spec["eq"]], ca[spec["ca"]], spec, stock_cost=0.008, step_days=5)
        stress_weekly[spec["key"]] = s
        st = stats(s.loc[ETF_START:])
        print(f"  WK5  {spec['key']:20s} Full {st['ann']*100:5.1f}%/{st['mdd']*100:5.1f}% Sh{st['sharpe']:4.2f}", flush=True)

    stress_real300 = {}
    for spec in SPECS:
        s, _, _ = make_one(D, mkt, eqs[spec["eq"]], ca[spec["ca"]], spec, stock_cost=0.008, r_large=idx300)
        stress_real300[spec["key"]] = s
        st = stats(s.loc[ETF_START:])
        print(f"  R300 {spec['key']:20s} Full {st['ann']*100:5.1f}%/{st['mdd']*100:5.1f}% Sh{st['sharpe']:4.2f}", flush=True)

    stress_delist = {}
    for spec in SPECS:
        s = base[spec["key"]]
        d3 = survivorship_stress(s, n_slots=45, annual_delist_prob=0.03, delist_loss=-0.60)
        d5 = survivorship_stress(s, n_slots=45, annual_delist_prob=0.05, delist_loss=-0.60)
        stress_delist[spec["key"]] = {"delist3": d3, "delist5": d5}
        print(f"  DEL3 {spec['key']:20s} {d3['ann_median']*100:5.1f}%/{d3['mdd_median']*100:5.1f}% | "
              f"DEL5 {d5['ann_median']*100:5.1f}%/{d5['mdd_median']*100:5.1f}%", flush=True)

    reports = {spec["key"]: pack(spec["title"], base[spec["key"]], asof) for spec in SPECS}
    stress = {}
    for spec in SPECS:
        k = spec["key"]
        stress[k] = {
            "cost_1pct_fin25": stats(stress_cost[k].loc[ETF_START:]),
            "weekly_overlay": stats(stress_weekly[k].loc[ETF_START:]),
            "real_000300": stats(stress_real300[k].loc[ETF_START:]),
            "delist": stress_delist[k],
        }

    payload = {
        "asof": asof,
        "specs": SPECS,
        "reports": reports,
        "diagnostics": diags,
        "correlation": corr.round(4).to_dict(),
        "stress": stress,
        "notes": [
            "All signals use t-1 information; stock execution is T+1 with limit-up/down and suspension blocking.",
            "Stock sleeve cost 0.5% one-way; timing gross changes 0.8%; futures 0.02%; short IM basis 5%/yr; short IF basis 1.5%/yr; CA ETF/futures 0.03%.",
            "Portable alpha: stock book + w x cross-asset overlay; overlay is futures/ETF margin, not stock leverage. Total notional is much higher than 1x; see results/goal5_aux_stats_*.json.",
            "CA data fixes: 511880 distribution days (13) treated as total return 0; 513100 (2022-01-14) and 513500 (2022-03-30) share splits back-adjusted.",
            "IM 000852 futures launched 2022-07-22; the pre-2022 short hedge is simulated with index returns, not an actual tradable futures contract.",
            "Survivorship bias is NOT corrected in the base data; delist3/delist5 are Monte Carlo stresses, not true historical delisting.",
        ],
    }
    outj = ROOT / "results" / f"goal5_final_{asof.replace('-', '')}.json"
    outj.write_text(json.dumps(payload, indent=2, default=float))

    daily = pd.DataFrame(base)
    outcsv = ROOT / "results" / f"goal5_final_daily_{asof.replace('-', '')}.csv"
    daily.to_csv(outcsv)
    print(f"\nSaved {outj}\nSaved {outcsv}\n{time.time()-t0:.1f}s")


if __name__ == "__main__":
    main()
