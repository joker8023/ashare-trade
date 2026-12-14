"""
用巨潮资讯官方股本变动数据校验重建版 outstanding_share
=====================================================
口径：
  - 重建版: data/pivots_tushare.pkl['outstanding_share']
  - 官方源: ak.stock_share_change_cninfo() 的“人民币普通股”（A 股流通股本，单位：万股）
  - 统一乘 1e4 换算成股

运行：
  .venv/bin/python research/validate_shares_cninfo.py --n 20
"""
import argparse
import json
import pathlib
import time
import warnings

import numpy as np
import pandas as pd

warnings.filterwarnings("ignore")

import akshare as ak

BASE = pathlib.Path(__file__).resolve().parents[1]
DATA = BASE / "data"
RESULTS = BASE / "results"


def fetch_cninfo(code: str, retries: int = 3):
    last = ""
    for attempt in range(retries):
        try:
            df = ak.stock_share_change_cninfo(symbol=code, start_date="19900101",
                                              end_date="20261210")
            if df is None or len(df) == 0:
                return None, "empty"
            df = df.copy()
            df["date"] = pd.to_datetime(df.get("变动日期"), errors="coerce")
            a = pd.to_numeric(df.get("人民币普通股"), errors="coerce")
            b = pd.to_numeric(df.get("已流通股份"), errors="coerce")
            df["cn_share"] = (a.where(a > 0, b) * 1e4)
            df["cn_src"] = np.where(a > 0, "A", "total")
            df = df.dropna(subset=["date", "cn_share"])
            df = (df[df["cn_share"] > 0]
                  .sort_values("date")
                  .drop_duplicates("date", keep="last")
                  .reset_index(drop=True))
            return df[["date", "cn_share", "cn_src", "变动原因"]], ""
        except Exception as e:
            last = f"{type(e).__name__}: {str(e)[:160]}"
            time.sleep(2 * (attempt + 1))
    return None, last


