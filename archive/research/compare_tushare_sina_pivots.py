"""
Tushare 重建结果 vs 新浪 pivots 对照
====================================
检查：
  A 覆盖：日期/代码/行数
  B raw_close 逐日差异
  C 两源 qfq 日收益差异（应只在除权/舍入处不同）
  D Tushare qfq/raw 收益一致性（理论应只在除权日不同）
  E 最新日 qfq 是否等于 raw（Tushare 应 0 偏移）
运行：
  .venv/bin/python research/compare_tushare_sina_pivots.py
"""
import json
from pathlib import Path

import numpy as np
import pandas as pd

BASE = Path(__file__).resolve().parents[1]
DATA = BASE / "data"
T = DATA / "pivots_tushare.pkl"
S = DATA / "pivots_sina_v2_20261209.pkl"


def load(p):
    return pd.read_pickle(p)


def main():
    t = load(T)
    s = load(S)
    ct, cs = t["close"].astype("float64"), s["close"].astype("float64")
    rt, rs = t["raw_close"].astype("float64"), s["raw_close"].astype("float64")
    common_dates = ct.index.intersection(cs.index)
    common_codes = ct.columns.intersection(cs.columns)
    print("Tushare", ct.shape, ct.index.min().date(), "~", ct.index.max().date())
    print("Sina   ", cs.shape, cs.index.min().date(), "~", cs.index.max().date())
    print("common", len(common_dates), "dates x", len(common_codes), "codes")

    # A coverage
    out = {
        "tushare": {"shape": list(ct.shape), "dates": [str(ct.index.min().date()), str(ct.index.max().date())],
                    "codes": int(ct.shape[1])},
        "sina": {"shape": list(cs.shape), "dates": [str(cs.index.min().date()), str(cs.index.max().date())],
                 "codes": int(cs.shape[1])},
        "common_dates": int(len(common_dates)),
        "common_codes": int(len(common_codes)),
    }

    # B raw
    a = rt.loc[common_dates, common_codes].to_numpy()
    b = rs.loc[common_dates, common_codes].to_numpy()
    m = np.isfinite(a) & np.isfinite(b) & (b != 0)
    rel = np.abs(a[m] - b[m]) / np.abs(b[m])
    out["raw"] = {
        "n": int(m.sum()),
        "median_rel": float(np.median(rel)),
        "p99_rel": float(np.quantile(rel, 0.99)),
        "max_rel": float(rel.max()),
        "n_gt_1e-4": int((rel > 1e-4).sum()),
        "n_gt_1e-3": int((rel > 1e-3).sum()),
    }
    print("\nB raw_close:", out["raw"])

    # C qfq returns（只在相邻交易日之间比较，避免部分缓存/长停牌跨期造成假收益）
    gap = pd.Series(common_dates, index=common_dates).diff().dt.days
    contiguous = gap <= 10
    rq_t = ct.loc[common_dates, common_codes].pct_change(fill_method=None)
    rq_s = cs.loc[common_dates, common_codes].pct_change(fill_method=None)
    rq_t = rq_t.loc[contiguous.values]
    rq_s = rq_s.loc[contiguous.values]
    d = (rq_t - rq_s).abs()
    dd = d.to_numpy()
    m2 = np.isfinite(dd)
    out["qfq_returns"] = {
        "n": int(m2.sum()),
        "median_abs_diff": float(np.median(dd[m2])),
        "p99_abs_diff": float(np.quantile(dd[m2], 0.99)),
        "max_abs_diff": float(dd[m2].max()),
        "n_gt_0.1pct": int((dd[m2] > 0.001).sum()),
        "n_gt_1pct": int((dd[m2] > 0.01).sum()),
    }
    print("C qfq 日收益差:", out["qfq_returns"])

    # D Tushare qfq/raw consistency（同样只在相邻交易日内比较）
    rraw_t = rt.loc[common_dates, common_codes].pct_change(fill_method=None)
    rraw_t = rraw_t.loc[contiguous.values]
    diff = (rq_t - rraw_t).abs()
    tol = (2 * 0.01 / np.minimum(
        ct.loc[common_dates, common_codes].loc[contiguous.values],
        rt.loc[common_dates, common_codes].loc[contiguous.values],
    )).clip(upper=0.5)
    bad = (diff > np.maximum(tol, 0.003)) & diff.notna()
    nb = bad.sum(axis=0)
    out["tushare_qfq_raw"] = {
        "median": float(nb.median()), "p90": float(nb.quantile(.9)),
        "p99": float(nb.quantile(.99)), "max": int(nb.max()),
        "gt50": int((nb > 50).sum()),
    }
    print("D Tushare qfq/raw bad days:", out["tushare_qfq_raw"])

    # E latest qfq vs raw
    last = ct.index.max()
    mm = pd.concat([rt.loc[last].rename("raw"), ct.loc[last].rename("qfq")], axis=1).dropna()
    mm["dev"] = (mm["raw"] / mm["qfq"] - 1).abs()
    out["tushare_level"] = {
        "dev_gt_0.05pct": int((mm["dev"] > 0.0005).sum()),
        "dev_gt_0.5pct": int((mm["dev"] > 0.005).sum()),
        "max_dev": float(mm["dev"].max()),
    }
    print("E Tushare latest qfq vs raw:", out["tushare_level"])

    # top examples
    top = d.stack().nlargest(15)
    print("\nC top qfq return differences:")
    for (dt, code), v in top.items():
        print(f"  {dt.date()} {code}: {v:.4%}")

    (BASE / "results" / "tushare_rebuild_compare.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=2)
    )
    print("\nsaved results/tushare_rebuild_compare.json")


if __name__ == "__main__":
    main()
