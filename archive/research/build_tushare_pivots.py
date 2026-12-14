"""
用 Tushare 日线重建 pivots（qfq 由 close/pre_close 反向链式生成）
================================================================
输入：
  data/_tushare_daily_cache/<YYYYMMDD>.pkl   （research/fetch_tushare_daily.py 产出）
  data/_tushare_daily_basic/20261209.pkl     （可选，Tushare 流通股本快照）
  data/pivots_sina_v2_20261209.pkl           （可选，逐日股本面板 + 当前 5030 股票池）

前复权：
  Q_T = close_T
  Q_t = Q_{t+1} * pre_close_{t+1} / close_{t+1}
  Tushare 的 pre_close 是除权调整后的昨收，因此该式等价于标准前复权。
  不使用 adj_factor（当前 token 限频 1 次/小时）。

输出：
  data/ashare_daily_tushare.pkl
  data/pivots_tushare.pkl
  data/pivots_tushare_20261209.pkl

运行：
  .venv/bin/python research/build_tushare_pivots.py
  .venv/bin/python research/build_tushare_pivots.py --universe current
  .venv/bin/python research/build_tushare_pivots.py --universe all --shares-source auto
  .venv/bin/python research/build_tushare_pivots.py --universe current --shares-source sina_daily

shares-source:
  auto       有 Tushare 快照则用快照，否则用新浪最新静态股本
  tushare    强制用 Tushare daily_basic 快照（静态）
  sina       新浪最新静态股本
  sina_daily 新浪逐日 outstanding_share 面板（历史时变）
  em_history 东方财富 F10 股本变更历史面板（事件驱动，推荐）
  none       不填股本
"""
import argparse
import gc
import os
import pathlib
import sys

import numpy as np
import pandas as pd

BASE = pathlib.Path(__file__).resolve().parents[1]
os.chdir(BASE)
sys.path.insert(0, str(BASE))
DATA = BASE / "data"
CACHE = DATA / "_tushare_daily_cache"
BASIC = DATA / "_tushare_daily_basic"
SINA_PIV = DATA / "pivots_sina_v2_20261209.pkl"


def load_daily():
    files = sorted(CACHE.glob("20*.pkl"))
    print(f"cache files: {len(files)}", flush=True)
    frames = []
    for i, f in enumerate(files):
        try:
            df = pd.read_pickle(f)
        except Exception:
            continue
        if df is None or len(df) == 0:
            continue
        frames.append(df)
        if (i + 1) % 1000 == 0:
            print(f"  loaded {i+1}/{len(files)}", flush=True)
    if not frames:
        raise SystemExit("no Tushare daily cache")
    long = pd.concat(frames, ignore_index=True)
    print("raw long:", long.shape, flush=True)
    return long


def prep(long):
    long = long.copy()
    long["code"] = long["ts_code"].str.split(".").str[0]
    long["exch"] = long["ts_code"].str.split(".").str[1]
    # A 股 SH/SZ：6/0/3 开头；排除 B 股 200/900
    long = long[long["exch"].isin(["SH", "SZ"])]
    long = long[long["code"].str[0].isin(["0", "3", "6"])]
    long = long[~long["code"].str[:3].isin(["200", "900"])]
    long["date"] = pd.to_datetime(long["trade_date"], format="%Y%m%d", errors="coerce")
    long = long.dropna(subset=["date", "code", "close"])
    long = long.sort_values(["code", "date"]).drop_duplicates(["code", "date"], keep="last")
    long = long.reset_index(drop=True)
    print("A-share SH/SZ long:", long.shape, "codes", long["code"].nunique(),
          "dates", long["date"].min().date(), "~", long["date"].max().date(), flush=True)
    return long


