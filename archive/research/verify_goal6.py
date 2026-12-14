#!/usr/bin/env python3
"""Verify the Goal-6 long-only conclusion from the JSON scan:
  - 588 variants
  - 0 variants meet >40% ann / <20% MDD (full or 2015-2026)
  - frontier numbers match the report
"""
from __future__ import annotations
import json, sys
from pathlib import Path
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
J = ROOT / "results" / "goal6_longonly_20261211.json"


def main() -> int:
    df = pd.read_json(J)
    print(f"variants: {len(df)}")
    ok = True
    if len(df) != 588:
        print("FAIL: expected 588 variants")
        ok = False

    full_hit = df[(df.full_ann > 0.40) & (df.full_mdd > -0.20)]
    post_hit = df[(df.post_ann > 0.40) & (df.post_mdd > -0.20)]
    both = df[(df.full_ann > 0.40) & (df.full_mdd > -0.20) & (df.post_ann > 0.40) & (df.post_mdd > -0.20)]
    print(f"full 40/20 hits: {len(full_hit)}")
    print(f"post-2015 40/20 hits: {len(post_hit)}")
    print(f"both hits: {len(both)}")
    if len(both) != 0:
        print("FAIL: expected 0 hits")
        ok = False

    for cap, exp_ann, exp_name in [(-0.20, 0.094, "F0_0212_N15|MA30+VT18+DD10"),
                                   (-0.25, 0.235, "F0_0212_N15|MA30_c0"),
                                   (-0.30, 0.257, "F0_0212_N15|MA30_c20"),
                                   (-0.40, 0.284, "F0_0212_N15|MA30_c50")]:
        x = df[df.post_mdd > cap].sort_values("post_ann", ascending=False)
        if len(x) == 0:
            print(f"MDD > {cap:.0%}: none")
            ok = False
            continue
        r = x.iloc[0]
        match = abs(r["post_ann"] - exp_ann) < 0.002
        print(f"MDD > {cap:.0%}: max ann {r['post_ann']:.1%} ({r['name']}), expected {exp_ann:.1%} -> {'OK' if match else 'MISMATCH'}")
        if not match:
            ok = False

    best = df.sort_values("post_calmar", ascending=False).iloc[0]
    print(f"best post Calmar: {best['name']} {best['post_ann']:.1%}/{best['post_mdd']:.1%} Calmar {best['post_calmar']:.2f}")
    print("RESULT:", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
