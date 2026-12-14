"""
核心准确性验证：前复权 vs 不复权 的日收益一致性
================================================
原理：正确的 qfq 序列，其日收益应与不复权日收益完全一致，**只允许在除权除息日出现差异**。
      若某只票大量日期收益不一致 -> 该 qfq 序列被污染。
判据：diff = |r_qfq - r_raw|，价格感知容差 tol = 2*0.01/min(price)（两序列各 2 位小数舍入）
      异常日 = diff > max(tol, 0.003)
输出：results/sina_qfq_consistency_20261127.pkl + 控制台汇总
"""
import json
import numpy as np
import pandas as pd
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
DATA, OUT = BASE / "data", BASE / "results"
Q, R = DATA / "_sina_qfq_v2", DATA / "_sina_raw_v2"


def load(d, code):
    q = pd.read_pickle(d / f"{code}.pkl")
    q["date"] = pd.to_datetime(q["date"])
    return q.sort_values("date").drop_duplicates("date").reset_index(drop=True)


def check(code):
    q, r = load(Q, code), load(R, code)
    m = q[["date", "close"]].merge(r[["date", "close"]], on="date", suffixes=("_q", "_r"))
    if len(m) < 60:
        return None
    m = m.sort_values("date").reset_index(drop=True)
    m["r_q"] = m["close_q"].pct_change()
    m["r_r"] = m["close_r"].pct_change()
    m["diff"] = (m["r_q"] - m["r_r"]).abs()
    tol = (2 * 0.01 / m[["close_q", "close_r"]].min(axis=1)).clip(upper=0.5)
    thr = np.maximum(tol, 0.003)
    bad = m["diff"] > thr
    n_bad = int(bad.sum())
    return {"code": code, "n": int(len(m) - 1), "n_bad": n_bad,
            "ratio": n_bad / max(len(m) - 1, 1),
            "max_diff": float(m["diff"].max()) if len(m) else 0.0,
            "bad_dates": [str(d.date()) for d in m.loc[bad, "date"].head(3)]}


def main():
    codes = sorted(p.stem for p in Q.glob("*.pkl"))
    rows = []
    for i, c in enumerate(codes):
        try:
            r = check(c)
            if r: rows.append(r)
        except Exception:
            pass
        if (i + 1) % 1000 == 0:
            print(f"  {i+1}/{len(codes)}", flush=True)
    df = pd.DataFrame(rows)
    df.to_pickle(OUT / "sina_qfq_consistency_20261127.pkl")

    print("\n" + "=" * 74)
    print(f"前复权/不复权 收益一致性  n={len(df)} 只")
    print("=" * 74)
    print(f"异常日数: 中位 {df['n_bad'].median():.0f}  p90 {df['n_bad'].quantile(.9):.0f}  "
          f"p99 {df['n_bad'].quantile(.99):.0f}  最大 {df['n_bad'].max()}")
    print(f"异常日占比: 中位 {df['ratio'].median():.4%}  p99 {df['ratio'].quantile(.99):.4%}")
    for th in (0, 5, 10, 20, 50, 100):
        print(f"  异常日 >{th:3d} 天的股票: {int((df['n_bad']>th).sum()):5d} 只 ({(df['n_bad']>th).mean():.2%})")
    print("\n最差 10 只:")
    print(df.nlargest(10, "n_bad")[["code", "n", "n_bad", "ratio", "max_diff"]].to_string(index=False))
    print("\n异常日最多的示例明细:", df.nlargest(3, "n_bad")["bad_dates"].tolist())

    summary = {
        "n": len(df),
        "n_bad_median": float(df["n_bad"].median()),
        "n_bad_p99": float(df["n_bad"].quantile(0.99)),
        "n_bad_max": int(df["n_bad"].max()),
        "stocks_gt10": int((df["n_bad"] > 10).sum()),
        "stocks_gt50": int((df["n_bad"] > 50).sum()),
    }
    (OUT / "sina_qfq_consistency_20261127.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2))
    print("\nsaved results/sina_qfq_consistency_20261127.json")


if __name__ == "__main__":
    main()
