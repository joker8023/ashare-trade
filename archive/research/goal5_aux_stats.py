#!/usr/bin/env python3
"""Compute the auxiliary stats used in GOAL5_5_STRATEGIES.md:
subperiods, EW portfolio, leverage including hedge futures, sensitivity, latest state.
"""
from __future__ import annotations
import sys, json, copy
from pathlib import Path
import numpy as np, pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from research.f1_lab import Data, stats
from research.step1_factor_scan import DESIGN_END
from research.step3_regime_and_hedge import build_causal_market_signals
from research.goal5_final import (prepare_etfs, build_rp_ca, make_one, build_sleeves,
                                  SPECS, CACHE, ETF_START)
from research.goal5_sleeves import build_equity_overlays

OUT = ROOT / "results" / "goal5_aux_stats_20261209.json"


def rolling_3y(s: pd.Series, win: int = 756, step: int = 21):
    rows = []
    for i in range(0, max(1, len(s) - win + 1), step):
        x = s.iloc[i:i + win]
        eq = (1 + x).cumprod()
        ann = eq.iloc[-1] ** (252 / win) - 1
        mdd = float((eq / eq.cummax() - 1).min())
        rows.append((ann, mdd))
    if not rows:
        return {}
    a = np.array(rows)
    return {
        "n_windows": int(len(a)),
        "ann_median": float(np.median(a[:, 0])),
        "ann_p10": float(np.percentile(a[:, 0], 10)),
        "mdd_median": float(np.median(a[:, 1])),
        "mdd_p10": float(np.percentile(a[:, 1], 10)),
        "pass_pct": float(((a[:, 0] > 0.40) & (a[:, 1] > -0.20)).mean()),
    }


def main():
    D = Data()
    mkt = build_causal_market_signals(D)
    assets = pd.read_pickle(ROOT / "data/research_assets.pkl")
    adj, cash = prepare_etfs(assets["etfs"])
    P = pd.read_pickle(CACHE)
    eqs = dict(P["eq"])
    idx = eqs["F0_0212"].index
    eqs["BLEND_60F0_40R20"] = (0.60 * eqs["F0_0212"] + 0.40 * eqs["F0_R20_buf35"].reindex(idx).fillna(0.0)).reindex(idx)
    eqs["BLEND_70F0_30C2"] = (0.70 * eqs["F0_0212"] + 0.30 * eqs["C2_hl_tstd"].reindex(idx).fillna(0.0)).reindex(idx)
    eqs["BLEND_70B_30C5"] = (0.70 * eqs["EQ_B"] + 0.30 * eqs["EQ_C5"].reindex(idx).fillna(0.0)).reindex(idx)
    ca, cag = {}, {}
    for vt in (0.18, 0.22, 0.25):
        k = f"GLOB{int(vt*100)}"
        r, w = build_rp_ca(adj, D.dates, target_vol=vt, cost=0.0003, cash_ret=cash)
        ca[k] = r
        cag[k] = w.abs().sum(axis=1)

    out = {"specs": {}, "sensitivity": {}, "latest": {}}
    daily = {}
    for spec in SPECS:
        s, log, dg = make_one(D, mkt, eqs[spec["eq"]], ca[spec["ca"]], spec)
        daily[spec["key"]] = s
        ov = build_equity_overlays(D, mkt, eqs[spec["eq"]], stock_cost=0.008)
        g = ov["g_guard"]
        tot = (g + ov["ps_dual"].abs() + ov["pl_80"].abs() + log["extra_short_im"].abs()
               + spec["w"] * log["m_ca"] * cag[spec["ca"]].reindex(g.index).fillna(0))
        periods = {
            "2014_2017": ("2014-01-02", "2017-12-31"),
            "2018_2020": ("2018-01-01", "2020-12-31"),
            "2021_2023h1": ("2021-01-01", DESIGN_END),
            "2023h2_2026": ("2023-07-01", "2026-12-09"),
        }
        sub = {k: stats(s.loc[a:b]) for k, (a, b) in periods.items()}
        eq = (1 + s.loc[ETF_START:]).cumprod()
        dd = eq / eq.cummax() - 1
        trough = dd.idxmin()
        peak = eq.loc[:trough].idxmax()
        out["specs"][spec["key"]] = {
            "subperiods": sub,
            "rolling_3y": rolling_3y(s.loc[ETF_START:]),
            "full": stats(s.loc[ETF_START:]),
            "oos": stats(s.loc["2023-07-01":]),
            "maxdd_dates": [str(peak.date()), str(trough.date())],
            "leverage": {
                "mean": float(tot.mean()), "p95": float(tot.quantile(0.95)), "max": float(tot.max()),
                "stock_mean": float(g.mean()), "ca_mean": float((spec["w"] * log["m_ca"] * cag[spec["ca"]].reindex(g.index).fillna(0)).mean()),
                "im_mean": float(ov["ps_dual"].abs().mean()), "if_mean": float(ov["pl_80"].abs().mean()),
            },
        }
        out["latest"][spec["key"]] = {
            "date": str(s.index[-1].date()),
            "stock_gross": round(float(ov["g_guard"].iloc[-1]), 3),
            "im": round(float(ov["ps_dual"].iloc[-1]), 3),
            "if": round(float(ov["pl_80"].iloc[-1]), 3),
            "m_ca": round(float(log["m_ca"].iloc[-1]), 3),
            "extra_short": round(float(log["extra_short_im"].iloc[-1]), 3),
        }
        sens = []
        for lab, mutate in [
            ("w-0.2", lambda x: x.update({"w": round(x["w"] - 0.2, 2)})),
            ("w+0.2", lambda x: x.update({"w": round(x["w"] + 0.2, 2)})),
            ("vt-0.01", lambda x: x.update({"vt": round(x["vt"] - 0.01, 2)})),
            ("vt+0.01", lambda x: x.update({"vt": round(x["vt"] + 0.01, 2)})),
        ]:
            sp = copy.deepcopy(spec)
            mutate(sp)
            ss, _, _ = make_one(D, mkt, eqs[sp["eq"]], ca[sp["ca"]], sp)
            st = stats(ss.loc[ETF_START:])
            sens.append({"case": lab, "ann": st["ann"], "mdd": st["mdd"], "sharpe": st["sharpe"]})
        out["sensitivity"][spec["key"]] = sens
        print(spec["key"], "done", flush=True)

    df = pd.DataFrame(daily).loc[ETF_START:]
    ew = df.mean(axis=1)
    out["ew_portfolio"] = stats(ew)
    out["correlation"] = df.corr().round(4).to_dict()
    out["asof"] = str(D.dates.max().date())
    OUT.write_text(json.dumps(out, indent=2, default=float))
    print("saved", OUT)
    print("EW", {k: round(out["ew_portfolio"][k], 4) for k in ("ann", "mdd", "sharpe", "calmar")})
    for k, v in out["specs"].items():
        lev = v["leverage"]
        print(k, "lev mean/p95/max", round(lev["mean"], 2), round(lev["p95"], 2), round(lev["max"], 2),
              "| sub", {p: (round(v["subperiods"][p]["ann"], 3), round(v["subperiods"][p]["mdd"], 3)) for p in v["subperiods"]},
              "| dd", v["maxdd_dates"])


if __name__ == "__main__":
    main()
