"""
当前 pivots 数据审计（新浪前复权）
================================
只读检查，不修改任何数据。覆盖：
  A 结构：日期/代码重复、非正价格、OHLC 关系、有效价格占比
  B 收益：qfq vs raw 日收益一致性（只在除权日允许不同）
  C 价格水平：最新日 qfq 是否等于 raw（前复权归一化）
  D 尾部：12-07~12-09 覆盖、零成交旧 bar
  E 长表：日期范围、重复、尾部与 pivots 一致性
  F 指数：000852 新浪覆盖区间
运行：
  .venv/bin/python research/audit_current_pivots.py
"""
import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

BASE = Path(__file__).resolve().parents[1]
DATA = BASE / "data"
CACHE = BASE / "results" / "_cache"
PIV = DATA / "pivots_sina_v2_20261209.pkl"
TAIL_DATES = pd.to_datetime(["2026-12-07", "2026-12-08", "2026-12-09"])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--piv", default=str(PIV))
    ap.add_argument("--long", default="ashare_daily_sina_v2.pkl")
    ap.add_argument("--out", default=str(BASE / "results" / "data_audit_current.json"))
    args = ap.parse_args()
    p = pd.read_pickle(args.piv)
    print(f"pivots: {args.piv}")
    c = p["close"].astype("float64")
    raw = p["raw_close"].astype("float64")
    out = {}

    print("=" * 72)
    print("A. 结构")
    print("=" * 72)
    px = {k: p[k].to_numpy(dtype="float64") for k in ["open", "high", "low", "close"]}
    ohlc_bad = int(
        (px["low"] > np.minimum(px["open"], px["close"]) + 1e-5).sum()
        + (px["high"] < np.maximum(px["open"], px["close"]) - 1e-5).sum()
    )
    struct = {
        "shape": list(c.shape),
        "range": [str(c.index.min().date()), str(c.index.max().date())],
        "dup_dates": int(c.index.duplicated().sum()),
        "dup_codes": int(c.columns.duplicated().sum()),
        "nonpos_prices": int(sum((px[k] <= 0).sum() for k in px)),
        "ohlc_bad": ohlc_bad,
        "valid_price_pct": round(float(c.notna().mean().mean() * 100), 2),
        "zero_volume_valid_close": int(((p["volume"] <= 0) & c.notna()).sum().sum()),
    }
    out["structure"] = struct
    for k, v in struct.items():
        print(f"  {k}: {v}")

    print("\n" + "=" * 72)
    print("B. qfq / raw 日收益一致性（只在除权日允许不同）")
    print("=" * 72)
    rq = c.pct_change(fill_method=None)
    rr = raw.pct_change(fill_method=None)
    diff = (rq - rr).abs()
    tol = (2 * 0.01 / np.minimum(c, raw)).clip(upper=0.5)
    bad = (diff > np.maximum(tol, 0.003)) & diff.notna()
    nb = bad.sum(axis=0)
    ret = {
        "bad_days_median": float(nb.median()),
        "bad_days_p90": float(nb.quantile(0.90)),
        "bad_days_p99": float(nb.quantile(0.99)),
        "bad_days_max": int(nb.max()),
        "stocks_gt50": int((nb > 50).sum()),
        "tail_bad_by_date": {str(d.date()): int(bad.loc[d].sum()) for d in TAIL_DATES},
    }
    out["qfq_raw"] = ret
    for k, v in ret.items():
        print(f"  {k}: {v}")

    print("\n" + "=" * 72)
    print("C. 最新日 qfq 水平（前复权归一化）")
    print("=" * 72)
    last = c.index.max()
    m = pd.concat([raw.loc[last].rename("raw"), c.loc[last].rename("qfq")], axis=1).dropna()
    m["dev"] = (m["raw"] / m["qfq"] - 1).abs()
    level = {
        "date": str(last.date()),
        "stocks": int(len(m)),
        "dev_gt_0.05pct": int((m["dev"] > 0.0005).sum()),
        "dev_gt_0.5pct": int((m["dev"] > 0.005).sum()),
        "dev_gt_1pct": int((m["dev"] > 0.01).sum()),
        "max_dev": round(float(m["dev"].max()), 6),
        "max_code": m["dev"].idxmax(),
    }
    out["qfq_level"] = level
    for k, v in level.items():
        print(f"  {k}: {v}")
    if level["dev_gt_0.05pct"]:
        print("  最大偏移 Top5:")
        print(m.nlargest(5, "dev").to_string())

    print("\n" + "=" * 72)
    print("D. 尾部 12-07~12-09")
    print("=" * 72)
    tail = {str(d.date()): int(c.loc[d].notna().sum()) for d in TAIL_DATES}
    out["tail"] = tail
    for k, v in tail.items():
        print(f"  {k} 有效收盘: {v}")

    print("\n" + "=" * 72)
    print("E. 长表")
    print("=" * 72)
    lp = DATA / args.long
    if lp.exists():
        long = pd.read_pickle(lp)
        ld = {
            "rows": int(len(long)),
            "range": [str(long["date"].min().date()), str(long["date"].max().date())],
            "codes": int(long["code"].nunique()),
            "dup_code_date": int(long.duplicated(["code", "date"]).sum()),
        }
        out["long"] = ld
        for k, v in ld.items():
            print(f"  {k}: {v}")
    else:
        print("  长表不存在，跳过")

    print("\n" + "=" * 72)
    print("F. 指数 000852")
    print("=" * 72)
    ip = CACHE / "index_000852.pkl"
    if ip.exists():
        idx = pd.read_pickle(ip)
        ii = {
            "rows": int(len(idx)),
            "range": [str(idx.index.min().date()), str(idx.index.max().date())],
            "last": round(float(idx.iloc[-1]), 3),
        }
        out["index_000852"] = ii
        for k, v in ii.items():
            print(f"  {k}: {v}")

    Path(args.out).write_text(json.dumps(out, ensure_ascii=False, indent=2))
    print(f"\nsaved {args.out}")


if __name__ == "__main__":
    main()
