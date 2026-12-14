"""
新浪前复权数据准确性验证
========================
对象: data/_sina_qfq_v2/*.pkl (前复权) + data/_sina_raw_v2/*.pkl (不复权)
检查项:
  A 结构完整性   : 日期单调/无重复、OHLC 关系、正价格、无占位价、字段非空
  B 收益合理性   : 单日 |收益| > 21% (超出 A 股涨跌停物理上限)，排除上市前 5 日
  C 复权因子     : raw/qfq 应随时间非增（只在除权日跳变），检测接缝
  D 停牌缺口     : 相邻交易日间隔 > 45 自然日
  E 新旧对比     : 旧增量缓存 vs 新单次全历史，量化接缝股票数与幅度
  F 跨源抽样     : 新浪 qfq vs 东财 qfq
  G 已知接缝日   : 2020-01-02/03 全市场涨跌分布
输出: results/sina_verify_20261127.json + 控制台报告
"""
import json
import os
import sys
from pathlib import Path

import numpy as np
import pandas as pd

BASE = Path(__file__).resolve().parents[1]
DATA = BASE / "data"
OUT = BASE / "results"
Q = DATA / "_sina_qfq_v2"
R = DATA / "_sina_raw_v2"
OLD = DATA / "_sina2020_cache"
MAX_RET = 0.21
MIN_PRICE = 0.30
GAP_DAYS = 45
KNOWN_DATES = ["2020-01-02", "2020-01-03", "2026-11-17", "2026-11-27"]


def load(d, code):
    f = d / f"{code}.pkl"
    if not f.exists():
        return None
    df = pd.read_pickle(f)
    df["date"] = pd.to_datetime(df["date"], errors="coerce")
    df = df.dropna(subset=["date"]).sort_values("date").drop_duplicates("date", keep="last")
    return df.reset_index(drop=True)


