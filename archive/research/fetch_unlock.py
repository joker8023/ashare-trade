#!/usr/bin/env python3
"""Fetch 限售解禁 detail by year from EastMoney via AKShare."""
import sys, time
from pathlib import Path
import pandas as pd
import akshare as ak

ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/"data"/"_unlock"; OUT.mkdir(parents=True, exist_ok=True)

def main():
    y0=int(sys.argv[1]) if len(sys.argv)>1 else 2015
    y1=int(sys.argv[2]) if len(sys.argv)>2 else 2026
    for y in range(y0,y1+1):
        f=OUT/f"unlock_{y}.pkl"
        if f.exists() and f.stat().st_size>1000:
            print("skip",f.name,flush=True); continue
        for attempt in range(3):
            try:
                df=ak.stock_restricted_release_detail_em(start_date=f"{y}0101",end_date=f"{y}1231")
                if df is None: df=pd.DataFrame()
                pd.to_pickle(df,f)
                print(f"saved {f.name} rows={len(df)}",flush=True)
                break
            except Exception as e:
                print(f"ERR {y} attempt {attempt+1}: {str(e)[:150]}",flush=True)
                time.sleep(4)
        time.sleep(0.5)

if __name__=="__main__":
    main()
