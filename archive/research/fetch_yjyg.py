#!/usr/bin/env python3
"""Fetch 业绩预告 (earnings pre-announcement) from EastMoney via AKShare, by period."""
import sys, time, calendar
from pathlib import Path
import pandas as pd
import akshare as ak

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data" / "_yjyg"
OUT.mkdir(parents=True, exist_ok=True)

def periods(y0, y1):
    for y in range(y0, y1 + 1):
        for m, d in ((3,31),(6,30),(9,30),(12,31)):
            yield f"{y}{m:02d}{d:02d}"

def main():
    y0 = int(sys.argv[1]) if len(sys.argv) > 1 else 2015
    y1 = int(sys.argv[2]) if len(sys.argv) > 2 else 2026
    for p in periods(y0, y1):
        f = OUT / f"yjyg_{p}.pkl"
        if f.exists() and f.stat().st_size > 1000:
            print("skip", f.name, flush=True)
            continue
        for attempt in range(3):
            try:
                df = ak.stock_yjyg_em(date=p)
                if df is None: df = pd.DataFrame()
                pd.to_pickle(df, f)
                print(f"saved {f.name} rows={len(df)}", flush=True)
                break
            except Exception as e:
                print(f"ERR {p} attempt {attempt+1}: {str(e)[:150]}", flush=True)
                time.sleep(5)
        time.sleep(0.5)

if __name__ == "__main__":
    main()
