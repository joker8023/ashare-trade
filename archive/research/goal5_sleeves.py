#!/usr/bin/env python3
"""
Goal-5 Strategy Lab: build reusable sleeve return streams.
Caches to results/_cache/goal5_sleeves.pkl for fast combination search.
"""
from __future__ import annotations

import sys, time, json
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from research.f1_lab import Data, ma_scale, stats, slice_stats
from research.step1_factor_scan import build_all_factors, cs_rank, DESIGN_END, COMMON_START
from research.step2_alpha_architecture import load_industry_dict, run_buffered_cohorts
from research.step3_regime_and_hedge import build_causal_market_signals
from research.step4_breakthrough_search import eval_multi_index_hedge
from research.f1_v3_hedge_guard import spread_dd_gross, spread_ret_gross
from research.goal_r5_sharpe2_optimization import build_rp_cross_asset_excess, apply_overlay_vol_dd_control

ETF_START = "2014-01-02"
CACHE = ROOT / "results" / "_cache" / "goal5_sleeves.pkl"


def build_equity_sleeves(D, facs, ind_map):
    g_nomax = facs["nomax_40"].rank(axis=1, pct=True) >= 0.20
    r_ami60 = cs_rank(facs["amihud_60"])
    r_ami20 = cs_rank(facs["amihud_20"])
    r_ami5 = cs_rank(facs["amihud_5"])
    r_hl20 = cs_rank(facs["illiq_hl_20"])
    r_tstd = cs_rank(facs["turn_std_20"])
    r_inrev = cs_rank(facs["in_vol_w_rev_20"])
    r_pv60 = cs_rank(facs["pv_corr_60"])
    r_ovin = cs_rank(facs["ov_in_diff_20"])
    r_idio = cs_rank(facs["idio_vol_60"])
    r_lowvol = cs_rank(facs["lowvol_20"])
    r_amt = cs_rank(facs["amt_level_20"])
    r_rev5 = cs_rank(facs["rev_5"])
    r_nomax = cs_rank(facs["nomax_40"])

    # composites (weights all pre-specified from prior factor research, no full-sample tuning)
    comps = {
        "C2_hl_tstd": 0.60 * r_hl20 + 0.40 * r_tstd,
        "C5_liq_tstd_inrev_pv": 0.35 * r_ami60 + 0.25 * r_tstd + 0.20 * r_inrev + 0.20 * r_pv60,
        "C7_ami5_tstd_inrev": 0.40 * r_ami5 + 0.30 * r_tstd + 0.30 * r_inrev,
        "C8_tstd_idio_pv": 0.40 * r_tstd + 0.30 * r_idio + 0.30 * r_pv60,
        "M3_ami_lt_lv_ovin": 0.30 * r_ami60 + 0.25 * r_tstd + 0.25 * r_lowvol + 0.20 * r_ovin,
        "F6_ami_inrev": 0.70 * r_ami60 + 0.30 * r_inrev,
        "C1_ami60_tstd": 0.60 * r_ami60 + 0.40 * r_tstd,
    }

    out = {}
    # core F0 family
    out["F0_0110"], _ = run_buffered_cohorts(D, offsets=(0, 20, 40), fac_df=facs["amihud_60"], gate_mask_df=g_nomax,
        n=15, k_hold=15, rebal=60, size=(0.01, 0.10), cost=0.005, star_cap=5, st_filter=True, tradable=True, end_date=None)
    out["F0_0212"], _ = run_buffered_cohorts(D, offsets=(0, 20, 40), fac_df=facs["amihud_60"], gate_mask_df=g_nomax,
        n=15, k_hold=15, rebal=60, size=(0.02, 0.12), cost=0.005, star_cap=5, st_filter=True, tradable=True, end_date=None)
    out["F0_R20_buf35"], _ = run_buffered_cohorts(D, offsets=(0, 7, 14), fac_df=facs["amihud_60"], gate_mask_df=g_nomax,
        n=15, k_hold=35, rebal=20, size=(0.02, 0.12), cost=0.005, star_cap=5, ind_cap=3, ind_map=ind_map,
        st_filter=True, tradable=True, end_date=None)

    for nm, fdf in comps.items():
        out[nm], _ = run_buffered_cohorts(D, offsets=(0, 20, 40), fac_df=fdf, gate_mask_df=g_nomax,
            n=15, k_hold=15, rebal=60, size=(0.02, 0.12), cost=0.005, star_cap=5, ind_cap=3, ind_map=ind_map,
            st_filter=True, tradable=True, end_date=None)
    # C2 needs ind cap per prior champion config
    out["C2_hl_tstd"], _ = run_buffered_cohorts(D, offsets=(0, 20, 40), fac_df=comps["C2_hl_tstd"],
        gate_mask_df=g_nomax, n=15, k_hold=15, rebal=60, size=(0.02, 0.12), cost=0.005, star_cap=5,
        ind_cap=3, ind_map=ind_map, st_filter=True, tradable=True, end_date=None)

    idx = out["F0_0110"].index
    out["EQ_B"] = (0.35 * out["F0_0110"] + 0.25 * out["F0_0212"] + 0.25 * out["C2_hl_tstd"] + 0.15 * out["F0_R20_buf35"]).reindex(idx)
    out["EQ_MULTI"] = (0.30 * out["F0_0110"] + 0.25 * out["C2_hl_tstd"] + 0.25 * out["C7_ami5_tstd_inrev"] + 0.20 * out["C8_tstd_idio_pv"]).reindex(idx)
    out["EQ_C5"] = (0.55 * out["F0_0212"] + 0.45 * out["C5_liq_tstd_inrev_pv"]).reindex(idx)
    out["EQ_M3"] = (0.60 * out["F0_0212"] + 0.40 * out["M3_ami_lt_lv_ovin"]).reindex(idx)
    return out


