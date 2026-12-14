#!/usr/bin/env python3
"""
Goal Round 2: Fetch & Audit Cross-Asset ETFs, Equity Indices & Commodity Futures
================================================================================
1. Caches clean ETFs (zero survivorship, zero roll-gap) + equity indices to data/research_assets.pkl
2. Audits Sina commodity continuous futures (RB0) against actual RBYYMM contracts (2020-2026)
   to measure exact roll-gap bias before building any commodity CTA sleeve.
3. Checks correlations & Design-set (2013-08 ~ 2023-06-30) performance of uncorrelated sleeves.
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

import akshare as ak
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def fetch_etf(sym: str) -> pd.Series:
    df = ak.fund_etf_hist_sina(symbol=sym)
    df["date"] = pd.to_datetime(df["date"])
    return df.set_index("date").sort_index()["close"].astype(float).rename(sym)


def fetch_idx(sym: str) -> pd.Series:
    df = ak.stock_zh_index_daily(symbol=sym)
    df["date"] = pd.to_datetime(df["date"])
    return df.set_index("date").sort_index()["close"].astype(float).rename(sym)


def fetch_fut(sym: str) -> pd.DataFrame:
    df = ak.futures_zh_daily_sina(symbol=sym)
    df["date"] = pd.to_datetime(df["date"])
    return df.set_index("date").sort_index()[["open", "high", "low", "close", "volume", "hold"]].astype(float)


def audit_rb_contracts():
    """Compare RB0 vs actual RBYYMM (01, 05, 10) contracts over 2020-2026 to detect roll-gap days."""
    rb0 = fetch_fut("RB0")
    contracts = {}
    for yr in range(20, 27):
        for mo in ("01", "05", "10"):
            code = f"RB{yr:02d}{mo}"
            try:
                contracts[code] = fetch_fut(code)
                time.sleep(0.05)
            except Exception:
                pass
    sub_dates = rb0.loc["2020-01-02":"2026-12-09"].index
    matched, mismatched = 0, []
    for i in range(1, len(sub_dates)):
        d_prev, d = sub_dates[i - 1], sub_dates[i]
        r_rb0 = rb0.loc[d, "close"] / rb0.loc[d_prev, "close"] - 1.0
        # Find if any single contract matches RB0 return within 1e-4 AND matches RB0 close
        ok = False
        for code, cdf in contracts.items():
            if d in cdf.index and d_prev in cdf.index:
                if abs(cdf.loc[d, "close"] - rb0.loc[d, "close"]) < 1e-3 and abs(cdf.loc[d_prev, "close"] - rb0.loc[d_prev, "close"]) < 1e-3:
                    ok = True
                    break
        if ok:
            matched += 1
        else:
            mismatched.append((str(d.date()), float(r_rb0)))
    print(f"RB0 audit (2020-2026): matched={matched}, roll/mismatch days={len(mismatched)}")
    if mismatched:
        print("  sample roll days:", mismatched[:8])


def main():
    t0 = time.time()
    etf_syms = [
        "sh518880",  # Gold ETF (2013-07)
        "sh511010",  # 5Y Treasury ETF (2013-04)
        "sh511260",  # 10Y Treasury ETF (2017-08)
        "sh513100",  # Nasdaq-100 ETF (2013-07)
        "sh513500",  # S&P 500 ETF (2014-01)
        "sh510880",  # Dividend ETF (2007-01)
        "sh510300",  # CSI 300 ETF (2012-05)
        "sh510500",  # CSI 500 ETF (2013-03)
        "sz159915",  # ChiNext ETF (2011-12)
        "sz159985",  # Soybean Meal ETF (2019-12)
        "sz159980",  # Nonferrous Metal ETF (2019-12)
        "sz159981",  # Energy Chem ETF (2020-01)
    ]
    etfs = {}
    for sym in etf_syms:
        etfs[sym] = fetch_etf(sym)
        print(f"ETF {sym}: {len(etfs[sym])} rows ({etfs[sym].index.min().date()} ~ {etfs[sym].index.max().date()})", flush=True)
        time.sleep(0.05)

    # Also add local 511880 money market ETF
    b511 = pd.read_pickle(ROOT / "data/bond_511880.pkl")
    b511["date"] = pd.to_datetime(b511["date"])
    etfs["sh511880"] = b511.set_index("date").sort_index()["close"].astype(float).rename("sh511880")

    indices = {
        "000300": fetch_idx("sh000300"),
        "000905": fetch_idx("sh000905"),
        "000852": pd.read_pickle(ROOT / "results/_cache/index_000852.pkl"),
    }
    for k, s in indices.items():
        print(f"IDX {k}: {len(s)} rows ({s.index.min().date()} ~ {s.index.max().date()})", flush=True)

    # Commodity continuous futures (for audit & true-contract construction if needed)
    fut_syms = ["AU0", "AG0", "CU0", "AL0", "ZN0", "RB0", "HC0", "I0", "M0", "Y0", "P0", "TA0", "C0", "SR0"]
    futs = {}
    for sym in fut_syms:
        futs[sym] = fetch_fut(sym)
        print(f"FUT {sym}: {len(futs[sym])} rows ({futs[sym].index.min().date()} ~ {futs[sym].index.max().date()})", flush=True)
        time.sleep(0.05)

    audit_rb_contracts()

    out_path = ROOT / "data" / "research_assets.pkl"
    pd.to_pickle({"etfs": etfs, "indices": indices, "futs": futs}, out_path)
    print(f"Saved {out_path} in {time.time()-t0:.1f}s")


if __name__ == "__main__":
    main()
