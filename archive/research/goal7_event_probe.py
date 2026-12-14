# SUPERSEDED: raw close mixed with qfq high/low -> invalid. Use goal7_event_probe2.py.
#!/usr/bin/env python3
"""Goal-7 probe: event-driven families under long-only A-share constraints.

Exploratory, vectorized event study:
  1) limit-up continuation (first board vs multi-board)
  2) limit-down reversal
  3) overnight gap / intraday reversal
Prints forward-return profiles, no portfolio yet.
"""
from __future__ import annotations
import sys, time
from pathlib import Path
import numpy as np, pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

def load():
    d = pd.read_pickle(ROOT / "data" / "pivots_2020_clean.pkl")
    return d

def main():
    t0 = time.time()
    d = load()
    c, o, h, l = d["close"], d["open"], d["high"], d["low"]
    rc = d["raw_close"]
    amt = d["amount"]; mcap = d["mktcap"]
    dates = c.index
    cols = c.columns
    print("loaded", c.shape, dates[0].date(), dates[-1].date(), f"{time.time()-t0:.0f}s")

    raw_ret = rc.pct_change(fill_method=None)
    # limit threshold by board / date
    is_star = np.array([str(x).startswith("688") for x in cols])
    is_gem = np.array([str(x).startswith("30") for x in cols])
    gem20 = np.asarray(dates >= pd.Timestamp("2020-08-24"))[:, None]
    thr = np.where(is_star[None, :] | (gem20 & is_gem[None, :]), 0.195, 0.095)
    hit_up = (raw_ret.to_numpy() >= thr - 0.004)
    hit_dn = (raw_ret.to_numpy() <= -thr + 0.004)
    up_touch = hit_up & (rc.to_numpy() >= h.to_numpy() * 0.999)
    dn_touch = hit_dn & (rc.to_numpy() <= l.to_numpy() * 1.001)
    up_touch = pd.DataFrame(up_touch, index=dates, columns=cols)
    dn_touch = pd.DataFrame(dn_touch, index=dates, columns=cols)
    # first board: today up, yesterday not up
    first_up = up_touch & ~up_touch.shift(1).fillna(False).astype(bool)
    first_dn = dn_touch & ~dn_touch.shift(1).fillna(False).astype(bool)

    # forward returns from t+1 open
    def fwd(h_days, entry="open"):
        # entry at t+1 open, exit at t+1+h_days close
        ent = o.shift(-1)
        ex = c.shift(-(1 + h_days))
        return (ex / ent - 1).to_numpy()

    for label, mask in [("ALL_UP", up_touch), ("FIRST_UP", first_up),
                        ("ALL_DN", dn_touch), ("FIRST_DN", first_dn)]:
        print("\n===", label, "events:", int(mask.to_numpy().sum()))
        if mask.to_numpy().sum() == 0:
            continue
        for hd in (0, 1, 2, 4, 9):
            fr = fwd(hd)
            x = fr[mask.to_numpy()]
            x = x[np.isfinite(x)]
            if len(x) == 0: continue
            print(f"  hold {hd}d: n={len(x):7d} mean={x.mean()*100:6.2f}% med={np.median(x)*100:6.2f}% "
                  f"win={np.mean(x>0)*100:5.1f}% p10={np.percentile(x,10)*100:6.2f}% p90={np.percentile(x,90)*100:6.2f}%")

    # next-day gap after limit-up
    gap = (o.shift(-1) / c - 1).to_numpy()
    for label, mask in [("ALL_UP", up_touch), ("FIRST_UP", first_up)]:
        x = gap[mask.to_numpy()]; x = x[np.isfinite(x)]
        print(f"{label} next-open gap: mean={x.mean()*100:.2f}% med={np.median(x)*100:.2f}% p10={np.percentile(x,10)*100:.2f}%")

    # yearly event counts and next-2d mean
    fr2 = fwd(1)
    yr = dates.year
    print("\n=== FIRST_UP by year: count / 2d mean ===")
    for y in range(2011, 2027):
        m = first_up.to_numpy() & (yr[:, None] == y)
        x = fr2[m]; x = x[np.isfinite(x)]
        if len(x)==0: continue
        print(f"{y}: n={len(x):6d} mean={x.mean()*100:6.2f}% med={np.median(x)*100:6.2f}% win={np.mean(x>0)*100:4.1f}%")

if __name__ == "__main__":
    main()