def qfq_group(g):
    g = g.sort_values("date")
    close = g["close"].to_numpy(dtype="float64")
    pre = g["pre_close"].to_numpy(dtype="float64")
    n = len(g)
    q = np.empty(n, dtype="float64")
    q[-1] = close[-1] if np.isfinite(close[-1]) and close[-1] > 0 else np.nan
    for i in range(n - 2, -1, -1):
        if (np.isfinite(close[i + 1]) and close[i + 1] > 0
                and np.isfinite(pre[i + 1]) and pre[i + 1] > 0):
            q[i] = q[i + 1] * pre[i + 1] / close[i + 1]
        else:
            q[i] = q[i + 1]
    fac = q / close
    for col in ["open", "high", "low"]:
        g[col] = g[col].to_numpy(dtype="float64") * fac
    g["close"] = q
    g["qfq_factor"] = fac
    g["volume"] = g["vol"].to_numpy(dtype="float64") * 100.0
    g["amount"] = g["amount"].to_numpy(dtype="float64") * 1000.0
    g["raw_close"] = g["raw_close"].to_numpy(dtype="float64") if "raw_close" in g else g["close"].to_numpy(dtype="float64")
    return g


def build_qfq(long):
    long = long.copy()
    long["raw_close"] = long["close"].to_numpy(dtype="float64")
    # 保留原始列名，groupby 后重建
    parts = []
    for i, (code, g) in enumerate(long.groupby("code", sort=False)):
        parts.append(qfq_group(g))
        if (i + 1) % 1000 == 0:
            print(f"  qfq {i+1}/{long['code'].nunique()}", flush=True)
    out = pd.concat(parts, ignore_index=True)
    out = out.sort_values(["date", "code"]).reset_index(drop=True)
    print("qfq long:", out.shape, flush=True)
    return out