def build_equity_overlays(D, mkt, eq, stock_cost: float = 0.008, r_large: pd.Series | None = None):
    """Given equity return series, build hedged / net-beta variants."""
    idx = eq.index
    ir = D.idx_ret.reindex(idx).fillna(0.0)
    rl = (mkt["r_large"] if r_large is None else r_large).reindex(idx).fillna(0.0)
    mkt_d = mkt.reindex(idx)
    smb = mkt_d["smb_ratio"]
    smb_slow = (smb > smb.rolling(60).mean()).shift(1).fillna(True)
    eq_l = (1.0 + rl).cumprod()
    l_gt20 = (eq_l > eq_l.rolling(20).mean()).shift(1).fillna(False)
    l_gt60 = (eq_l > eq_l.rolling(60).mean()).shift(1).fillna(False)

    s15_0 = ma_scale(eq, D.idx, ma=15, cut=0.0, hyst=0.020)
    sp_dd8 = spread_dd_gross(eq, ir, trigger=-0.08, recover=-0.03, cut=0.40)
    sp_ret5 = spread_ret_gross(eq, ir, win=5, trigger=-0.04, recover=0.0, cut=0.30)
    g = np.minimum(sp_dd8, sp_ret5)
    net = pd.Series(0.0, index=idx)
    bull = (s15_0 > 0.5) & (mkt_d["idx_gt_ma60"] | smb_slow)
    net[bull] = 1.0
    net[(s15_0 > 0.5) & (~bull)] = 0.25
    ps = np.minimum(net, g) - g
    pl = pd.Series(np.where((~smb_slow) & l_gt20 & l_gt60, 0.80, 0.0), index=idx)
    out = {
        "LROT80": eval_multi_index_hedge(eq, ir, rl, g, ps, pl, stock_cost=stock_cost),
        "DUAL": eval_multi_index_hedge(eq, ir, rl, g, ps, pd.Series(0.0, index=idx), stock_cost=stock_cost),
        "NEUT": eval_multi_index_hedge(eq, ir, rl, g, -g, pd.Series(0.0, index=idx), stock_cost=stock_cost),
        "RAW": eq,
        "g_guard": g,
        "ps_dual": ps,
        "pl_80": pl,
        "ir": ir,
        "rl": rl,
    }
    return out


