"""
从单次全历史拉取的新浪数据重建 long 表与 pivots（单一复权基准，无接缝）
========================================================================
输入: data/_sina_qfq_v2/*.pkl (前复权) + data/_sina_raw_v2/*.pkl (不复权)
输出:
  data/ashare_daily_sina_v2.pkl     长表 (code,date,open,high,low,close,volume,amount,raw_close,outstanding_share)
  data/pivots_sina_v2.pkl           pivots: qfq OHLCV/amount + raw_close + outstanding_share + mktcap
                                    mktcap = raw_close × outstanding_share  (真实流通市值, 全部来自新浪)
                                    shares = mktcap(最新日)/close(最新日)  (兼容旧 engine 的静态字段)
清洗: 沿用 clean_data.clean_pivots (价格<0.30 置 NaN, 单日涨跌>25% 置 NaN)
"""
import gc
import os
import sys
from pathlib import Path

import numpy as np
import pandas as pd

BASE = Path(__file__).resolve().parents[1]
DATA = BASE / "data"
sys.path.insert(0, str(BASE))
os.chdir(BASE)

Q = DATA / "_sina_qfq_v2"
R = DATA / "_sina_raw_v2"


def load_all():
    codes = sorted(p.stem for p in Q.glob("*.pkl"))
    print(f"读取 {len(codes)} 只 ...", flush=True)
    frames = {}
    miss_raw = []
    for i, code in enumerate(codes):
        try:
            q = pd.read_pickle(Q / f"{code}.pkl")
        except Exception:
            continue
        q["date"] = pd.to_datetime(q["date"], errors="coerce")
        q = q.dropna(subset=["date"]).sort_values("date").drop_duplicates("date", keep="last")
        cols = ["date", "open", "high", "low", "close", "volume", "amount"]
        q = q[[c for c in cols if c in q.columns] + (["outstanding_share"] if "outstanding_share" in q.columns else [])]
        q["code"] = code
        fr = R / f"{code}.pkl"
        if fr.exists():
            r = pd.read_pickle(fr)
            r["date"] = pd.to_datetime(r["date"], errors="coerce")
            r = r.dropna(subset=["date"]).sort_values("date").drop_duplicates("date", keep="last")
            q = q.merge(r[["date", "close"]].rename(columns={"close": "raw_close"}), on="date", how="left")
        else:
            q["raw_close"] = np.nan
            miss_raw.append(code)
        frames[code] = q
        if (i + 1) % 1000 == 0:
            print(f"  {i+1}/{len(codes)}", flush=True)
    if miss_raw:
        print(f"  缺不复权数据 {len(miss_raw)} 只: {miss_raw[:10]}", flush=True)
    return frames


def main():
    frames = load_all()
    long = pd.concat(frames.values(), ignore_index=True)
    del frames
    gc.collect()
    print("long:", long.shape, flush=True)
    long = long.sort_values(["date", "code"]).reset_index(drop=True)
    long.to_pickle(DATA / "ashare_daily_sina_v2.pkl")
    print("saved ashare_daily_sina_v2.pkl", flush=True)

    piv = {}
    for col in ["open", "high", "low", "close", "volume", "amount",
                "raw_close", "outstanding_share"]:
        if col not in long.columns:
            continue
        p = long.pivot(index="date", columns="code", values=col).sort_index()
        piv[col] = p.astype("float32")
        print(f"  pivot {col}: {p.shape}", flush=True)
        gc.collect()
    del long
    gc.collect()

    close = piv["close"].where(piv["close"] > 0)
    piv["close"] = close
    # 修正 O=H=L=0 但 close>0 的脏记录（如 688143/688173 2024-11-06）-> 置 NaN
    zero_bar = ((piv["open"] == 0) & (piv["high"] == 0) & (piv["low"] == 0) & (close > 0))
    for col in ["open", "high", "low"]:
        piv[col] = piv[col].where(~zero_bar)
    mktcap = piv["raw_close"].astype("float64") * piv["outstanding_share"].astype("float64")
    piv["mktcap"] = mktcap.where(mktcap > 0).astype("float32")

    # 兼容旧 engine 的静态 shares: 用最新一日真实流通市值 / 最新一日收盘
    last_i = len(close) - 1
    mc_last = piv["mktcap"].iloc[last_i].astype("float64")
    c_last = close.iloc[last_i].astype("float64")
    shares = (mc_last / c_last).replace([np.inf, -np.inf], np.nan).dropna()
    piv["shares"] = shares.astype("float32")
    print(f"  shares(兼容字段) n={len(shares)}, mktcap n={int(piv['mktcap'].notna().sum().sum())}", flush=True)

    from clean_data import clean_pivots
    # 阈值 0.05：前复权后真实价格可以低于 0.30（如 300059 东方财富 2012 年前复权价 0.29），
    # 旧阈值 0.30 会误删合法数据；0.01 类占位价仍能被拦住。
    piv_clean, cstats = clean_pivots(piv, min_price=0.05)
    pd.to_pickle(piv_clean, DATA / "pivots_sina_v2.pkl")
    idx = piv_clean["close"].index
    print(f"saved pivots_sina_v2.pkl  {idx[0].date()} ~ {idx[-1].date()} ({len(idx)}d) x {piv_clean['close'].shape[1]}")
    print("clean stats:", cstats)


if __name__ == "__main__":
    main()