def load_shares(codes, source, dates=None):
    """返回 code -> 流通股本（股）的 Series，或 date x code 的 DataFrame（sina_daily / em_history）"""
    code_set = set(codes)
    if source == "em_history":
        f = DATA / "em_share_panel.pkl"
        if not f.exists():
            raise SystemExit(f"{f} not found; run research/build_em_share_panel.py first")
        panel = pd.read_pickle(f).astype("float64")
        panel = panel.loc[:, [c for c in panel.columns if c in code_set]]
        if dates is not None:
            panel = panel.reindex(dates)
        print(f"shares source: Eastmoney F10 share-change panel, "
              f"{panel.shape[1]} codes x {panel.shape[0]} dates", flush=True)
        return panel
    if source == "sina_daily":
        piv = pd.read_pickle(SINA_PIV)
        panel = piv["outstanding_share"].copy()
        panel = panel.loc[:, [c for c in panel.columns if c in code_set]]
        panel = panel.astype("float64")
        if dates is not None:
            # 先按“新浪日期 ∪ 目标日期”ffill，再对齐到 Tushare 交易日，
            # 这样 Tushare 有、新浪缺的交易日也能拿到前值。
            all_dates = pd.DatetimeIndex(sorted(set(panel.index) | set(dates)))
            panel = panel.reindex(all_dates).ffill().reindex(dates)
        else:
            panel = panel.ffill()
        print(f"shares source: Sina daily outstanding_share panel, "
              f"{panel.shape[1]} codes x {panel.shape[0]} dates", flush=True)
        return panel
    if source in ("auto", "tushare"):
        f = BASIC / "20261209.pkl"
        if f.exists():
            db = pd.read_pickle(f)
            db = db.copy()
            db["code"] = db["ts_code"].str.split(".").str[0]
            db = db[db["code"].isin(code_set)]
            if "float_share" in db.columns:
                s = (db.set_index("code")["float_share"].astype("float64") * 1e4).dropna()
                print(f"shares source: Tushare daily_basic 20261209, {len(s)} codes", flush=True)
                return s
        if source == "tushare":
            raise SystemExit("Tushare daily_basic snapshot not found")
    if source in ("auto", "sina"):
        piv = pd.read_pickle(SINA_PIV)
        s = piv["outstanding_share"].ffill().iloc[-1].astype("float64").dropna()
        s = s[s.index.isin(code_set)]
        print(f"shares source: Sina latest outstanding_share fallback, {len(s)} codes", flush=True)
        return s
    if source == "none":
        print("shares source: none (mktcap/shares will be NaN)", flush=True)
        return pd.Series(dtype="float64")
    raise SystemExit(f"unknown shares source: {source}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--universe", default="current", choices=["current", "all"],
                    help="current=当前 5030 只新浪股票池；all=Tushare 全部 SH/SZ")
    ap.add_argument("--shares-source", default="auto",
                    choices=["auto", "tushare", "sina", "sina_daily", "em_history", "none"])
    args = ap.parse_args()

    long = prep(load_daily())
    if args.universe == "current":
        sina_codes = set(pd.read_pickle(SINA_PIV)["close"].columns)
        before = long["code"].nunique()
        long = long[long["code"].isin(sina_codes)]
        print(f"universe=current: {before} -> {long['code'].nunique()} codes", flush=True)
    else:
        print(f"universe=all: {long['code'].nunique()} codes", flush=True)

    long = build_qfq(long)
    shares = load_shares(long["code"].unique(), args.shares_source,
                         dates=long["date"].drop_duplicates().sort_values())
    if isinstance(shares, pd.DataFrame):
        # 逐日面板 -> 长表，再按股票 ffill/bfill 补齐面板缺口。
        # long 本身按 (date, code) 排序，所以每只股票内部日期是有序的。
        s = (shares.rename_axis(index="date", columns="code")
             .stack().rename("outstanding_share").reset_index())
        long = long.merge(s, on=["date", "code"], how="left")
        if not long["date"].is_monotonic_increasing:
            long = long.sort_values(["date", "code"]).reset_index(drop=True)
        g = long.groupby("code", sort=False)["outstanding_share"]
        long["outstanding_share"] = g.ffill()
        long["outstanding_share"] = (long.groupby("code", sort=False)["outstanding_share"]
                                     .bfill().astype("float64"))
        missing = int(long["outstanding_share"].isna().sum())
        print(f"shares merged: missing={missing:,} / {len(long):,}", flush=True)
    else:
        long["outstanding_share"] = long["code"].map(shares).astype("float64")
    long["mktcap"] = long["raw_close"].astype("float64") * long["outstanding_share"]

    # 长表列顺序与现有 ashare_daily_sina_v2 保持一致
    long_out = long[["date", "open", "high", "low", "close", "volume", "amount",
                     "outstanding_share", "code", "raw_close"]].copy()
    long_out = long_out.sort_values(["date", "code"]).reset_index(drop=True)
    long_out.to_pickle(DATA / "ashare_daily_tushare.pkl")
    print("saved ashare_daily_tushare.pkl", long_out.shape, flush=True)

    # pivots
    piv = {}
    for col in ["open", "high", "low", "close", "volume", "amount",
                "raw_close", "outstanding_share"]:
        p = long_out.pivot(index="date", columns="code", values=col).sort_index()
        piv[col] = p.astype("float32")
        print(f"  pivot {col}: {p.shape}", flush=True)
        gc.collect()
    close = piv["close"].where(piv["close"] > 0)
    piv["close"] = close
    mktcap = piv["raw_close"].astype("float64") * piv["outstanding_share"].astype("float64")
    piv["mktcap"] = mktcap.where(mktcap > 0).astype("float32")
    last = close.index[-1]
    shares_series = (piv["mktcap"].iloc[-1].astype("float64") / close.iloc[-1].astype("float64")).replace(
        [np.inf, -np.inf], np.nan).dropna()
    piv["shares"] = shares_series.astype("float32")

    from clean_data import clean_pivots
    piv_clean, stats = clean_pivots(piv, min_price=0.05)
    out = DATA / "pivots_tushare.pkl"
    pd.to_pickle(piv_clean, out)
    pd.to_pickle(piv_clean, DATA / "pivots_tushare_20261209.pkl")
    print(f"saved {out}  {close.index[0].date()} ~ {close.index[-1].date()} "
          f"({len(close)}d) x {close.shape[1]}", flush=True)
    print("clean stats:", stats, flush=True)


if __name__ == "__main__":
    main()
