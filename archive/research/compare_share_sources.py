"""
比较三种股本口径对 F1 选股池（2%~15% 流通市值分位）的影响
=========================================================
口径：
  static: data/pivots_tushare_static_shares.pkl（最新静态股本）
  sina:   data/pivots_tushare_sina_shares.pkl（新浪逐日面板）
  em:     data/pivots_tushare_em_shares.pkl（东财 F10 事件面板）

价格、成交额、因子完全相同，只替换 mktcap，观察分位池的重合度。

运行：
  .venv/bin/python research/compare_share_sources.py
"""
import argparse
import json
import pathlib

import numpy as np
import pandas as pd

BASE = pathlib.Path(__file__).resolve().parents[1]
DATA = BASE / "data"
RESULTS = BASE / "results"


def band_codes(piv, d, close, adv20, seasoned, lo=0.02, hi=0.15, min_adv=5e6):
    mktcap = piv["mktcap"].loc[d]
    valid = close.notna() & (adv20 > min_adv) & seasoned & mktcap.notna()
    cp = mktcap.where(valid)
    qlo = cp.quantile(lo)
    qhi = cp.quantile(hi)
    return valid & (cp >= qlo) & (cp <= qhi)


def jaccard(a: pd.Series, b: pd.Series):
    sa, sb = set(a[a].index), set(b[b].index)
    if not sa and not sb:
        return 1.0
    return len(sa & sb) / len(sa | sb)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--static", default=str(DATA / "pivots_tushare_static_shares.pkl"))
    ap.add_argument("--sina", default=str(DATA / "pivots_tushare_sina_shares.pkl"))
    ap.add_argument("--em", default=str(DATA / "pivots_tushare_em_shares.pkl"))
    ap.add_argument("--out", default=str(RESULTS / "share_source_impact_20261210.md"))
    ap.add_argument("--json", default=str(RESULTS / "share_source_impact_20261210.json"))
    ap.add_argument("--step", type=int, default=20)
    args = ap.parse_args()

    base = pd.read_pickle(args.sina)  # 任取一份，价格/成交额相同
    close = base["close"]
    amount = base["amount"]
    adv20 = amount.rolling(20, min_periods=10).mean()
    seasoned = close.shift(250).notna()

    pivs = {
        "static": pd.read_pickle(args.static),
        "sina": pd.read_pickle(args.sina),
        "em": pd.read_pickle(args.em),
    }
    dates = close.index
    start = pd.Timestamp("2011-09-27")
    test_dates = [d for d in dates[:: args.step] if d >= start]

    rows = []
    for d in test_dates:
        b = {}
        for name, piv in pivs.items():
            b[name] = band_codes(piv, d, close.loc[d], adv20.loc[d], seasoned.loc[d])
        rows.append({
            "date": str(d.date()),
            "n_static": int(b["static"].sum()),
            "n_sina": int(b["sina"].sum()),
            "n_em": int(b["em"].sum()),
            "j_static_sina": jaccard(b["static"], b["sina"]),
            "j_static_em": jaccard(b["static"], b["em"]),
            "j_sina_em": jaccard(b["sina"], b["em"]),
        })
    df = pd.DataFrame(rows)

    def agg(col):
        return {
            "median": float(df[col].median()),
            "mean": float(df[col].mean()),
            "p10": float(df[col].quantile(0.10)),
            "min": float(df[col].min()),
            "n_lt_0.9": int((df[col] < 0.90).sum()),
            "n_lt_0.8": int((df[col] < 0.80).sum()),
        }

    summary = {
        "n_dates": len(df),
        "step": args.step,
        "counts": {
            "static_median": float(df["n_static"].median()),
            "sina_median": float(df["n_sina"].median()),
            "em_median": float(df["n_em"].median()),
        },
        "jaccard": {
            "static_vs_sina": agg("j_static_sina"),
            "static_vs_em": agg("j_static_em"),
            "sina_vs_em": agg("j_sina_em"),
        },
        "worst_sina_em": df.nsmallest(10, "j_sina_em")[["date", "j_sina_em"]].to_dict("records"),
    }

    pathlib.Path(args.json).write_text(json.dumps(summary, ensure_ascii=False, indent=2))
    df.to_csv(pathlib.Path(args.json).with_suffix(".csv"), index=False)

    J = summary["jaccard"]
    lines = []
    lines.append("# 股本口径对 F1 选股池的影响（2%~15% 流通市值分位）\n")
    lines.append(f"> 生成：{pd.Timestamp.now():%Y-%m-%d %H:%M}  ")
    lines.append(f"> 调仓抽样：每 {args.step} 个交易日，共 {len(df)} 个截面  ")
    lines.append("> 价格、成交额、Amihud 因子完全相同，只替换 mktcap\n")

    lines.append("## 0. 结论\n")
    lines.append("| 口径对 | Jaccard 中位 | 均值 | p10 | 最小 | <0.9 的截面 | <0.8 的截面 |")
    lines.append("|---|---:|---:|---:|---:|---:|---:|")
    for k, lab in [("static_vs_sina", "静态 vs 新浪逐日"),
                   ("static_vs_em", "静态 vs 东财事件"),
                   ("sina_vs_em", "新浪逐日 vs 东财事件")]:
        v = J[k]
        lines.append(f"| {lab} | {v['median']:.4f} | {v['mean']:.4f} | {v['p10']:.4f} | "
                     f"{v['min']:.4f} | {v['n_lt_0.9']} | {v['n_lt_0.8']} |")
    lines.append("")

    lines.append("## 1. 池子规模\n")
    lines.append("| 口径 | 截面股票数中位 |")
    lines.append("|---|---:|")
    lines.append(f"| 静态股本 | {summary['counts']['static_median']:.0f} |")
    lines.append(f"| 新浪逐日 | {summary['counts']['sina_median']:.0f} |")
    lines.append(f"| 东财事件 | {summary['counts']['em_median']:.0f} |")
    lines.append("")

    lines.append("## 2. 新浪 vs 东财重合度最低的 10 个截面\n")
    lines.append("| 日期 | Jaccard |")
    lines.append("|---|---:|")
    for r in summary["worst_sina_em"]:
        lines.append(f"| {r['date']} | {r['j_sina_em']:.4f} |")
    lines.append("")

    lines.append("## 3. 解读\n")
    lines.append("- Jaccard = 两个口径选出的池子交集 / 并集；1.0 表示完全一致。")
    lines.append("- 静态股本用 2026 年股本乘历史价格，早期截面偏差最大；逐日口径修正了这一点。")
    lines.append("- 新浪逐日与东财事件的差异主要来自股本变更生效日：新浪部分股票滞后 1 天到数月。")
    lines.append("- 若新浪 vs 东财 Jaccard 长期接近 1，则用新浪逐日已足够；否则应优先用东财事件面板。")
    lines.append("")

    pathlib.Path(args.out).write_text("\n".join(lines), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2), flush=True)
    print(f"\nsaved {args.out}", flush=True)
    print(f"saved {args.json}", flush=True)


if __name__ == "__main__":
    main()