def cta_commodity(futs: dict, dates: pd.DatetimeIndex, lookbacks=(20, 60, 120), vol_target=0.18,
                  cost=0.0003, rebal=5, gross_cap=2.0):
    """Diversified time-series momentum CTA on 14 commodity continuous contracts.
    Signal: average sign of past returns over lookbacks (t-1); inverse-vol weights; vol target.
    """
    syms = list(futs.keys())
    px = pd.DataFrame({s: futs[s]["close"].reindex(dates).ffill() for s in syms})
    ret = px.pct_change().fillna(0.0)
    sig = sum(np.sign(px / px.shift(w) - 1.0).fillna(0.0) for w in lookbacks) / len(lookbacks)
    sig = sig.shift(1).fillna(0.0)
    rv = (ret.rolling(20).std() * np.sqrt(252)).shift(1).clip(lower=0.05).fillna(0.20)
    # inverse vol weight per asset, then scale portfolio to vol target
    raw = sig / rv
    # normalize cross-sectional gross so that sum|w| = 1, then scale to target vol
    gross = raw.abs().sum(axis=1).replace(0, np.nan)
    w = raw.div(gross, axis=0).fillna(0.0) * vol_target / 0.10  # each unit has ~10% vol after inv-vol
    w = w.clip(-gross_cap, gross_cap)
    # cap total gross
    tw = w.abs().sum(axis=1)
    w = w.div(tw.where(tw > gross_cap, gross_cap), axis=0).fillna(0.0)
    w = w.mul(tw.clip(upper=gross_cap).where(tw > 0, 0.0), axis=0)
    # rebalance every `rebal` days
    w = w.iloc[::rebal].reindex(dates).ffill().fillna(0.0)
    gross_ex = (w * ret).sum(axis=1)
    turn = w.diff().abs().sum(axis=1).fillna(0.0)
    net = gross_ex - turn * cost
    return net, w


def build_cross_asset(assets, D):
    # LEGACY: this uses the original price-return cash leg and unadjusted ETF splits.
    # goal5_final.py always rebuilds CA with prepare_etfs() (511880 total return +
    # 513100/513500 split adjustment); use that for reported results.
    ca_all_18, ca_glob_18 = build_rp_cross_asset_excess(assets["etfs"], D.dates, target_vol=0.18)
    _, ca_glob_14 = build_rp_cross_asset_excess(assets["etfs"], D.dates, target_vol=0.14)
    ca_all_14, _ = build_rp_cross_asset_excess(assets["etfs"], D.dates, target_vol=0.14)
    return {"GLOB18": ca_glob_18, "GLOB14": ca_glob_14, "ALL18": ca_all_18, "ALL14": ca_all_14}


def main():
    t0 = time.time()
    D = Data()
    asof = str(D.dates.max().date())
    assets = pd.read_pickle(ROOT / "data/research_assets.pkl")
    ind_map = load_industry_dict()
    facs = build_all_factors(D)
    mkt = build_causal_market_signals(D)

    print("== equity sleeves ==", flush=True)
    eq = build_equity_sleeves(D, facs, ind_map)
    print("== overlays ==", flush=True)
    ov = {}
    for nm in ["EQ_B", "EQ_MULTI", "EQ_C5", "EQ_M3"]:
        ov[nm] = build_equity_overlays(D, mkt, eq[nm])
    ca = build_cross_asset(assets, D)
    print("== CTA ==", flush=True)
    cta_specs = {
        "CTA18": dict(lookbacks=(20, 60, 120), vol_target=0.18),
        "CTA22": dict(lookbacks=(20, 60, 120), vol_target=0.22),
        "CTA14": dict(lookbacks=(20, 60, 120), vol_target=0.14),
        "CTA_FAST18": dict(lookbacks=(10, 20, 60), vol_target=0.18),
        "CTA_SLOW18": dict(lookbacks=(60, 120, 250), vol_target=0.18),
    }
    cta = {}
    for nm, kw in cta_specs.items():
        r, w = cta_commodity(assets["futs"], D.dates, **kw)
        cta[nm] = r
        st = stats(r.loc[ETF_START:])
        print(nm, {k: round(st[k], 4) for k in ("ann", "mdd", "sharpe", "calmar", "vol")}, flush=True)

    payload = {"asof": asof, "eq": eq, "ov": ov, "ca": ca, "cta": cta}
    CACHE.parent.mkdir(parents=True, exist_ok=True)
    pd.to_pickle(payload, CACHE)
    print("saved", CACHE, f"{time.time()-t0:.1f}s")

    # quick design stats table
    print("\n== design-set sleeve stats (2014-01-02..2023-06-30) ==")
    for nm, s in list(eq.items()) + list(ca.items()) + list(cta.items()):
        st = stats(s.loc[ETF_START:DESIGN_END])
        print(f"{nm:22s} ann={st['ann']*100:6.1f}% mdd={st['mdd']*100:7.1f}% sh={st['sharpe']:5.2f} cal={st['calmar']:5.2f}")


if __name__ == "__main__":
    main()
