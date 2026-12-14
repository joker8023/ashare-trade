"""
使用新浪数据源补齐 pivots 尾部（2026-12-07 ~ 2026-12-09）
============================================================
基于干净的 2026-12-04 快照（data/pivots_sina_v2_20261204.pkl），
单次单通道从新浪拉取每只股票的 raw + qfq + outstanding_share（2026-12-04 ~ 2026-12-09）：
  - 历史（<= 2026-12-04）保持不变；
  - 用 2026-12-04 重叠日检查是否发生除权除息，若有除权则按 q_old/q_new 连续校准；
  - 写入 data/pivots_sina_v2_20261209.pkl，并同步覆盖 pivots_2020_clean.pkl 与 pivots_sina_v2.pkl；
  - 指数 000852 同步用新浪 sh000852 更新至 2026-12-09。
"""
import datetime as dt
import json
import os
import shutil
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import akshare as ak
import akshare.stock.stock_zh_a_sina as sm
import numpy as np
import pandas as pd
import requests

BASE = Path(__file__).resolve().parents[1]
os.chdir(BASE)
sys.path.insert(0, str(BASE))

DATA = BASE / "data"
CACHE = BASE / "results" / "_cache"
TAIL_CACHE = DATA / "_sina_tail_1209"
TAIL_CACHE.mkdir(exist_ok=True)

BASE_PIV = DATA / "pivots_sina_v2_20261204.pkl"
WORKERS = int(os.getenv("WORKERS", "10"))
START = "20261204"
END = "20261209"
TARGET_DATES = pd.to_datetime(["2026-12-07", "2026-12-08", "2026-12-09"])

_TLS = threading.local()


def _sess():
    if not hasattr(_TLS, "s"):
        _TLS.s = requests.Session()
    return _TLS.s


def sym_of(code: str) -> str:
    return ("sh" if code.startswith("6") else "sz") + code


def fetch_both_fast(sym: str, start: str = START, end: str = END):
    sess = _sess()
    r = sess.get(sm.zh_sina_a_stock_hist_url.format(sym), timeout=15)
    r.raise_for_status()
    js_code = sm.py_mini_racer.MiniRacer()
    js_code.eval(sm.hk_js_decode)
    dict_list = js_code.call("d", r.text.split("=")[1].split(";")[0].replace('"', ""))
    data_df = pd.DataFrame(dict_list)
    data_df.index = pd.to_datetime(pd.to_datetime(data_df["date"], errors="coerce").dt.date)
    for col in ("date", "prevclose", "postVol", "postAmt"):
        if col in data_df.columns:
            del data_df[col]
    data_df = data_df.astype("float")

    r2 = sess.get(sm.zh_sina_a_stock_amount_url.format(sym, sym), timeout=15)
    r2.raise_for_status()
    amt_json = sm.demjson.decode(r2.text[r2.text.find("["):r2.text.rfind("]") + 1])
    amt_df = pd.DataFrame(amt_json)
    amt_df.columns = ["date", "outstanding_share"]
    amt_df.index = pd.to_datetime(amt_df["date"])
    del amt_df["date"]

    base = pd.merge(data_df, amt_df, left_index=True, right_index=True, how="outer").ffill().astype(float)
    base["outstanding_share"] = base["outstanding_share"] * 10000.0

    s_ts, e_ts = pd.Timestamp(start), pd.Timestamp(end)
    # 按日期索引去重，不能按 OHLCV 去重：连续两天 OHLCV 相同是合法行情，会被误删。
    raw = base.loc[s_ts:e_ts].copy()
    raw = raw[~raw.index.duplicated(keep="last")]
    for col in ("open", "high", "low", "close"):
        raw[col] = raw[col].round(2)

    r3 = sess.get(sm.zh_sina_a_stock_qfq_url.format(sym), timeout=15)
    r3.raise_for_status()
    txt3 = r3.text
    qfq_data = eval(txt3.split("=")[1].split("\n")[0])["data"]
    if qfq_data:
        qfq_df = pd.DataFrame(qfq_data)
        qfq_df.columns = ["date", "qfq_factor"]
        qfq_df.index = pd.to_datetime(qfq_df["date"])
        del qfq_df["date"]
        qfq = pd.merge(base, qfq_df, left_index=True, right_index=True, how="outer").ffill().astype(float)
        qfq = qfq.dropna()
        qfq = qfq[~qfq.index.duplicated(keep="last")]
        for col in ("open", "high", "low", "close"):
            qfq[col] = (qfq[col] / qfq["qfq_factor"]).round(2)
        qfq = qfq.loc[s_ts:e_ts]
    else:
        qfq = raw.copy()
    return raw, qfq


