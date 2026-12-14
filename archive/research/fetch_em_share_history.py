"""
抓取东方财富 F10 股本结构历史（逐股全量），缓存到 data/_em_share_history/
=====================================================================
接口：ak.stock_zh_a_gbjg_em(symbol="000001.SZ")
字段：变更日期 / 总股本 / 已流通股份 / 已上市流通A股 / 变动原因
口径：优先“已上市流通A股”（A 股流通股本），缺失时回退“已流通股份”

特点：
  - 免费、无需 token
  - 每股 1 次请求，可断点续跑（已存在的缓存跳过）
  - 线程池并发，默认 4 workers + 0.2s 间隔

运行：
  .venv/bin/python research/fetch_em_share_history.py --limit 30
  .venv/bin/python research/fetch_em_share_history.py --workers 4
"""
import argparse
import os
import pathlib
import time
import warnings
from concurrent.futures import ThreadPoolExecutor, as_completed

import numpy as np
import pandas as pd

warnings.filterwarnings("ignore")

import akshare as ak

BASE = pathlib.Path(__file__).resolve().parents[1]
DATA = BASE / "data"
OUT = DATA / "_em_share_history"


def suffix(code: str) -> str:
    return "SH" if code.startswith("6") else "SZ"


def fetch_one(code: str, sleep: float, retries: int):
    f = OUT / f"{code}.pkl"
    if f.exists() and f.stat().st_size > 0:
        return code, "cached", 0.0
    sym = f"{code}.{suffix(code)}"
    t0 = time.time()
    err = ""
    for attempt in range(retries):
        try:
            df = ak.stock_zh_a_gbjg_em(symbol=sym)
            if df is None or len(df) == 0:
                return code, "empty", time.time() - t0
            df = df.copy()
            df["date"] = pd.to_datetime(df.get("变更日期"), errors="coerce")
            a = pd.to_numeric(df.get("已上市流通A股"), errors="coerce")
            b = pd.to_numeric(df.get("已流通股份"), errors="coerce")
            df["em_share"] = a.where(a > 0, b)
            df["em_src"] = np.where(a > 0, "A", "total")
            df["reason"] = df.get("变动原因", "")
            df = df.dropna(subset=["date", "em_share"])
            df = (df[df["em_share"] > 0]
                  .sort_values("date")
                  .drop_duplicates("date", keep="last")
                  .reset_index(drop=True))
            if len(df) == 0:
                return code, "empty", time.time() - t0
            tmp = f.with_name(f.name + ".tmp")
            pd.to_pickle(df[["date", "em_share", "em_src", "reason"]], tmp)
            os.replace(tmp, f)
            time.sleep(sleep)
            return code, "ok", time.time() - t0
        except Exception as e:
            err = f"{type(e).__name__}: {str(e)[:120]}"
            time.sleep(1.5 * (attempt + 1))
    return code, f"fail:{err}", time.time() - t0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--piv", default=str(DATA / "pivots_tushare.pkl"))
    ap.add_argument("--limit", type=int, default=0, help="仅抓前 N 只，0=全部")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--sleep", type=float, default=0.2)
    ap.add_argument("--retries", type=int, default=3)
    args = ap.parse_args()

    OUT.mkdir(parents=True, exist_ok=True)
    piv = pd.read_pickle(args.piv)
    codes = list(piv["outstanding_share"].columns)
    if args.limit:
        codes = codes[: args.limit]

    print(f"codes: {len(codes)}, workers={args.workers}, sleep={args.sleep}", flush=True)
    t0 = time.time()
    counts = {"ok": 0, "cached": 0, "empty": 0, "fail": 0}
    fails = []
    with ThreadPoolExecutor(max_workers=args.workers) as ex:
        futs = {ex.submit(fetch_one, c, args.sleep, args.retries): c for c in codes}
        for i, fut in enumerate(as_completed(futs), 1):
            code, status, sec = fut.result()
            key = status.split(":")[0]
            counts[key] = counts.get(key, 0) + 1
            if key == "fail":
                fails.append((code, status))
                print(f"[{i}/{len(codes)}] {code} {status}", flush=True)
            elif i % 200 == 0 or i == len(codes):
                print(f"[{i}/{len(codes)}] ok={counts['ok']} cached={counts['cached']} "
                      f"empty={counts['empty']} fail={counts['fail']} "
                      f"elapsed={time.time()-t0:.0f}s", flush=True)

    print(f"\ndone in {time.time()-t0:.0f}s: {counts}", flush=True)
    if fails:
        print(f"failures ({len(fails)}):", flush=True)
        for c, s in fails[:20]:
            print(f"  {c}: {s}", flush=True)


if __name__ == "__main__":
    main()
