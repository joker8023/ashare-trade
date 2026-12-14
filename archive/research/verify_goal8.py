#!/usr/bin/env python3
"""Verify Goal-8 findings: LHB decay + PEAD is small-cap beta, not alpha."""
from __future__ import annotations
import sys, glob
from pathlib import Path
import numpy as np, pandas as pd

ROOT = Path(__file__).resolve().parents[1]

def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  [{detail}]" if detail else ""))
    return cond

def main():
    ok = True
    # ---- LHB ----
    e = pd.read_pickle(ROOT/"data"/"_lhb"/"lhb_events_h5.pkl")
    e["year"] = pd.to_datetime(e.date).dt.year
    x = e[(e.net_ratio >= 12) & (e.reason == "up") & (~e.is_st)]
    y = x.groupby("year").ret.mean()
    ok &= check("LHB 2015-2017 mean > 10%/5d", y.loc[2015:2017].mean() > 0.10, f"{y.loc[2015:2017].mean():.3f}")
    ok &= check("LHB 2023-2026 mean < 2%/5d", y.loc[2023:2026].mean() < 0.02, f"{y.loc[2023:2026].mean():.3f}")
    print("       LHB net_ratio>=12 up, 5d mean by year:",
          {int(k): round(v*100, 1) for k, v in y.items()})

    # ---- PEAD ----
    files = sorted(glob.glob(str(ROOT/"data"/"_yjyg"/"yjyg_*.pkl")))
    dfs = []
    for f in files:
        z = pd.read_pickle(f)
        if len(z):
            z["period"] = Path(f).stem.replace("yjyg_", "")
            dfs.append(z)
    yj = pd.concat(dfs, ignore_index=True)
    yj["code"] = yj["股票代码"].astype(str).str.zfill(6)
    yj["date"] = pd.to_datetime(yj["公告日期"], errors="coerce")
    yj["mag"] = pd.to_numeric(yj["业绩变动幅度"], errors="coerce")
    yj["prio"] = (yj["预测指标"] == "归属于上市公司股东的净利润").astype(int)
    yj = yj.sort_values(["code","date","prio"], ascending=[True,True,False]).drop_duplicates(["code","date"])
    yj = yj.dropna(subset=["date"]).sort_values(["code","period","date"]).drop_duplicates(["code","period"])
    yj["is_st"] = yj["股票简称"].astype(str).str.contains("ST", case=False, na=False)

    d = pd.read_pickle(ROOT/"data"/"pivots_2020_clean.pkl")
    o, c = d["open"], d["close"]
    dates = c.index; cols = {str(k): i for i, k in enumerate(c.columns)}
    oa, ca = o.to_numpy(), c.to_numpy()
    date_pos = {t: i for i, t in enumerate(dates)}
    idx = pd.read_pickle(ROOT/"data"/"research_assets.pkl")["indices"]["000852"]
    idx = idx.reindex(dates).ffill().to_numpy()

    POS = ["预增","略增","扭亏","续盈","减亏"]; NEG = ["预减","略减","首亏","增亏","续亏"]
    H = 20; rows = []
    for r in yj.itertuples(index=False):
        j = cols.get(r.code)
        if j is None: continue
        i0 = date_pos.get(r.date)
        if i0 is None or i0 + 1 + H >= len(dates): continue
        if not (np.isfinite(oa[i0+1, j]) and np.isfinite(ca[i0+1+H, j]) and oa[i0+1, j] > 0): continue
        sr = ca[i0+1+H, j] / oa[i0+1, j] - 1
        mr = idx[i0+1+H] / idx[i0+1] - 1
        rows.append((r.预告类型, r.mag, sr - mr))
    p = pd.DataFrame(rows, columns=["typ","mag","ex"])
    pos = p[p.typ.isin(POS) & p.mag.notna()].copy()
    pos["q"] = pd.qcut(pos.mag, 5, labels=False, duplicates="drop")
    qm = pos.groupby("q").ex.mean()
    neg_ex = p[p.typ.isin(NEG)].ex.mean()
    print(f"       PEAD 20d excess: all={p.ex.mean()*100:.2f}%  NEG types={neg_ex*100:.2f}%  "
          f"pos q0={qm.iloc[0]*100:.2f}%  q4={qm.iloc[-1]*100:.2f}%")
    ok &= check("PEAD negative types also positive excess (no PEAD)", neg_ex > 0, f"{neg_ex:.4f}")
    ok &= check("PEAD low-magnitude quintile > high-magnitude", qm.iloc[0] > qm.iloc[-1],
                f"{qm.iloc[0]:.4f} > {qm.iloc[-1]:.4f}")

    print("\nRESULT:", "PASS" if ok else "FAIL")
    return 0 if ok else 1

if __name__ == "__main__":
    sys.exit(main())