def fetch_one(code: str):
    f = TAIL_CACHE / f"{code}.pkl"
    if f.exists() and f.stat().st_size > 100:
        return code, "skip"
    sym = sym_of(code)
    for attempt in range(4):
        try:
            raw, qfq = fetch_both_fast(sym)
            if len(raw) == 0 or len(qfq) == 0:
                raise ValueError("empty")
            out = {
                "raw_close": raw["close"],
                "outstanding_share": raw["outstanding_share"],
                "qfq": qfq[["open", "high", "low", "close", "volume", "amount"]],
            }
            tmp = f.with_name(f.name + ".tmp")
            pd.to_pickle(out, tmp)
            os.replace(tmp, f)
            return code, "ok"
        except Exception:
            time.sleep(0.5 + attempt * 1.2)
    return code, "FAIL"


def main():
    print("loading base 2026-12-04 pivots ...", flush=True)
    piv = pd.read_pickle(BASE_PIV)
    close = piv["close"]
    codes = list(close.columns)
    last_dt = close.index.max()
    assert str(last_dt.date()) == "2026-12-04", f"unexpected base last_dt: {last_dt}"

    todo = [c for c in codes if not (TAIL_CACHE / f"{c}.pkl").exists()]
    print(f"[{dt.datetime.now():%H:%M:%S}] fetching Sina tail for {len(todo)}/{len(codes)} stocks (workers={WORKERS})...", flush=True)
    t0 = time.time()
    done = 0
    fails = []
    if todo:
        with ThreadPoolExecutor(max_workers=WORKERS) as ex:
            futs = {ex.submit(fetch_one, c): c for c in todo}
            for fut in as_completed(futs):
                code, st = fut.result()
                done += 1
                if st == "FAIL":
                    fails.append(code)
                if done % 250 == 0 or done == len(todo):
                    el = time.time() - t0
                    rate = done / el if el else 0
                    eta = (len(todo) - done) / rate / 60 if rate else 0
                    print(f"[{dt.datetime.now():%H:%M:%S}] {done}/{len(todo)} ({rate:.1f}/s) ETA {eta:.1f}min fails={len(fails)}", flush=True)
    if fails:
        (DATA / "_sina_tail_1209_fails.json").write_text(json.dumps(fails))
        print("WARN fails:", len(fails), fails[:20], flush=True)

    # Assemble tail DataFrames
    tail = {}
    for col in ["open", "high", "low", "close", "volume", "amount", "raw_close", "outstanding_share"]:
        tail[col] = pd.DataFrame(np.nan, index=TARGET_DATES, columns=codes, dtype=np.float32)

    q_old_1204 = close.loc[last_dt]
    ex_div_adj = 0
    adj_codes = []
    for code in codes:
        f = TAIL_CACHE / f"{code}.pkl"
        if not f.exists():
            continue
        obj = pd.read_pickle(f)
        qfq = obj["qfq"]
        rc = obj["raw_close"]
        os_s = obj["outstanding_share"]

        # Check 2026-12-04 overlap continuity
        scale = 1.0
        if last_dt in qfq.index and pd.notna(q_old_1204.get(code)) and qfq.loc[last_dt, "close"] > 0:
            q_new_04 = float(qfq.loc[last_dt, "close"])
            q_old_04 = float(q_old_1204[code])
            ratio = q_old_04 / q_new_04
            # 新浪 qfq 价格是 2 位小数，低价股 1 分钱就对应 0.2%~0.5% 的比值噪声。
            # 用价格感知阈值，不能固定 0.5%，否则真实小额除息会被漏掉并在尾部形成接缝。
            tol = max(5e-4, 0.02 / min(q_old_04, q_new_04))
            if abs(ratio - 1.0) > tol:
                scale = ratio
                ex_div_adj += 1
                adj_codes.append((code, round(ratio, 6)))

        for d in TARGET_DATES:
            if d in qfq.index:
                row = qfq.loc[d]
                for col in ["open", "high", "low", "close"]:
                    val = float(row[col]) * scale
                    if np.isfinite(val) and val > 0:
                        tail[col].loc[d, code] = np.float32(val)
                tail["volume"].loc[d, code] = np.float32(float(row["volume"]))
                tail["amount"].loc[d, code] = np.float32(float(row["amount"]))
            if d in rc.index:
                v_rc = float(rc.loc[d])
                if np.isfinite(v_rc) and v_rc > 0:
                    tail["raw_close"].loc[d, code] = np.float32(v_rc)
            if d in os_s.index:
                v_os = float(os_s.loc[d])
                if np.isfinite(v_os) and v_os > 0:
                    tail["outstanding_share"].loc[d, code] = np.float32(v_os)

    mktcap = tail["raw_close"].astype("float64") * tail["outstanding_share"].astype("float64")
    tail["mktcap"] = mktcap.where(mktcap > 0).astype(np.float32)

    new = {}
    for k in ["open", "high", "low", "close", "volume", "amount", "raw_close", "outstanding_share", "mktcap"]:
        new[k] = pd.concat([piv[k], tail[k]], axis=0).sort_index()
        new[k] = new[k][~new[k].index.duplicated(keep="last")]
    new["shares"] = piv["shares"]

    print(f"ex-dividend continuity adjustments: {ex_div_adj}", flush=True)
    print(f"  adjusted codes: {adj_codes[:40]}", flush=True)
    print("tail non-null close counts:", new["close"].tail(4).notna().sum(axis=1).to_dict(), flush=True)
    for code in ["688060", "688420", "688092", "688466"]:
        s = new["close"][code].loc[last_dt:]
        print(code, {str(k.date()): round(float(v), 3) for k, v in s.items()})

    out_snap = DATA / "pivots_sina_v2_20261209.pkl"
    pd.to_pickle(new, out_snap)
    shutil.copy2(out_snap, DATA / "pivots_2020_clean.pkl")
    shutil.copy2(out_snap, DATA / "pivots_sina_v2.pkl")
    print("updated pivots_sina_v2_20261209.pkl, pivots_2020_clean.pkl, pivots_sina_v2.pkl", flush=True)

    # 同步长表，避免 ashare_daily_sina_v2.pkl 停留在旧日期（两套数据不一致）
    long_f = DATA / "ashare_daily_sina_v2.pkl"
    if long_f.exists():
        long = pd.read_pickle(long_f)
        last_long = long["date"].max()
        add_dates = [d for d in new["close"].index if d > last_long]
        if add_dates:
            frames = []
            for d in add_dates:
                df = pd.DataFrame({
                    "date": d,
                    "open": new["open"].loc[d].to_numpy(dtype="float64"),
                    "high": new["high"].loc[d].to_numpy(dtype="float64"),
                    "low": new["low"].loc[d].to_numpy(dtype="float64"),
                    "close": new["close"].loc[d].to_numpy(dtype="float64"),
                    "volume": new["volume"].loc[d].to_numpy(dtype="float64"),
                    "amount": new["amount"].loc[d].to_numpy(dtype="float64"),
                    "outstanding_share": new["outstanding_share"].loc[d].to_numpy(dtype="float64"),
                    "code": new["close"].columns.to_numpy(),
                    "raw_close": new["raw_close"].loc[d].to_numpy(dtype="float64"),
                })
                frames.append(df[df["close"].notna()])
            add = pd.concat(frames, ignore_index=True)
            long = pd.concat([long, add], ignore_index=True)
            long = long.drop_duplicates(subset=["code", "date"], keep="last")
            long = long.sort_values(["date", "code"]).reset_index(drop=True)
            long.to_pickle(long_f)
            print(f"updated {long_f.name}: +{len(add)} rows, {len(long):,} rows, "
                  f"{long['date'].min().date()} ~ {long['date'].max().date()}", flush=True)
        else:
            print(f"{long_f.name} already up to date ({last_long.date()})", flush=True)

    # Ensure 000852 index matches Sina sh000852 through 2026-12-09
    idx_df = ak.stock_zh_index_daily(symbol="sh000852")
    idx_df["date"] = pd.to_datetime(idx_df["date"])
    s = idx_df.sort_values("date").set_index("date")["close"].astype(float).loc[pd.Timestamp("2026-12-04"):pd.Timestamp("2026-12-09")]
    idx_f = CACHE / "index_000852.pkl"
    old_idx = pd.read_pickle(idx_f)
    idx_new = pd.concat([old_idx, s])
    idx_new = idx_new[~idx_new.index.duplicated(keep="last")].sort_index()
    idx_new.to_pickle(idx_f)
    print("index_000852 updated:", idx_new.index.min().date(), "~", idx_new.index.max().date(), flush=True)


if __name__ == "__main__":
    main()
