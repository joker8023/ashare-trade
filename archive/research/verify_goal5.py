#!/usr/bin/env python3
"""Independent verifier for the five Goal-5 strategies.

Recomputes every headline number from the daily return CSV (not from the JSON),
so a stale or hand-edited JSON cannot pass. Run:
    .venv/bin/python research/verify_goal5.py
Exit code 0 only if all five pass the >40% ann / <20% MDD test on full and OOS.
"""
from __future__ import annotations
import json, sys, math
from pathlib import Path
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
ASOF = "20261209"
CSV = ROOT / "results" / f"goal5_final_daily_{ASOF}.csv"
JSON = ROOT / "results" / f"goal5_final_{ASOF}.json"
START = "2014-01-02"
DESIGN_END = "2023-06-30"
OOS_START = "2023-07-01"


def metrics(r: pd.Series) -> dict:
    r = r.dropna()
    eq = (1.0 + r).cumprod()
    yrs = len(r) / 252.0
    ann = eq.iloc[-1] ** (1.0 / yrs) - 1.0
    mdd = float((eq / eq.cummax() - 1.0).min())
    vol = float(r.std() * math.sqrt(252))
    sharpe = float(r.mean() * 252 / vol) if vol > 0 else float("nan")
    calmar = float(ann / abs(mdd)) if mdd < 0 else float("nan")
    return {"ann": float(ann), "mdd": mdd, "sharpe": sharpe, "calmar": calmar, "vol": vol, "n": int(len(r))}


def main() -> int:
    if not CSV.exists() or not JSON.exists():
        print(f"MISSING {CSV} or {JSON}")
        return 2
    df = pd.read_csv(CSV, index_col=0, parse_dates=True)
    ref = json.load(open(JSON))
    names = list(ref["reports"].keys())
    ok = True
    print(f"daily rows: {len(df)}  {df.index.min().date()} .. {df.index.max().date()}")
    print(f"columns: {names}\n")
    print(f"{'strategy':22s} {'period':8s} {'ann':>8s} {'mdd':>8s} {'sharpe':>7s} {'calmar':>7s}  {'json_ann':>8s} {'json_mdd':>8s}  verdict")
    for name in names:
        s = df[name].dropna()
        for lab, a, b in [("full", START, "2026-12-09"), ("design", START, DESIGN_END), ("oos", OOS_START, "2026-12-09")]:
            x = s[(s.index >= pd.Timestamp(a)) & (s.index <= pd.Timestamp(b))]
            m = metrics(x)
            j = ref["reports"][name][{"full": "full", "design": "design", "oos": "oos_2307"}[lab]]
            da = abs(m["ann"] - j["ann"]); dd = abs(m["mdd"] - j["mdd"])
            match = da < 2e-4 and dd < 2e-4
            gate = (m["ann"] > 0.40 and m["mdd"] > -0.20) if lab in ("full", "oos") else True
            verdict = "PASS" if (match and gate) else ("GATE_FAIL" if not gate else "MISMATCH")
            if verdict != "PASS":
                ok = False
            print(f"{name:22s} {lab:8s} {m['ann']*100:7.2f}% {m['mdd']*100:7.2f}% {m['sharpe']:7.2f} {m['calmar']:7.2f}  "
                  f"{j['ann']*100:7.2f}% {j['mdd']*100:7.2f}%  {verdict}")
        print()
    # Correlation
    print("correlation matrix (daily, full 2014-01-02..2026-12-09):")
    corr = df[names].loc[START:].corr()
    print(corr.round(3).to_string())
    print("\nRESULT:", "ALL 5 PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
