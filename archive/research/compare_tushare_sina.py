"""
Tushare vs 新浪原始行情对照（只读）
==================================
只调用 Tushare `daily`（限频较低）与本地新浪 pivots 对比：
  - raw close / volume / amount
  - 尾部 12-04~12-09 的 raw + pct_chg 链式 qfq（仅作收益链参考，不是官方 qfq）

不调用 `adj_factor`（当前 token 限频 1 次/小时），因此不做全历史 qfq 对照。
运行：
  .venv/bin/python research/compare_tushare_sina.py
  .venv/bin/python research/compare_tushare_sina.py --tail
"""
import argparse
import pathlib
import time

import numpy as np
import pandas as pd
import tushare as ts

BASE = pathlib.Path(__file__).resolve().parents[1]
DATA = BASE / "data"
PIV = DATA / "pivots_sina_v2_20261209.pkl"


def token():
    txt = (BASE / ".env").read_text()
    return txt.split("TUSHARE_TOKEN=")[1].split()[0].strip().strip('"').strip("'")


def daily(pro, ds):
    df = pro.daily(trade_date=ds)
    if df is None or len(df) == 0:
        return None
    df = df.copy()
    df["code"] = df["ts_code"].str.split(".").str[0]
    return df


def compare_raw(pro, p, dates):
    rows = []
    print("\nraw 快照对照（Tushare daily vs 新浪 raw_close）")
    for ds in dates:
        dt = pd.Timestamp(ds)
        if dt not in p["close"].index:
            print(f"  {ds}: 新浪无该交易日，跳过")
            continue
        df = daily(pro, ds)
        if df is None:
            print(f"  {ds}: Tushare 空")
            continue
        sr = p["raw_close"].loc[dt]
        m = df.set_index("code")[["close"]].join(sr.rename("sina"), how="inner").dropna()
        m["rel"] = (m["close"] - m["sina"]).abs() / m["sina"]
        rows.append(
            (
                ds,
                len(m),
                float(m["rel"].median()),
                float(m["rel"].quantile(0.99)),
                float(m["rel"].max()),
                int((m["rel"] > 1e-4).sum()),
            )
        )
        print(
            f"  {ds}: n={len(m)} med={m['rel'].median():.2e} "
            f"p99={m['rel'].quantile(.99):.2e} max={m['rel'].max():.2e} "
            f">1e-4={int((m['rel']>1e-4).sum())}",
            flush=True,
        )
        time.sleep(0.2)
    return pd.DataFrame(rows, columns=["date", "n", "med", "p99", "max", "n_gt1e-4"])


def compare_tail(pro, p):
    print("\n尾部 raw + pct_chg 链式 qfq 对照（仅收益链，不是官方 qfq）")
    dates = pd.to_datetime(["2026-12-04", "2026-12-07", "2026-12-08", "2026-12-09"])
    frames = []
    for d in dates:
        df = daily(pro, d.strftime("%Y%m%d"))
        df["date"] = d
        frames.append(df)
        time.sleep(0.2)
    tsd = pd.concat(frames, ignore_index=True).set_index(["date", "code"])
    rows = []
    for d in dates[1:]:
        sub = tsd.loc[d]
        sr = p["raw_close"].loc[d]
        m = pd.DataFrame({"ts_raw": sub["close"], "sina_raw": sr}).dropna()
        m["rel"] = (m["ts_raw"] - m["sina_raw"]).abs() / m["sina_raw"]
        rows.append((str(d.date()), len(m), float(m["rel"].max()), int((m["rel"] > 1e-4).sum())))
    print(pd.DataFrame(rows, columns=["date", "n", "raw_max_rel", "raw_gt1e-4"]).to_string(index=False))

    out = []
    base = p["close"].loc["2026-12-04"]
    for code in p["close"].columns:
        q = base.get(code, np.nan)
        if pd.isna(q):
            continue
        for d in dates[1:]:
            try:
                row = tsd.loc[(d, code)]
            except KeyError:
                continue
            pre, raw = float(row["pre_close"]), float(row["close"])
            if pre > 0 and raw > 0:
                q = q * (raw / pre)
                sv = p["close"].loc[d, code]
                if pd.notna(sv):
                    out.append((code, str(d.date()), q, float(sv), (q - sv) / sv))
    r = pd.DataFrame(out, columns=["code", "date", "ts_qfq_chain", "sina_qfq", "rel"])
    r["absrel"] = r["rel"].abs()
    print(
        f"\n链式 qfq vs 新浪 qfq: n={len(r)} med={r['absrel'].median():.2e} "
        f"p99={r['absrel'].quantile(.99):.2e} max={r['absrel'].max():.2e} "
        f">0.1%={int((r['absrel']>0.001).sum())}"
    )
    print(r.nlargest(10, "absrel").to_string(index=False))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tail", action="store_true")
    args = ap.parse_args()
    p = pd.read_pickle(PIV)
    pro = ts.pro_api(token())
    dates = ["20261209", "20261204", "20261127", "20260601", "20250102",
             "20230103", "20200102", "20180102", "20150601", "20120601", "20100104"]
    print(compare_raw(pro, p, dates).to_string(index=False))
    if args.tail:
        compare_tail(pro, p)


if __name__ == "__main__":
    main()
