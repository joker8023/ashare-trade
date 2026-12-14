"""
验证 v2：修正版
- C 复权因子：按价格感知容差（2 位小数舍入 = 0.01/价格），检测"持续阶跃"而非噪声
- F 跨源：排除日期错配/极端值，逐只给中位相对差
- A/B 异常明细
"""
import json
import numpy as np
import pandas as pd
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
DATA, OUT = BASE / "data", BASE / "results"
Q, R = DATA / "_sina_qfq_v2", DATA / "_sina_raw_v2"


def load(d, code):
    f = d / f"{code}.pkl"
    if not f.exists(): return None
    df = pd.read_pickle(f); df["date"] = pd.to_datetime(df["date"])
    return df.sort_values("date").drop_duplicates("date", keep="last").reset_index(drop=True)


def factor_check(code, blk=60):
    q, r = load(Q, code), load(R, code)
    if q is None or r is None: return None
    m = q[["date", "close"]].merge(r[["date", "close"]], on="date", suffixes=("_q", "_r"))
    if len(m) < 3 * blk: return None
    m = m.sort_values("date").reset_index(drop=True)
    m["fac"] = m["close_r"] / m["close_q"]
    m["blk"] = np.arange(len(m)) // blk
    g = m.groupby("blk")
    med = g["fac"].median()
    px = g["close_q"].median()
    # 2 位小数舍入 -> 相对误差 ~0.005/价格；取 3 倍作为容差
    tol = (3 * 0.01 / px).clip(upper=0.20)
    jump = med.diff()
    viol = jump[(jump > tol) & (jump > 0.002)]
    return {"code": code, "n_blocks": len(med), "n_viol": int(len(viol)),
            "max_jump": float(jump.max()) if len(jump) else 0.0,
            "max_tol": float(tol.max()) if len(tol) else 0.0,
            "viol_jumps": [round(float(v), 4) for v in viol.values[:5]]}


def cross_source(codes, n=40, seed=1):
    import akshare as ak
    rng = np.random.default_rng(seed)
    pick = [codes[i] for i in rng.choice(len(codes), min(n, len(codes)), replace=False)]
    rows = []
    for code in pick:
        q = load(Q, code)
        if q is None: continue
        try:
            em = ak.stock_zh_a_hist(symbol=code, period="daily", start_date="20100101",
                                    end_date="20261231", adjust="qfq")
            if em is None or len(em) < 100: continue
            em = em.rename(columns={"日期": "date", "收盘": "close"})
            em["date"] = pd.to_datetime(em["date"])
            m = q[["date", "close"]].merge(em[["date", "close"]], on="date", suffixes=("_s", "_e")).dropna()
            if len(m) < 100: continue
            m = m[(m["close_s"] > 0.5) & (m["close_e"] > 0.5)]
            rel = (m["close_s"] / m["close_e"] - 1).abs()
            rows.append({"code": code, "n": len(m), "med": float(rel.median()),
                         "p95": float(rel.quantile(0.95)), "max": float(rel.max()),
                         "max_date": str(m.loc[rel.idxmax(), "date"].date()) if len(rel) else ""})
        except Exception as e:
            rows.append({"code": code, "err": str(e)[:50]})
    return rows


def main():
    codes = sorted(p.stem for p in Q.glob("*.pkl"))
    print(f"n={len(codes)}", flush=True)
    print("[C2] 复权因子持续阶跃检测（60 日块 + 价格感知容差）...", flush=True)
    fc = []
    for i, c in enumerate(codes):
        try:
            r = factor_check(c)
            if r: fc.append(r)
        except Exception:
            pass
        if (i + 1) % 1000 == 0: print(f"   {i+1}", flush=True)
    fc = pd.DataFrame(fc)
    print(f"   可比 {len(fc)} 只；有超容差阶跃 {int((fc['n_viol']>0).sum())} 只 "
          f"({(fc['n_viol']>0).mean():.2%})")
    if (fc["n_viol"] > 0).any():
        print(fc[fc["n_viol"] > 0].nlargest(10, "max_jump")[["code", "n_viol", "max_jump", "max_tol"]].to_string(index=False))
    print(f"   最大阶跃 {fc['max_jump'].max():.4f}；容差中位 {fc['max_tol'].median():.4f}")

    print("\n[F2] 跨源抽样（新浪 vs 东财 qfq，剔除 <0.5 元）...", flush=True)
    xs = [x for x in cross_source(codes, 40) if "med" in x]
    x = pd.DataFrame(xs)
    print(f"   有效 {len(x)} 只")
    if len(x):
        print(f"   逐只中位相对差: 中位 {x['med'].median():.4%}  p95 {x['p95'].quantile(0.95):.4%}  "
              f"最大 {x['max'].max():.4%}")
        print("   最差 5 只:")
        print(x.nlargest(5, "max")[["code", "n", "med", "p95", "max", "max_date"]].to_string(index=False))

    print("\n[A/B] 异常明细 ...", flush=True)
    bad = []
    for code in codes:
        q = load(Q, code)
        if q is None: continue
        px = q[["open", "high", "low", "close"]].astype("float64")
        if (px <= 0).any().any() or (px < 0.30).any().any():
            bad.append((code, "price", int(((px <= 0) | (px < 0.30)).sum().sum())))
        lo_ok = (px["low"] <= px[["open", "close"]].min(axis=1) + 1e-6)
        hi_ok = (px["high"] >= px[["open", "close"]].max(axis=1) - 1e-6)
        if (~lo_ok).sum() + (~hi_ok).sum() > 0:
            bad.append((code, "ohlc", int((~lo_ok).sum() + (~hi_ok).sum())))
    print("   结构异常:", bad if bad else "无")

    res = {"n": len(codes), "factor_viol_stocks": int((fc["n_viol"] > 0).sum()),
           "factor_max_jump": float(fc["max_jump"].max()),
           "cross_med": float(x["med"].median()) if len(x) else None,
           "cross_p95": float(x["p95"].quantile(0.95)) if len(x) else None,
           "structure_issues": bad}
    (OUT / "sina_verify2_20261127.json").write_text(json.dumps(res, ensure_ascii=False, indent=2))
    fc.to_pickle(OUT / "sina_factor_check_20261127.pkl")
    print("\nsaved results/sina_verify2_20261127.json")


if __name__ == "__main__":
    main()
