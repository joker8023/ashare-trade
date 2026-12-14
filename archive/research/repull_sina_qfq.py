"""
全量重拉新浪日线（前复权 qfq + 不复权 raw），单次拉取全历史 -> 单一复权基准，消除增量拼接接缝
================================================================================
输出:
  data/_sina_qfq_v2/<code>.pkl   前复权（复权基准 = 拉取当日）
  data/_sina_raw_v2/<code>.pkl   不复权（用于算真实流通市值 + 校验复权因子单调性）
可断点续跑：已存在的文件跳过。
"""
import json
import os
import sys
import time
import datetime as dt
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import pandas as pd

BASE = Path(__file__).resolve().parents[1]
DATA = BASE / "data"
OUT_Q = DATA / "_sina_qfq_v2"
OUT_R = DATA / "_sina_raw_v2"
OUT_Q.mkdir(exist_ok=True)
OUT_R.mkdir(exist_ok=True)

WORKERS = int(os.getenv("WORKERS", "6"))
FORCE = os.getenv("FORCE", "0") == "1"
START = "20100101"
END = dt.datetime.now().strftime("%Y%m%d")
SRC = sorted(p.stem for p in (DATA / "_sina_qfq_v2").glob("*.pkl"))
if not SRC:
    SRC = sorted(p.stem for p in (DATA / "_sina2020_cache").glob("*.pkl"))


def sym_of(code):
    return ("sh" if code.startswith("6") else "sz") + code


def fetch_one(code):
    import akshare as ak
    sym = sym_of(code)
    status = []
    for adj, out in (("qfq", OUT_Q), ("", OUT_R)):
        f = out / f"{code}.pkl"
        if f.exists() and f.stat().st_size > 500 and not FORCE:
            status.append("skip")
            continue
        ok = False
        for attempt in range(4):
            try:
                df = ak.stock_zh_a_daily(symbol=sym, start_date=START, end_date=END, adjust=adj)
                if df is None or len(df) == 0:
                    raise ValueError("empty")
                df["date"] = pd.to_datetime(df["date"], errors="coerce")
                df = df.dropna(subset=["date"]).sort_values("date")
                df = df.drop_duplicates(subset=["date"], keep="last").reset_index(drop=True)
                tmp = f.with_name(f.name + ".tmp")
                df.to_pickle(tmp)
                os.replace(tmp, f)
                ok = True
                break
            except Exception as e:
                time.sleep(0.8 + attempt * 1.5)
        status.append("ok" if ok else "FAIL")
    return code, status


def main():
    if FORCE:
        todo = list(SRC)
    else:
        todo = [c for c in SRC if not ((OUT_Q / f"{c}.pkl").exists() and (OUT_R / f"{c}.pkl").exists())]
    print(f"[{dt.datetime.now():%H:%M:%S}] 待拉 {len(todo)}/{len(SRC)} 只, workers={WORKERS}, "
          f"force={FORCE}, 区间 {START}~{END}", flush=True)
    t0 = time.time()
    done = 0
    fails = []
    with ThreadPoolExecutor(max_workers=WORKERS) as ex:
        futs = {ex.submit(fetch_one, c): c for c in todo}
        for fut in as_completed(futs):
            code, st = fut.result()
            done += 1
            if "FAIL" in st:
                fails.append(code)
            if done % 100 == 0 or done == len(todo):
                el = time.time() - t0
                rate = done / el if el else 0
                eta = (len(todo) - done) / rate / 60 if rate else 0
                print(f"[{dt.datetime.now():%H:%M:%S}] {done}/{len(todo)} "
                      f"({rate:.1f}/s) ETA {eta:.1f}min fails={len(fails)}", flush=True)
    (DATA / "_sina_v2_failures.json").write_text(json.dumps(fails, ensure_ascii=False))
    print(f"[{dt.datetime.now():%H:%M:%S}] DONE fails={len(fails)} {fails[:20]}", flush=True)


if __name__ == "__main__":
    main()
