#!/usr/bin/env python3
"""Verify the Goal-7 long-only verdict.

Checks:
  1) GOAL-6: 588 long-only variants, 0 hits at 40/20 in full / post-2015 / OOS.
  2) Frontier: max ann under MDD > -20% is 9.4%.
  3) Breadth/panic grid: 0 full/post hits; only 2 OOS-only hits with full MDD < -49%.
  4) Event study: 5-day reversal is positive event-weighted but negative day-weighted.
"""
from __future__ import annotations
import sys, json
from pathlib import Path
import numpy as np, pandas as pd

ROOT = Path(__file__).resolve().parents[1]
RES = ROOT / "results"

def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  [{detail}]" if detail else ""))
    return cond

def main():
    ok = True
    # 1) GOAL-6
    g = pd.read_json(RES / "goal6_longonly_20261211.json")
    ok &= check("goal6 variants == 588", len(g) == 588, str(len(g)))
    for col in ("full", "post", "oos"):
        h = g[(g[col + "_ann"] > 0.40) & (g[col + "_mdd"] > -0.20)]
        ok &= check(f"goal6 {col} 40/20 hits == 0", len(h) == 0, str(len(h)))
    f20 = g[g.post_mdd > -0.20].sort_values("post_ann", ascending=False)
    best20 = f20.iloc[0]
    ok &= check("max post ann with MDD>-20% == 9.4%", abs(best20.post_ann - 0.094) < 0.002,
                f"{best20['name']} {best20.post_ann:.4f}")
    best = g.sort_values("post_calmar", ascending=False).iloc[0]
    ok &= check("best post Calmar ~1.02", abs(best.post_calmar - 1.015) < 0.02,
                f"{best['name']} {best.post_calmar:.3f}")

    # 2) breadth/panic
    b = pd.read_json(RES / "goal7_breadth_timing.json")
    for col in ("full", "post"):
        h = b[(b[col + "_ann"] > 0.40) & (b[col + "_mdd"] > -0.20)]
        ok &= check(f"breadth {col} 40/20 hits == 0", len(h) == 0, str(len(h)))
    ho = b[(b.oos_ann > 0.40) & (b.oos_mdd > -0.20)]
    ok &= check("breadth OOS-only hits == 2", len(ho) == 2, str(len(ho)))
    if len(ho):
        ok &= check("OOS-only hits have full MDD < -45%", (ho.full_mdd < -0.45).all(),
                    ", ".join(f"{r['name']}:{r.full_mdd:.3f}" for _, r in ho.iterrows()))

    # 3) event study: day-equal vs event-weighted
    d = pd.read_pickle(ROOT / "data" / "pivots_2020_clean.pkl")
    o, c = d["open"], d["close"]
    rc = d["raw_close"]; amt = d["amount"]; mcap = d["mktcap"]
    dates = c.index; cols = list(c.columns); n_s = len(cols); n_d = len(dates)
    r5 = (c / c.shift(5) - 1).to_numpy()
    adv20 = amt.rolling(20, min_periods=10).mean().to_numpy()
    mcap_a = mcap.to_numpy(); oa, ca = o.to_numpy(), c.to_numpy()
    seasoned = (~np.isnan(c.to_numpy())) & (~np.isnan(c.shift(250).to_numpy()))
    st = c.pct_change(fill_method=None).abs().rolling(250, min_periods=120).max().to_numpy() <= 0.055
    big5 = r5 <= -0.15
    prev5 = np.vstack([np.zeros((5, n_s), bool), big5[:-5]])
    fb = big5 & ~prev5
    base = seasoned & (adv20 > 1e7) & (~st) & np.isfinite(mcap_a)
    H = 5
    daily, allev = [], []
    for i in range(260, n_d - H - 2):
        codes = np.where(fb[i] & base[i])[0]
        if len(codes) == 0: continue
        okm = np.isfinite(oa[i + 1, codes]) & np.isfinite(ca[i + 1 + H, codes]) & (oa[i + 1, codes] > 0)
        codes = codes[okm]
        if len(codes) == 0: continue
        rr = ca[i + 1 + H, codes] / oa[i + 1, codes] - 1
        daily.append(rr.mean()); allev.extend(rr.tolist())
    ev = float(np.mean(allev)); day = float(np.mean(daily))
    print(f"       event-weighted 5d mean = {ev*100:.3f}%   day-equal mean = {day*100:.3f}%")
    ok &= check("event-weighted > 0", ev > 0)
    ok &= check("day-equal < 0 (not tradeable)", day < 0)

    print("\nRESULT:", "PASS" if ok else "FAIL")
    return 0 if ok else 1

if __name__ == "__main__":
    sys.exit(main())
