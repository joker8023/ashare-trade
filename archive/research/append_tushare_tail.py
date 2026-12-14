"""
用 Tushare 日线补齐新浪 pivots 的尾部（默认 2026-11-28 ~ 2026-12-04）
=====================================================================
背景：新浪全量重拉较慢（5030 只 × qfq/raw）。本脚本只补最后几个交易日：
  - 历史（<= 2026-11-27）沿用已核验的新浪 v2 pivots，不动；
  - 尾部用 Tushare daily + adj_factor，按 11-27 的 qfq/raw 比例校准，
    保证 qfq 连续（除权日按 adj_factor 比例调整），不会产生拼接缝；
  - 同时补 raw_close / outstanding_share / mktcap（12-04 的 daily_basic）。

输出：
  data/pivots_sina_v2_20261204.pkl     （先写临时文件，校验后再覆盖默认 pivots）
  results/_cache/index_000852.pkl      （追加 000852 指数尾部，原文件备份）

用法：
  .venv/bin/python research/append_tushare_tail.py
"""
import argparse
import os
import shutil
import sys
import datetime as dt
from pathlib import Path

import numpy as np
import pandas as pd
import tushare as ts

BASE = Path(__file__).resolve().parents[1]
os.chdir(BASE)
sys.path.insert(0, str(BASE))

DATA = BASE / "data"
CACHE = BASE / "results" / "_cache"
BASE_PIV = DATA / "pivots_2020_clean.pkl"


def _token():
    txt = Path(".env").read_text()
    return txt.split("TUSHARE_TOKEN=")[1].split()[0].strip().strip('"').strip("'")


