"""
把东方财富 F10 股本变更缓存拼成逐日面板
=====================================
输入：data/_em_share_history/<code>.pkl（research/fetch_em_share_history.py 产出）
输出：data/em_share_panel.pkl（日期 x 代码，A 股流通股本，单位：股）

规则：
  - 每个交易日取“当日或之前最近一次”股本变更记录
  - 首次变更记录之前留 NaN（由 build_tushare_pivots.py 在长表内 bfill）
  - 只保留 >0 的值

运行：
  .venv/bin/python research/build_em_share_panel.py
"""
import argparse
import json
import pathlib

import numpy as np
import pandas as pd

BASE = pathlib.Path(__file__).resolve().parents[1]
DATA = BASE / "data"
CACHE = DATA / "_em_share_history"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--piv", default=str(DATA / "pivots_tushare.pkl"))
    ap.add_argument("--out", default=str(DATA / "em_share_panel.pkl"))
    ap.add_argument("--json", default=str(BASE / "results" / "em_share_panel_20261210.json"))
    args = ap.parse_args()

    piv = pd.read_pickle(args.piv)
    close = piv["close"]
    dates = close.index
    codes = list(close.columns)
    arr = np.full((len(dates), len(codes)), np.nan, dtype=np.float32)
    arr_is_a = np.zeros((len(dates), len(codes)), dtype=bool)
    missing, empty = [], []
    n_rows = 0

    for j, code in enumerate(codes):
        f = CACHE / f"{code}.pkl"
        if not f.exists():
            missing.append(code)
            continue
        df = pd.read_pickle(f)
        if df is None or len(df) == 0:
            empty.append(code)
            continue
        d = pd.to_datetime(df["date"]).to_numpy()
        v = df["em_share"].to_numpy(dtype=np.float64)
        is_a = (df["em_src"].to_numpy() == "A")
        order = np.argsort(d, kind="stable")
        d, v, is_a = d[order], v[order], is_a[order]
        idx = np.searchsorted(d, dates.to_numpy(), side="right") - 1
        valid = idx >= 0
        arr[valid, j] = v[idx[valid]]
        arr_is_a[valid, j] = is_a[idx[valid]]
        n_rows += len(df)

    # 只有“已上市流通A股”记录才算有效 A 股流通股本；
    # “上市前股本/总股本”记录不能用于上市后的市值，先置 NaN。
    panel = pd.DataFrame(arr, index=dates, columns=codes)
    panel = panel.where(panel > 0)
    is_a = pd.DataFrame(arr_is_a, index=dates, columns=codes)
    panel = panel.where(is_a)
    panel.index.name = "date"
    panel.columns.name = "code"
    pd.to_pickle(panel, DATA / "em_share_panel_raw.pkl")

    # 东财首条“已上市流通A股”记录之前（IPO 初期或首个解禁日），
    # 直接 bfill 会把解禁后的股本倒灌到上市初期（300633/300666 会差 4~9 倍）。
    # 因此这段区间回退新浪逐日面板；首条 A 股记录之后完全用东财事件值。
    sina_path = DATA / "pivots_sina_v2.pkl"
    fallback_days = 0
    fallback_stocks = 0
    if sina_path.exists():
        s = pd.read_pickle(sina_path)["outstanding_share"].astype("float64")
        s = s.reindex(index=panel.index, columns=panel.columns)
        fallback = panel.isna() & s.notna()
        fallback_days = int(fallback.sum().sum())
        fallback_stocks = int(fallback.any(axis=0).sum())
        panel = panel.where(panel.notna(), s)
        panel = panel.where(panel > 0)
    pd.to_pickle(panel, args.out)

    nu = panel.nunique()
    summary = {
        "piv": args.piv,
        "out": args.out,
        "dates": int(len(dates)),
        "codes": int(len(codes)),
        "cached": int(len(codes) - len(missing) - len(empty)),
        "missing": len(missing),
        "empty": len(empty),
        "em_rows_total": int(n_rows),
        "nonnull": int(panel.notna().sum().sum()),
        "nonnull_pct": float(panel.notna().sum().sum() / panel.size),
        "sina_fallback_days": fallback_days,
        "sina_fallback_stocks": fallback_stocks,
        "stocks_gt1_unique": int((nu > 1).sum()),
        "median_unique": float(nu.median()),
        "max_unique": int(nu.max()),
        "missing_codes_sample": missing[:30],
        "empty_codes_sample": empty[:30],
    }

    # 与新浪逐日面板对比（说明差异来源，不作真值判定）
    sina_path = DATA / "pivots_sina_v2.pkl"
    if sina_path.exists():
        s = pd.read_pickle(sina_path)["outstanding_share"].astype("float64")
        common_d = panel.index.intersection(s.index)
        common_c = panel.columns.intersection(s.columns)
        a = panel.loc[common_d, common_c].astype("float64")
        b = s.loc[common_d, common_c]
        mask = a.notna() & b.notna()
        rel = ((a - b).abs() / b).where(mask).stack()
        summary["vs_sina"] = {
            "common_obs": int(mask.sum().sum()),
            "median_rel": float(rel.median()),
            "p90_rel": float(rel.quantile(0.90)),
            "p99_rel": float(rel.quantile(0.99)),
            "max_rel": float(rel.max()),
            "obs_gt_1pct": int((rel > 1e-2).sum()),
            "obs_gt_5pct": int((rel > 5e-2).sum()),
        }
        per = ((a - b).abs() / b).where(mask).median(axis=0)
        per = per.dropna().sort_values(ascending=False)
        summary["vs_sina"]["worst_stocks"] = [
            {"code": c, "median_rel": float(v)} for c, v in per.head(20).items()
        ]

    pathlib.Path(args.json).parent.mkdir(parents=True, exist_ok=True)
    pathlib.Path(args.json).write_text(json.dumps(summary, ensure_ascii=False, indent=2))
    print(json.dumps(summary, ensure_ascii=False, indent=2), flush=True)
    print(f"\nsaved {args.out}", flush=True)
    print(f"saved {args.json}", flush=True)


if __name__ == "__main__":
    main()