def compare(code: str, piv_share: pd.DataFrame, cn: pd.DataFrame):
    s = piv_share[code].dropna().sort_index()
    if len(s) == 0:
        return None
    cn = cn[cn["date"] <= s.index.max()]
    if len(cn) == 0:
        return None
    s = s[s.index >= cn["date"].min()]
    if len(s) == 0:
        return None

    left = pd.DataFrame({"date": s.index}).sort_values("date")
    right = cn[["date", "cn_share"]].sort_values("date")
    m = pd.merge_asof(left, right, on="date", direction="backward")
    m["piv_share"] = s.values
    m = m.dropna(subset=["cn_share", "piv_share"])
    m = m[m["cn_share"] > 0]
    if len(m) == 0:
        return None

    rel = (m["piv_share"] - m["cn_share"]).abs() / m["cn_share"]
    last = m.iloc[-1]
    return {
        "code": code,
        "n_days": int(len(m)),
        "n_cn_changes": int(len(cn)),
        "median_rel": float(rel.median()),
        "p90_rel": float(rel.quantile(0.90)),
        "max_rel": float(rel.max()),
        "n_gt_0.1pct": int((rel > 1e-3).sum()),
        "n_gt_1pct": int((rel > 1e-2).sum()),
        "n_gt_5pct": int((rel > 5e-2).sum()),
        "first_date": str(m["date"].min().date()),
        "last_date": str(m["date"].max().date()),
        "last_piv": float(last["piv_share"]),
        "last_cn": float(last["cn_share"]),
        "last_rel": float(abs(last["piv_share"] - last["cn_share"]) / last["cn_share"]),
        "status": "ok",
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--piv", default=str(DATA / "pivots_tushare.pkl"))
    ap.add_argument("--n", type=int, default=20)
    ap.add_argument("--sleep", type=float, default=0.3)
    ap.add_argument("--out", default=str(RESULTS / "shares_validation_cninfo_20261210.md"))
    ap.add_argument("--json", default=str(RESULTS / "shares_validation_cninfo_20261210.json"))
    args = ap.parse_args()

    piv = pd.read_pickle(args.piv)
    piv_share = piv["outstanding_share"]

    fixed = [c for c in ["000001", "600519", "300750", "688981", "601398",
                         "000002", "002594", "300059", "600000", "601318",
                         "600036", "601166", "000651", "000333", "002415",
                         "300124", "688111", "600276", "601012", "603259"]
             if c in piv_share.columns]
    sample = fixed[: args.n]

    print(f"sample: {len(sample)} stocks", flush=True)
    rows, fails = [], []
    for i, code in enumerate(sample, 1):
        cn, err = fetch_cninfo(code)
        if cn is None:
            fails.append({"code": code, "error": err})
            print(f"[{i}/{len(sample)}] {code} FETCH_FAIL {err}", flush=True)
            continue
        r = compare(code, piv_share, cn)
        if r is None:
            fails.append({"code": code, "error": "no overlapping days"})
            print(f"[{i}/{len(sample)}] {code} NO_OVERLAP", flush=True)
            continue
        rows.append(r)
        print(f"[{i}/{len(sample)}] {code} days={r['n_days']:>4} "
              f"med={r['median_rel']:.2e} p90={r['p90_rel']:.2e} "
              f"max={r['max_rel']:.2e}", flush=True)
        time.sleep(args.sleep)

    df = pd.DataFrame(rows)
    if len(df) == 0:
        raise SystemExit("no valid comparisons")
    df = df.sort_values("median_rel", ascending=False).reset_index(drop=True)

    total_days = int(df["n_days"].sum())
    total_gt_1pct = int(df["n_gt_1pct"].sum())
    total_gt_5pct = int(df["n_gt_5pct"].sum())
    ok_01 = int((df["median_rel"] <= 1e-3).sum())
    ok_1 = int((df["median_rel"] <= 1e-2).sum())
    bad = df[df["median_rel"] > 1e-2]

    summary = {
        "piv": args.piv,
        "sample": len(sample),
        "n_success": int(len(df)),
        "n_fail": len(fails),
        "total_compared_days": total_days,
        "stocks_median_le_0.1pct": ok_01,
        "stocks_median_le_1pct": ok_1,
        "stocks_median_gt_1pct": int(len(bad)),
        "days_rel_gt_1pct": total_gt_1pct,
        "days_rel_gt_5pct": total_gt_5pct,
        "per_stock_median_rel_median": float(df["median_rel"].median()),
        "per_stock_median_rel_p90": float(df["median_rel"].quantile(0.90)),
        "per_stock_median_rel_max": float(df["median_rel"].max()),
        "failures": fails,
    }

    pathlib.Path(args.json).write_text(json.dumps(
        {"summary": summary, "stocks": rows}, ensure_ascii=False, indent=2))
    df.to_csv(pathlib.Path(args.json).with_suffix(".csv"), index=False)

    lines = []
    lines.append("# 股本数据校验：重建版 vs 巨潮资讯官方股本变动\n")
    lines.append(f"> 生成：{pd.Timestamp.now():%Y-%m-%d %H:%M}  ")
    lines.append(f"> 重建文件：`{args.piv}`  ")
    lines.append(f"> 抽样：{len(sample)} 只，成功 {len(df)} 只，失败 {len(fails)} 只  ")
    lines.append("> 对比字段：`outstanding_share` vs 巨潮 `人民币普通股 × 1e4`（缺失时回退 `已流通股份 × 1e4`）\n")

    lines.append("## 0. 结论\n")
    lines.append("| 指标 | 结果 |")
    lines.append("|---|---|")
    lines.append(f"| 成功校验股票 | **{len(df)}** / {len(sample)} |")
    lines.append(f"| 逐股中位相对误差 ≤ 0.1% | **{ok_01}** / {len(df)} |")
    lines.append(f"| 逐股中位相对误差 ≤ 1% | **{ok_1}** / {len(df)} |")
    lines.append(f"| 逐股中位相对误差 > 1% | **{len(bad)}** / {len(df)} |")
    lines.append(f"| 总对比交易日 | {total_days:,} |")
    lines.append(f"| 单日相对误差 > 1% 的交易日 | {total_gt_1pct:,} ({total_gt_1pct / total_days:.3%}) |")
    lines.append(f"| 单日相对误差 > 5% 的交易日 | {total_gt_5pct:,} ({total_gt_5pct / total_days:.3%}) |")
    lines.append(f"| 逐股中位误差的中位数 | {summary['per_stock_median_rel_median']:.2e} |")
    lines.append(f"| 逐股中位误差的 p90 | {summary['per_stock_median_rel_p90']:.2e} |")
    lines.append(f"| 逐股中位误差的最大值 | {summary['per_stock_median_rel_max']:.2e} |")
    lines.append("")

    lines.append("## 1. 逐股明细\n")
    lines.append("| 代码 | 对比天数 | 中位误差 | p90 | 最大 | >1% 天数 | 最后日期 | 最后重建值 | 最后官方值 | 最后误差 |")
    lines.append("|---|---:|---:|---:|---:|---:|---|---:|---:|---:|")
    for _, r in df.iterrows():
        lines.append(
            f"| {r['code']} | {r['n_days']} | {r['median_rel']:.2e} | {r['p90_rel']:.2e} | "
            f"{r['max_rel']:.2e} | {r['n_gt_1pct']} | {r['last_date']} | "
            f"{r['last_piv']:,.0f} | {r['last_cn']:,.0f} | {r['last_rel']:.2e} |")
    lines.append("")

    lines.append("## 2. 口径说明\n")
    lines.append("- 巨潮 `人民币普通股` 是 A 股流通股本，单位万股；乘 1e4 后与重建版比较。")
    lines.append("- `已流通股份` 可能含 H/B 股，仅在 `人民币普通股` 缺失时回退，且多出现在早期。")
    lines.append("- 官方记录按变更日期做阶梯函数，`merge_asof` 取当日或之前最近一次变更。")
    lines.append("- 官方第一条记录之前的交易日不参与对比。")
    lines.append("")

    if fails:
        lines.append("## 3. 失败样本\n")
        lines.append("| 代码 | 原因 |")
        lines.append("|---|---|")
        for f in fails:
            lines.append(f"| {f['code']} | {f['error']} |")
        lines.append("")

    pathlib.Path(args.out).write_text("\n".join(lines), encoding="utf-8")
    print(f"\nsaved {args.out}", flush=True)
    print(f"saved {args.json}", flush=True)
    print(json.dumps(summary, ensure_ascii=False, indent=2), flush=True)


if __name__ == "__main__":
    main()
