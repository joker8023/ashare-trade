#!/usr/bin/env python3
"""Verify the two CA data fixes:
  1) 511880 distribution days are no longer negative cash returns;
  2) 513100 / 513500 split days have zero return after back-adjustment.
Run: .venv/bin/python research/verify_data_fixes.py
"""
from __future__ import annotations
import sys
from pathlib import Path
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from research.goal5_final import prepare_etfs


def main() -> int:
    etfs = pd.read_pickle(ROOT / "data/research_assets.pkl")["etfs"]
    adj, cash = prepare_etfs(etfs)
    ok = True

    neg = cash[cash < -0.005]
    print(f"511880 cash returns < -0.5%: {len(neg)} (expected 0)")
    if len(neg):
        print(neg.to_string())
        ok = False
    print(f"511880 cash total annualized: {(1 + cash).prod() ** (252 / len(cash)) - 1:.4%}")

    for sym, dt in [("sh513100", "2022-01-14"), ("sh513500", "2022-03-30")]:
        r = adj[sym].pct_change().loc[dt]
        print(f"{sym} split-day return {dt}: {r:.6f} (expected 0)")
        if abs(r) > 1e-9:
            ok = False

    print("RESULT:", "DATA FIXES OK" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