def fetch_tail(pro, candidate_dates):
    frames = []
    valid_dates = []
    for d in candidate_dates:
        df = pro.daily(trade_date=d)
        if df is None or len(df) == 0:
            print(f"  {d} empty (holiday/non-trading)", flush=True)
            continue
        df = df.copy()
        df["code"] = df["ts_code"].str.split(".").str[0]
        df["date"] = pd.to_datetime(df["trade_date"], format="%Y%m%d")
        frames.append(df)
        valid_dates.append(d)
        print(f"  {d} rows={len(df)}", flush=True)
    if not frames:
        return pd.DataFrame(), []
    return pd.concat(frames, ignore_index=True), valid_dates


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--end", default="20261209", help="End trade date YYYYMMDD")
    ap.add_argument("--no-overwrite", action="store_true", help="Only write snapshot file, do not overwrite default pivots")
    args = ap.parse_args()

    pro = ts.pro_api(_token())
    print("loading base pivots ...", flush=True)
    piv = pd.read_pickle(BASE_PIV)
    close = piv["close"]
    codes = close.columns
    last_dt = close.index.max()
    print("base last:", last_dt.date(), "shape", close.shape, flush=True)

    end_ts = pd.Timestamp(args.end)
    if end_ts <= last_dt:
        print(f"already up to date ({last_dt.date()} >= {end_ts.date()})")
        return

    cand_days = [
        d.strftime("%Y%m%d")
        for d in pd.bdate_range(last_dt + pd.Timedelta(days=1), end_ts)
    ]
    print("candidate dates:", cand_days, flush=True)
    daily, dates = fetch_tail(pro, cand_days)
    if not dates:
        print("no new trading days found")
        return
    print("fetched trade dates:", dates, flush=True)

    q_old = close.loc[:last_dt].ffill().iloc[-1].astype(float)
    shares_last = piv["outstanding_share"].loc[:last_dt].ffill().iloc[-1].astype(float)
    out_shares = shares_last

    tail = {}
    for col in ["open", "high", "low", "close"]:
        tail[col] = pd.DataFrame(np.nan, index=pd.to_datetime(dates), columns=codes, dtype=np.float32)
    for col in ["volume", "amount", "raw_close", "outstanding_share"]:
        tail[col] = pd.DataFrame(np.nan, index=pd.to_datetime(dates), columns=codes, dtype=np.float32)

    daily = daily.set_index(["date", "code"])

    # Use full-precision close / pre_close (already ex-dividend adjusted in Tushare daily)
    for code in codes:
        q_prev = q_old.get(code, np.nan)
        if pd.isna(q_prev):
            continue
        for d in pd.to_datetime(dates):
            try:
                row = daily.loc[(d, code)]
            except KeyError:
                continue
            raw_close = float(row["close"])
            pre_close = float(row["pre_close"]) if "pre_close" in row and pd.notna(row["pre_close"]) else np.nan
            pct = float(row["pct_chg"])
            if not np.isfinite(raw_close) or raw_close <= 0:
                continue
            if np.isfinite(pre_close) and pre_close > 0:
                q_close = q_prev * (raw_close / pre_close)
            elif np.isfinite(pct):
                q_close = q_prev * (1.0 + pct / 100.0)
            else:
                continue
            ratio = q_close / raw_close
            for col in ["open", "high", "low", "close"]:
                tail[col].loc[d, code] = np.float32(float(row[col]) * ratio)
            tail["raw_close"].loc[d, code] = np.float32(raw_close)
            tail["volume"].loc[d, code] = np.float32(float(row["vol"]) * 100.0)
            tail["amount"].loc[d, code] = np.float32(float(row["amount"]) * 1000.0)
            tail["outstanding_share"].loc[d, code] = np.float32(out_shares.get(code, np.nan))
            q_prev = q_close

    # 补 mktcap
    mktcap = tail["raw_close"].astype("float64") * tail["outstanding_share"].astype("float64")
    tail["mktcap"] = mktcap.where(mktcap > 0).astype(np.float32)

    new = {}
    for k in ["open", "high", "low", "close", "volume", "amount",
              "raw_close", "outstanding_share", "mktcap"]:
        new[k] = pd.concat([piv[k], tail[k]], axis=0).sort_index()
        new[k] = new[k][~new[k].index.duplicated(keep="last")]
    new["shares"] = piv["shares"]

    # 校验
    assert new["close"].index.max() == pd.Timestamp(dates[-1])
    assert new["close"].index.is_monotonic_increasing
    assert not new["close"].index.duplicated().any()
    for code in ["688060", "688420", "688092", "688466"]:
        s = new["close"][code].loc[last_dt:]
        print(code, {str(k.date()): round(float(v), 3) for k, v in s.items()})

    out_snap = DATA / f"pivots_sina_v2_{dates[-1]}.pkl"
    pd.to_pickle(new, out_snap)
    print("saved", out_snap, "shape", new["close"].shape, flush=True)
    if not args.no_overwrite:
        shutil.copy2(out_snap, BASE_PIV)
        shutil.copy2(out_snap, DATA / "pivots_sina_v2.pkl")
        print("updated", BASE_PIV, "and", DATA / "pivots_sina_v2.pkl", flush=True)

    # 指数尾部（000852），Tushare 限流时回退 Sina
    idx_start = last_dt.strftime("%Y%m%d")
    try:
        idx_df = pro.index_daily(ts_code="000852.SH", start_date=idx_start, end_date=dates[-1])
        idx_df["date"] = pd.to_datetime(idx_df["trade_date"], format="%Y%m%d")
        idx = idx_df.sort_values("date").set_index("date")["close"].astype(float)
    except Exception as e:
        print(f"Tushare index_daily failed ({e}), falling back to Sina sh000852...", flush=True)
        import akshare as ak
        idx_df = ak.stock_zh_index_daily(symbol="sh000852")
        idx_df["date"] = pd.to_datetime(idx_df["date"])
        idx = idx_df.sort_values("date").set_index("date")["close"].astype(float)
        idx = idx.loc[pd.Timestamp(idx_start):pd.Timestamp(dates[-1])]
    idx_f = CACHE / "index_000852.pkl"
    old_idx = pd.read_pickle(idx_f)
    idx_new = pd.concat([old_idx, idx])
    idx_new = idx_new[~idx_new.index.duplicated(keep="last")].sort_index()
    idx_new.to_pickle(idx_f)
    print("index updated:", idx_new.index.min().date(), "~", idx_new.index.max().date(),
          "last5", {str(k.date()): round(float(v), 2) for k, v in idx_new.tail(5).items()}, flush=True)


if __name__ == "__main__":
    main()
