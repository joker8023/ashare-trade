"""
把 _sina_qfq_v2 / _sina_raw_v2 的逐股缓存同步到当前 canonical pivots
=====================================================================
场景：2026-12-04 的全量重拉被中断，部分逐股文件是新复权基准、部分是旧基准。
本脚本用已校准的 data/pivots_2020_clean.pkl（2010-01-04~2026-12-04）重写
5030 只股票的 qfq/raw 缓存，保证 build_pivots_sina_v2.py 可重复跑出同一份 pivots。

注意：qfq 缓存写入 open/high/low/close/volume/amount/outstanding_share；
raw 缓存只写 date/close（build 脚本只 merge raw close）。
"""
import os
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import pandas as pd

BASE = Path(__file__).resolve().parents[1]
os.chdir(BASE)
DATA = BASE / "data"
Q = DATA / "_sina_qfq_v2"
R = DATA / "_sina_raw_v2"


def write_one(code, piv):
    try:
        q = pd.DataFrame({
            "date": piv["close"].index,
            "open": piv["open"][code].values,
            "high": piv["high"][code].values,
            "low": piv["low"][code].values,
            "close": piv["close"][code].values,
            "volume": piv["volume"][code].values,
            "amount": piv["amount"][code].values,
            "outstanding_share": piv["outstanding_share"][code].values,
        })
        q = q.dropna(subset=["close"])
        if len(q):
            tmp = Q / f"{code}.pkl.tmp"
            q.to_pickle(tmp)
            os.replace(tmp, Q / f"{code}.pkl")
        r = pd.DataFrame({
            "date": piv["raw_close"].index,
            "close": piv["raw_close"][code].values,
        }).dropna(subset=["close"])
        if len(r):
            tmp = R / f"{code}.pkl.tmp"
            r.to_pickle(tmp)
            os.replace(tmp, R / f"{code}.pkl")
        return code, "ok"
    except Exception as e:
        return code, f"ERR {e}"


def main():
    print("loading pivots ...", flush=True)
    piv = pd.read_pickle(DATA / "pivots_2020_clean.pkl")
    codes = list(piv["close"].columns)
    print("codes", len(codes), "range", piv["close"].index.min().date(),
          "~", piv["close"].index.max().date(), flush=True)
    done = 0
    bad = []
    with ThreadPoolExecutor(max_workers=8) as ex:
        futs = {ex.submit(write_one, c, piv): c for c in codes}
        for fut in as_completed(futs):
            code, st = fut.result()
            done += 1
            if st != "ok":
                bad.append((code, st))
            if done % 500 == 0:
                print(f"{done}/{len(codes)} bad={len(bad)}", flush=True)
    print("DONE", done, "bad", bad[:10], flush=True)


if __name__ == "__main__":
    main()
