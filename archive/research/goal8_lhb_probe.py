#!/usr/bin/env python3
"""Goal-8 probe: 龙虎榜 (LHB) event forward returns, executable from next open."""
from __future__ import annotations
import sys, glob
from pathlib import Path
import numpy as np, pandas as pd

ROOT = Path(__file__).resolve().parents[1]

def load_lhb():
    files = sorted(glob.glob(str(ROOT / "data" / "_lhb" / "lhb_*.pkl")))
    df = pd.concat([pd.read_pickle(f) for f in files], ignore_index=True)
    df["date"] = pd.to_datetime(df["上榜日"])
    df["code"] = df["代码"].astype(str).str.zfill(6)
    df["name"] = df["名称"].astype(str)
    # category tags
    def tag(s):
        s = str(s)
        if "机构" in s: return "inst_buy"
        if "实力游资" in s: return "hot_money"
        if "买一主买" in s: return "buy1"
        if "卖一主卖" in s: return "sell1"
        if "主力做T" in s: return "t_trade"
        if "普通席位" in s: return "ordinary"
        if "游资" in s: return "hot_money"
        return "other"
    df["tag"] = df["解读"].map(tag)
    def reason(s):
        s = str(s)
        if "跌幅" in s or "下跌" in s: return "down"
        if "涨幅" in s or "上涨" in s: return "up"
        if "换手" in s: return "turnover"
        if "振幅" in s: return "amplitude"
        if "退市" in s: return "delist"
        return "other"
    df["reason_cat"] = df["上榜原因"].map(reason)
    df["is_st"] = df["name"].str.contains("ST", case=False, na=False)
    return df

def main():
    lhb = load_lhb()
    print("LHB rows", len(lhb), lhb.date.min(), lhb.date.max())
    # dedupe by code+date, keep max |net ratio|
    lhb = lhb.sort_values("净买额占总成交比", ascending=False).drop_duplicates(["code","date"], keep="first")
    print("dedup", len(lhb))
    d = pd.read_pickle(ROOT / "data" / "pivots_2020_clean.pkl")
    o, c = d["open"], d["close"]
    dates = c.index; cols = {str(x): i for i, x in enumerate(c.columns)}
    oa, ca = o.to_numpy(), c.to_numpy()
    date_pos = {t: i for i, t in enumerate(dates)}
    # map LHB date to next trading day index
    rows = []
    for r in lhb.itertuples(index=False):
        j = cols.get(r.code)
        if j is None: continue
        i0 = date_pos.get(r.date)
        if i0 is None: continue
        # next trading day
        i1 = i0 + 1
        if i1 >= len(dates): continue
        if not np.isfinite(oa[i1, j]) or oa[i1, j] <= 0: continue
        rows.append(dict(date=r.date, code=r.code, tag=r.tag, reason=r.reason_cat, is_st=r.is_st,
                         net_ratio=r._asdict().get("净买额占总成交比", np.nan),
                         amt_ratio=r._asdict().get("成交额占总成交比", np.nan),
                         turnover=r._asdict().get("换手率", np.nan),
                         circ_mv=r._asdict().get("流通市值", np.nan),
                         pct=r._asdict().get("涨跌幅", np.nan),
                         i1=i1, j=j))
    ev = pd.DataFrame(rows)
    print("mapped", len(ev))
    for H in (1, 2, 3, 5, 10):
        ex = ev.i1 + H
        ok = (ex < len(dates))
        e = ev[ok].copy(); e["ex"] = ex[ok]
        ret = []
        for r in e.itertuples(index=False):
            x = ca[r.ex, r.j]
            ret.append(x / oa[r.i1, r.j] - 1 if np.isfinite(x) else np.nan)
        e["ret"] = ret
        e = e.dropna(subset=["ret"])
        print(f"\n=== H={H} events={len(e)} mean={e.ret.mean()*100:.2f}% med={e.ret.median()*100:.2f}% win={(e.ret>0).mean()*100:.1f}% ===")
        print("by tag:")
        print(e.groupby("tag").ret.agg(["count","mean","median"]).round(4).to_string())
        print("by reason:")
        print(e.groupby("reason").ret.agg(["count","mean","median"]).round(4).to_string())
        # net ratio quintile
        e["q"] = pd.qcut(e.net_ratio, 5, labels=False, duplicates="drop")
        print("by net_ratio quintile:")
        print(e.groupby("q").ret.agg(["count","mean","median"]).round(4).to_string())
        if H == 5:
            e.to_pickle(ROOT / "data" / "_lhb" / "lhb_events_h5.pkl")

if __name__ == "__main__":
    main()
