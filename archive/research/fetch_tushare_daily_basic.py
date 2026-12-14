"""
拉取 Tushare daily_basic 最新快照（流通股本/自由流通股本/流通市值）
=================================================================
当前 token 的 daily_basic 限频严重（1 次/分钟 ~ 1 次/小时），只拉一个快照，
用于给 build_tushare_pivots.py 提供 static shares。
输出：data/_tushare_daily_basic/<date>.pkl

运行：
  .venv/bin/python research/fetch_tushare_daily_basic.py
  .venv/bin/python research/fetch_tushare_daily_basic.py --date 20261209 --retries 5
"""
import argparse
import os
import pathlib
import time

import pandas as pd
import tushare as ts

BASE = pathlib.Path(__file__).resolve().parents[1]
OUT = BASE / "data" / "_tushare_daily_basic"
OUT.mkdir(parents=True, exist_ok=True)


def token():
    txt = (BASE / ".env").read_text()
    return txt.split("TUSHARE_TOKEN=")[1].split()[0].strip().strip('"').strip("'")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", default="20261209")
    ap.add_argument("--retries", type=int, default=5)
    ap.add_argument("--wait", type=int, default=65)
    args = ap.parse_args()

    pro = ts.pro_api(token())
    f = OUT / f"{args.date}.pkl"
    if f.exists() and f.stat().st_size > 1000:
        print(f"already exists: {f}")
        return
    for attempt in range(args.retries):
        try:
            df = pro.daily_basic(trade_date=args.date)
            if df is None or len(df) == 0:
                print(f"empty response for {args.date}")
                return
            tmp = f.with_name(f.name + ".tmp")
            pd.to_pickle(df, tmp)
            os.replace(tmp, f)
            print(f"saved {f} rows={len(df)} cols={list(df.columns)}")
            return
        except Exception as e:
            msg = str(e)
            print(f"attempt {attempt+1}/{args.retries} failed: {msg[:160]}", flush=True)
            if "没有接口" in msg or "权限" in msg:
                return
            time.sleep(args.wait)
    print("gave up; build script will fall back to Sina latest shares")


if __name__ == "__main__":
    main()
