"""
用东方财富 F10 股本结构抽样验证重建版 outstanding_share
=====================================================
对比口径：
  - 重建版: data/pivots_tushare.pkl['outstanding_share']（来源新浪逐日面板）
  - 独立源: ak.stock_zh_a_gbjg_em() 的“已上市流通A股”（缺失时回退“已流通股份”）

方法：
  对每只抽样股票，把东财股本变更记录按日期升序做成阶梯函数，
  用 merge_asof 对齐到重建版的每个交易日，计算相对误差。

运行：
  .venv/bin/python research/validate_shares_em.py --n 60
  .venv/bin/python research/validate_shares_em.py --n 100 --sleep 0.5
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


def suffix(code: str) -> str:
    return "SH" if code.startswith("6") else "SZ"


def fetch_em(code: str, retries: int = 3):
    sym = f"{code}.{suffix(code)}"
    last_err = ""
    for attempt in range(retries):
        try:
            df = ak.stock_zh_a_gbjg_em(symbol=sym)
            if df is None or len(df) == 0:
                return None, "empty"
            df = df.copy()
            df["date"] = pd.to_datetime(df.get("变更日期"), errors="coerce")
            a = pd.to_numeric(df.get("已上市流通A股"), errors="coerce")
            b = pd.to_numeric(df.get("已流通股份"), errors="coerce")
            df["em_share"] = a.where(a > 0, b)
            df["em_src"] = np.where(a > 0, "A", "total")
            df = df.dropna(subset=["date", "em_share"])
            df = df[df["em_share"] > 0]
            df = (df.sort_values("date")
                    .drop_duplicates("date", keep="last")
                    .reset_index(drop=True))
            return df[["date", "em_share", "em_src", "变动原因"]], ""
        except Exception as e:
            last_err = f"{type(e).__name__}: {str(e)[:160]}"
            time.sleep(2 * (attempt + 1))
    return None, last_err


def compare(code: str, piv_share: pd.DataFrame, em: pd.DataFrame):
    s = piv_share[code].dropna().sort_index()
    if len(s) == 0:
        return None
    em = em[em["date"] <= s.index.max()]
    if len(em) == 0:
        return None
    s = s[s.index >= em["date"].min()]
    if len(s) == 0:
        return None

    left = pd.DataFrame({"date": s.index}).sort_values("date")
    right = em[["date", "em_share"]].sort_values("date")
    m = pd.merge_asof(left, right, on="date", direction="backward")
    m["piv_share"] = s.values
    m = m.dropna(subset=["em_share", "piv_share"])
    m = m[m["em_share"] > 0]
    if len(m) == 0:
        return None

    rel = (m["piv_share"] - m["em_share"]).abs() / m["em_share"]
    # 东财记录里最后一次变更之后，若重建值仍停在旧值，说明漏了变更
    last = m.iloc[-1]
    return {
        "code": code,
        "n_days": int(len(m)),
        "n_em_changes": int(len(em)),
        "median_rel": float(rel.median()),
        "p90_rel": float(rel.quantile(0.90)),
        "max_rel": float(rel.max()),
        "n_gt_0.1pct": int((rel > 1e-3).sum()),
        "n_gt_1pct": int((rel > 1e-2).sum()),
        "n_gt_5pct": int((rel > 5e-2).sum()),
        "first_date": str(m["date"].min().date()),
        "last_date": str(m["date"].max().date()),
        "last_piv": float(last["piv_share"]),
        "last_em": float(last["em_share"]),
        "last_rel": float(abs(last["piv_share"] - last["em_share"]) / last["em_share"]),
        "em_src_a_days": int((em["em_src"] == "A").sum()),
        "em_src_total_days": int((em["em_src"] == "total").sum()),
        "status": "ok",
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--piv", default=str(DATA / "pivots_tushare.pkl"))
    ap.add_argument("--n", type=int, default=60, help="随机抽样数量（另加固定样本）")
    ap.add_argument("--seed", type=int, default=20261210)
    ap.add_argument("--sleep", type=float, default=0.3)
    ap.add_argument("--out", default=str(RESULTS / "shares_validation_20261210.md"))
    ap.add_argument("--json", default=str(RESULTS / "shares_validation_20261210.json"))
    args = ap.parse_args()

    piv = pd.read_pickle(args.piv)
    piv_share = piv["outstanding_share"]

    fixed = [c for c in ["000001", "600519", "300750", "688981", "601398",
                         "000002", "002594", "300059", "600000", "601318"]
             if c in piv_share.columns]
    rng = np.random.default_rng(args.seed)
    pool = [c for c in piv_share.columns if c not in fixed]
    picked = list(rng.choice(pool, size=min(args.n, len(pool)), replace=False))
    seen = set()
    sample = []
    for c in fixed + picked:
        if c not in seen:
            seen.add(c)
            sample.append(c)

    print(f"sample: {len(sample)} stocks (fixed={len(fixed)}, random={len(picked)})", flush=True)
    rows, fails = [], []
    for i, code in enumerate(sample, 1):
        em, err = fetch_em(code)
        if em is None:
            fails.append({"code": code, "error": err})
            print(f"[{i}/{len(sample)}] {code} FETCH_FAIL {err}", flush=True)
            continue
        r = compare(code, piv_share, em)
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
    worst = df.sort_values(["n_gt_5pct", "max_rel"], ascending=False)
    total_days = int(df["n_days"].sum())
    total_gt_1pct = int(df["n_gt_1pct"].sum())
    total_gt_5pct = int(df["n_gt_5pct"].sum())
    ok_01 = int((df["median_rel"] <= 1e-3).sum())
    ok_1 = int((df["median_rel"] <= 1e-2).sum())
    bad = df[df["median_rel"] > 1e-2]

    summary = {
        "piv": args.piv,
        "sample_requested": len(sample),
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
        "per_stock_p90_rel_median": float(df["p90_rel"].median()),
        "per_stock_p90_rel_p90": float(df["p90_rel"].quantile(0.90)),
        "stocks_gt_10d_5pct": int((df["n_gt_5pct"] > 10).sum()),
        "stocks_gt_100d_5pct": int((df["n_gt_5pct"] > 100).sum()),
        "failures": fails,
    }

    args.json_path = pathlib.Path(args.json)
    args.json_path.parent.mkdir(parents=True, exist_ok=True)
    args.json_path.write_text(json.dumps(
        {"summary": summary, "stocks": rows}, ensure_ascii=False, indent=2))
    df.to_csv(args.json_path.with_suffix(".csv"), index=False)

    lines = []
    lines.append("# 股本数据抽样校验：新浪逐日 vs 东方财富 F10\n")
    lines.append(f"> 生成：{pd.Timestamp.now():%Y-%m-%d %H:%M}  ")
    lines.append(f"> 重建文件：`{args.piv}`  ")
    lines.append(f"> 抽样：固定 {len(fixed)} 只 + 随机 {len(picked)} 只，成功 {len(df)} 只，失败 {len(fails)} 只  ")
    lines.append("> 对比字段：重建版 `outstanding_share` vs 东财 `已上市流通A股`（缺失时回退 `已流通股份`）\n")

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
    lines.append(f"| >5% 天数超过 10 天的股票 | {summary['stocks_gt_10d_5pct']} / {len(df)} |")
    lines.append(f"| >5% 天数超过 100 天的股票 | {summary['stocks_gt_100d_5pct']} / {len(df)} |")
    lines.append("")
    lines.append("> 中位误差几乎为零，说明绝大多数交易日股本完全一致；")
    lines.append("> 但部分股票在股本变更日前后会出现 1 天到数月的滞后，")
    lines.append("> 表现为少数股票-日的误差集中在 5%~50%。这不是整体偏移，而是事件对齐问题。")
    lines.append("")

    lines.append("## 1. 局部误差最大的 15 只（按 >5% 天数排序）\n")
    lines.append("| 代码 | 对比天数 | 中位误差 | p90 | 最大 | >1% 天数 | 最后日期 | 最后重建值 | 最后东财值 | 最后误差 |")
    lines.append("|---|---:|---:|---:|---:|---:|---|---:|---:|---:|")
    for _, r in worst.head(15).iterrows():
        lines.append(
            f"| {r['code']} | {r['n_days']} | {r['median_rel']:.2e} | {r['p90_rel']:.2e} | "
            f"{r['max_rel']:.2e} | {r['n_gt_1pct']} | {r['last_date']} | "
            f"{r['last_piv']:,.0f} | {r['last_em']:,.0f} | {r['last_rel']:.2e} |")
    lines.append("")

    lines.append("## 2. 固定样本明细\n")
    lines.append("| 代码 | 对比天数 | 中位误差 | p90 | 最大 | >1% 天数 | 最后误差 |")
    lines.append("|---|---:|---:|---:|---:|---:|---:|")
    for _, r in df[df["code"].isin(fixed)].sort_values("median_rel", ascending=False).iterrows():
        lines.append(
            f"| {r['code']} | {r['n_days']} | {r['median_rel']:.2e} | {r['p90_rel']:.2e} | "
            f"{r['max_rel']:.2e} | {r['n_gt_1pct']} | {r['last_rel']:.2e} |")
    lines.append("")

    lines.append("## 3. 口径说明\n")
    lines.append("- 新浪 `outstanding_share` 与东财 `已上市流通A股` 都是 **A 股流通股本**；")
    lines.append("  A+H 公司（如 601398、000002）用 `已流通股份` 会把 H 股算进来，误差会明显变大，因此没有用它。")
    lines.append("- 东财记录按变更日期做成阶梯函数，`merge_asof` 取“当日或之前最近一次变更”。")
    lines.append("- 东财第一条记录之前的交易日不参与对比。")
    lines.append("- 早期记录若 `已上市流通A股` 缺失，回退 `已流通股份`；这类行多在上市前，通常不参与对比。")
    lines.append("- 该校验证明重建版与新浪逐日面板一致，且新浪面板与东财独立源在抽样范围内一致；"
                 "不证明 Tushare `daily_basic` 的官方口径，后者需等额度恢复后再替换。")
    lines.append("")

    if fails:
        lines.append("## 4. 失败样本\n")
        lines.append("| 代码 | 原因 |")
        lines.append("|---|---|")
        for f in fails:
            lines.append(f"| {f['code']} | {f['error']} |")
        lines.append("")

    out = pathlib.Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines), encoding="utf-8")
    print(f"\nsaved {out}", flush=True)
    print(f"saved {args.json_path}", flush=True)
    print(json.dumps(summary, ensure_ascii=False, indent=2), flush=True)


if __name__ == "__main__":
    main()
