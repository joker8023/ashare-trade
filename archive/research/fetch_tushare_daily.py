"""
用 Tushare daily 全量拉取 2010-01-04 ~ 2026-12-09 的 A 股日线
============================================================
只调用 `pro.daily(trade_date=...)`（按交易日一次返回全市场），不调用限频的 adj_factor。
输出按日期缓存到 data/_tushare_daily_cache/<YYYYMMDD>.pkl，可断点续跑。

qfq 在 build_tushare_pivots.py 中用 close/pre_close 反向链式生成：
  Q_T = close_T
  Q_t = Q_{t+1} * pre_close_{t+1} / close_{t+1}
这是标准前复权定义，不需要 adj_factor（pre_close 已含除权调整）。

运行：
  .venv/bin/python research/fetch_tushare_daily.py
  .venv/bin/python research/fetch_tushare_daily.py --start 20100101 --end 20261209
"""
import argparse
import json
import os
import pathlib
import time
from datetime import datetime

import pandas as pd
import tushare as ts

BASE = pathlib.Path(__file__).resolve().parents[1]
CACHE = BASE / "data" / "_tushare_daily_cache"
CACHE.mkdir(parents=True, exist_ok=True)
PROGRESS = CACHE / "_progress.json"
CAL = CACHE / "trade_cal.pkl"


def token():
    txt = (BASE / ".env").read_text()
    return txt.split("TUSHARE_TOKEN=")[1].split()[0].strip().strip('"').strip("'")


def load_progress():
    if PROGRESS.exists():
        try:
            return json.loads(PROGRESS.read_text())
        except Exception:
            pass
    return {"done": [], "empty": [], "failed": []}


def save_progress(p):
    tmp = PROGRESS.with_suffix(".tmp")
    tmp.write_text(json.dumps(p, ensure_ascii=False))
    os.replace(tmp, PROGRESS)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="20100101")
    ap.add_argument("--end", default="20261209")
    ap.add_argument("--sleep", type=float, default=0.12)
    args = ap.parse_args()

    pro = ts.pro_api(token())
    if CAL.exists():
        cal_dates = pd.read_pickle(CAL)
        print(f"loaded cached trade calendar: {len(cal_dates)} dates", flush=True)
    else:
        try:
            cal = pro.trade_cal(exchange="SSE", start_date="20100101", end_date="20261209", is_open="1")
            cal_dates = pd.to_datetime(cal["cal_date"].astype(str))
            cal_dates = pd.Series(sorted(cal_dates.dt.strftime("%Y%m%d").unique()))
            pd.to_pickle(cal_dates, CAL)
            print(f"fetched trade calendar: {len(cal_dates)} dates", flush=True)
        except Exception as e:
            # trade_cal 也限频；用已核验的新浪 pivots 交易日作为交易所日历兜底
            print(f"trade_cal failed ({str(e)[:80]}), fallback to Sina pivot calendar", flush=True)
            piv = pd.read_pickle(BASE / "data" / "pivots_sina_v2_20261209.pkl")
            cal_dates = pd.Series(piv["close"].index.strftime("%Y%m%d"))
            pd.to_pickle(cal_dates, CAL)
    s, e = str(args.start), str(args.end)
    dates = sorted([d for d in cal_dates.astype(str).tolist() if s <= d <= e])
    print(f"[{datetime.now():%H:%M:%S}] trade days: {len(dates)} ({dates[0]} ~ {dates[-1]})", flush=True)

    prog = load_progress()
    done = set(prog.get("done", []))
    empty = set(prog.get("empty", []))
    failed = set(prog.get("failed", []))
    todo = [d for d in dates if d not in done and d not in empty]
    print(f"cached done={len(done)} empty={len(empty)} todo={len(todo)}", flush=True)

    t0 = time.time()
    for i, ds in enumerate(todo, 1):
        f = CACHE / f"{ds}.pkl"
        if f.exists() and f.stat().st_size > 500:
            done.add(ds)
            continue
        ok = False
        for attempt in range(3):
            try:
                df = pro.daily(trade_date=ds)
                if df is None or len(df) == 0:
                    empty.add(ds)
                    pd.to_pickle(pd.DataFrame(), f)
                    ok = True
                    break
                keep = [c for c in ["ts_code", "trade_date", "open", "high", "low", "close",
                                    "pre_close", "change", "pct_chg", "vol", "amount"] if c in df.columns]
                df = df[keep].copy()
                tmp = f.with_name(f.name + ".tmp")
                pd.to_pickle(df, tmp)
                os.replace(tmp, f)
                done.add(ds)
                ok = True
                break
            except Exception as e:
                msg = str(e)
                if "频率超限" in msg or "每小时" in msg or "每分钟" in msg:
                    wait = 20 if "每分钟" in msg else 70
                    print(f"[{datetime.now():%H:%M:%S}] {ds} rate limited, sleep {wait}s: {msg[:200]}", flush=True)
                    time.sleep(wait)
                elif "没有接口" in msg or "权限" in msg:
                    print(f"[{datetime.now():%H:%M:%S}] NO PERMISSION: {msg[:120]}", flush=True)
                    failed.add(ds)
                    save_progress({"done": sorted(done), "empty": sorted(empty), "failed": sorted(failed)})
                    return
                else:
                    print(f"[{datetime.now():%H:%M:%S}] {ds} ERR attempt {attempt+1}: {msg[:120]}", flush=True)
                    time.sleep(2 + attempt * 2)
        if not ok:
            failed.add(ds)
        if i % 100 == 0 or i == len(todo):
            el = time.time() - t0
            rate = i / el if el else 0
            eta = (len(todo) - i) / rate / 60 if rate else 0
            save_progress({"done": sorted(done), "empty": sorted(empty), "failed": sorted(failed)})
            print(f"[{datetime.now():%H:%M:%S}] {i}/{len(todo)} ({rate:.1f}/s) "
                  f"done={len(done)} empty={len(empty)} failed={len(failed)} ETA={eta:.1f}min", flush=True)
        time.sleep(args.sleep)

    save_progress({"done": sorted(done), "empty": sorted(empty), "failed": sorted(failed)})
    print(f"[{datetime.now():%H:%M:%S}] DONE done={len(done)} empty={len(empty)} failed={len(failed)}", flush=True)


if __name__ == "__main__":
    main()