def check_one(code):
    q = load(Q, code)
    r = load(R, code)
    rec = {"code": code, "issues": []}
    if q is None or len(q) == 0:
        rec["issues"].append("qfq_missing"); return rec
    rec["n"] = len(q)
    rec["first"] = str(q["date"].iloc[0].date()); rec["last"] = str(q["date"].iloc[-1].date())

    # A 结构
    if q["date"].duplicated().any(): rec["issues"].append("dup_date")
    if not q["date"].is_monotonic_increasing: rec["issues"].append("date_unordered")
    px = q[["open", "high", "low", "close"]].astype("float64")
    if (px <= 0).any().any(): rec["issues"].append("nonpos_price")
    rec["n_placeholder"] = int((px < MIN_PRICE).sum().sum())
    if rec["n_placeholder"] > 0: rec["issues"].append("placeholder_price")
    lo_ok = (px["low"] <= px[["open", "close"]].min(axis=1) + 1e-6)
    hi_ok = (px["high"] >= px[["open", "close"]].max(axis=1) - 1e-6)
    rec["n_ohlc_bad"] = int((~lo_ok).sum() + (~hi_ok).sum())
    if rec["n_ohlc_bad"] > 0: rec["issues"].append("ohlc_inconsistent")
    if "outstanding_share" in q.columns:
        os_ = q["outstanding_share"].astype("float64")
        rec["n_shares_bad"] = int((os_.isna() | (os_ <= 0)).sum())
        if rec["n_shares_bad"] > 0: rec["issues"].append("shares_bad")
    else:
        rec["n_shares_bad"] = -1; rec["issues"].append("no_outstanding_share")

    # B 收益合理性（排除前 5 个交易日：上市初期无涨跌停）
    c = px["close"].values
    ret = c[1:] / c[:-1] - 1
    ret[ret <= -1] = np.nan
    body = ret[4:] if len(ret) > 5 else np.array([])
    bad = np.abs(body) > MAX_RET
    rec["n_ret_bad"] = int(bad.sum())
    if rec["n_ret_bad"] > 0:
        idx = np.where(bad)[0] + 5
        rec["ret_bad_max"] = float(np.nanmax(np.abs(body)))
        rec["ret_bad_dates"] = [str(q["date"].iloc[i].date()) for i in idx[:5]]
        rec["issues"].append("ret_gt_21pct")

    # C 复权因子（raw/qfq 非增）
    if r is not None and len(r) > 0:
        m = pd.merge(q[["date", "close"]], r[["date", "close"]], on="date", suffixes=("_q", "_r"))
        if len(m) > 10:
            f = (m["close_r"] / m["close_q"]).astype("float64")
            # 20 日块中位数，平滑 2 位小数舍入噪声
            blk = f.groupby(np.arange(len(f)) // 20).median()
            up = blk.diff()
            tol = 0.01
            viol = up[up > tol]
            rec["n_factor_up"] = int(len(viol))
            rec["factor_first"] = float(f.iloc[0]); rec["factor_last"] = float(f.iloc[-1])
            rec["factor_levels"] = int(f.round(3).nunique())
            if len(viol) > 0: rec["issues"].append("factor_not_monotone")
    # G 预存已知接缝日的收益（避免后面重复加载）
    s = q.set_index("date")["close"]
    rec["known_rets"] = {}
    for ds in KNOWN_DATES:
        d = pd.Timestamp(ds)
        if d in s.index:
            prev = s.index[s.index < d]
            if len(prev):
                rec["known_rets"][ds] = float(s.loc[d] / s.loc[prev[-1]] - 1)

    # D 停牌缺口
    gaps = q["date"].diff().dt.days
    big = gaps[gaps > GAP_DAYS]
    rec["n_big_gap"] = int(len(big))
    if len(big) > 0:
        rec["big_gap_max_days"] = int(big.max())
        rec["issues"].append("long_gap")

    # E 新旧对比（旧增量缓存 vs 新单次全历史）
    o = load(OLD, code)
    if o is not None and len(o) > 10:
        mm = pd.merge(q[["date", "close"]], o[["date", "close"]], on="date", suffixes=("_new", "_old"))
        if len(mm) > 10:
            ratio = (mm["close_old"] / mm["close_new"]).astype("float64")
            drift = float(np.nanmax(np.abs(ratio - 1)))
            rec["old_drift_max"] = drift
            rec["old_drift_span"] = float(ratio.max() - ratio.min())
            if drift > 0.002: rec["issues"].append("old_cache_drift")
    return rec


def cross_source(n=30, seed=0):
    import akshare as ak
    codes = sorted(p.stem for p in Q.glob("*.pkl"))
    rng = np.random.default_rng(seed)
    pick = [codes[i] for i in rng.choice(len(codes), min(n, len(codes)), replace=False)]
    rows = []
    for code in pick:
        q = load(Q, code)
        if q is None: continue
        sym = ("sh" if code.startswith("6") else "sz") + code
        try:
            em = ak.stock_zh_a_hist(symbol=code, period="daily", start_date="20100101",
                                    end_date="20261231", adjust="qfq")
            if em is None or len(em) == 0: continue
            em = em.rename(columns={"日期": "date", "收盘": "close"})
            em["date"] = pd.to_datetime(em["date"])
            m = pd.merge(q[["date", "close"]], em[["date", "close"]], on="date", suffixes=("_sina", "_em"))
            if len(m) < 100: continue
            rel = (m["close_sina"] / m["close_em"] - 1).abs()
            rows.append({"code": code, "n": len(m), "med": float(rel.median()),
                         "p95": float(rel.quantile(0.95)), "max": float(rel.max())})
        except Exception:
            continue
    return rows


def main():
    codes = sorted(p.stem for p in Q.glob("*.pkl"))
    print(f"待验证 {len(codes)} 只", flush=True)
    recs = []
    for i, code in enumerate(codes):
        try:
            recs.append(check_one(code))
        except Exception as e:
            recs.append({"code": code, "issues": ["check_error:" + str(e)[:60]]})
        if (i + 1) % 500 == 0:
            print(f"  {i+1}/{len(codes)}", flush=True)

    df = pd.DataFrame(recs)
    n = len(df)
    print("\n" + "=" * 78)
    print(f"新浪前复权数据验证  n={n} 只")
    print("=" * 78)

    # 逐项汇总
    def cnt(name):
        return int(df["issues"].apply(lambda x: name in x).sum())

    checks = [
        ("qfq_missing", "前复权文件缺失"),
        ("dup_date", "重复日期"),
        ("date_unordered", "日期未排序"),
        ("nonpos_price", "非正价格"),
        ("placeholder_price", "占位价(<0.30)"),
        ("ohlc_inconsistent", "OHLC 关系错误"),
        ("shares_bad", "outstanding_share 异常"),
        ("no_outstanding_share", "缺 outstanding_share 字段"),
        ("ret_gt_21pct", "单日涨跌 >21%"),
        ("factor_not_monotone", "复权因子非单调(接缝)"),
        ("long_gap", "停牌缺口 >45 天"),
        ("old_cache_drift", "旧缓存与新拉基准漂移 >0.2%"),
        ("check_error", "检查异常"),
    ]
    print(f"{'检查项':<30}{'受影响股票':>10}{'占比':>9}")
    print("-" * 50)
    for k, label in checks:
        c = cnt(k)
        print(f"{label:<30}{c:>10}{c/n:>8.2%}")

    # B 详情
    bad = df[df["issues"].apply(lambda x: "ret_gt_21pct" in x)]
    print(f"\n[B] 单日涨跌 >21% 的股票 {len(bad)} 只，合计 {int(bad['n_ret_bad'].sum())} 个异常日")
    if len(bad):
        print(bad.nlargest(10, "n_ret_bad")[["code", "n_ret_bad", "ret_bad_max"]].to_string(index=False))

    # C 详情
    if "n_factor_up" in df.columns:
        fm = df[df["n_factor_up"].notna()]
        print(f"\n[C] 复权因子 20 日块向上跳变 >1% 的股票: {int((fm['n_factor_up']>0).sum())} / {len(fm)}")
        print(f"    复权因子水平数 (round 3) 分布: 中位 {fm['factor_levels'].median():.0f}, "
              f"最大 {fm['factor_levels'].max():.0f}")

    # E 详情
    if "old_drift_max" in df.columns:
        em = df[df["old_drift_max"].notna()]
        dr = em["old_drift_max"]
        print(f"\n[E] 旧增量缓存 vs 新单次全历史（{len(em)} 只可比）")
        print(f"    基准漂移: 中位 {dr.median():.4%}  p95 {dr.quantile(0.95):.4%}  最大 {dr.max():.4%}")
        for th in (0.001, 0.002, 0.005, 0.01, 0.05):
            print(f"    漂移 >{th:.1%}: {int((dr>th).sum())} 只 ({(dr>th).mean():.2%})")

    # F 跨源
    print("\n[F] 跨源抽样（新浪 qfq vs 东财 qfq）...", flush=True)
    xs = cross_source(30)
    if xs:
        x = pd.DataFrame(xs)
        print(f"    {len(x)} 只有效，逐日相对差: 中位 {x['med'].median():.4%}  "
              f"p95 {x['p95'].quantile(0.95):.4%}  最大 {x['max'].max():.4%}")

    # G 已知接缝日
    print("\n[G] 已知接缝日全市场涨跌分布")
    for ds in KNOWN_DATES:
        a = np.array([r["known_rets"][ds] for r in recs
                      if isinstance(r.get("known_rets"), dict) and ds in r["known_rets"]])
        if len(a):
            print(f"    {ds}: n={len(a)}  |r|>10% {int((np.abs(a)>0.10).sum())} 只  "
                  f"|r|>20% {int((np.abs(a)>0.20).sum())} 只  中位 {np.median(a):+.2%}")

    summary = {
        "n_stocks": n,
        "checks": {label: cnt(k) for k, label in checks},
        "cross_source": ({"n": len(xs), "med": float(pd.DataFrame(xs)["med"].median()),
                          "p95": float(pd.DataFrame(xs)["p95"].quantile(0.95))} if xs else None),
    }
    (OUT / "sina_verify_20261127.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2))
    df.to_pickle(OUT / "sina_verify_detail_20261127.pkl")
    print("\nsaved results/sina_verify_20261127.json + sina_verify_detail_20261127.pkl")


if __name__ == "__main__":
    main()
