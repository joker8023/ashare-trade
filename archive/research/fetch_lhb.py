#!/usr/bin/env python3
"""Fetch 龙虎榜 (LHB) detail from EastMoney via AKShare, monthly cache.

Usage: python research/fetch_lhb.py 2016 2026
Cache: data/_lhb/lhb_YYYYMM.pkl
"""
import sys, time
from pathlib import Path
import pandas as pd
import akshare as ak

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data" / "_lhb"
OUT.mkdir(parents=True, exist_ok=True)

def month_range(y0, y1):
    for y in range(y0, y1 + 1):
        for m in range(1, 13):
            yield y, m

def main():
    y0 = int(sys.argv[1]) if len(sys.argv) > 1 else 2016
    y1 = int(sys.argv[2]) if len(sys.argv) > 2 else 2026
    for y, m in month_range(y0, y1):
        f = OUT / f"lhb_{y}{m:02d}.pkl"
        if f.exists() and f.stat().st_size > 1000:
            print("skip", f.name, flush=True)
            continue
        start = f"{y}{m:02d}01"
        # end = last day of month
        import calendar
        end = f"{y}{m:02d}{calendar.monthrange(y, m)[1]:02d}"
        for attempt in range(3):
            try:
                df = ak.stock_lhb_detail_em(start_date=start, end_date=end)
                if df is None:
                    df = pd.DataFrame()
                pd.to_pickle(df, f)
                print(f"saved {f.name} rows={len(df)}", flush=True)
                break
            except Exception as e:
                print(f"ERR {f.name} attempt {attempt+1}: {str(e)[:160]}", flush=True)
                time.sleep(3)
        time.sleep(0.5)

if __name__ == "__main__":
    main()
