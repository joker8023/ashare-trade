"""
F1 改进版最终复算（2026-12-04）
================================
基线：单 cohort N4，R60，size 0.02-0.15，amihud_60 high，MA15 cut 0.2
改进：3 个错峰 cohort（offset 0/20/40），每 cohort N7，其余同基线
      —— 等权 3 份资金；组合共 21 个持仓槽位，重合票权重叠加
市值：daily mktcap = raw_close × outstanding_share（修正旧 static shares）
成本：股票单边 0.5%；择时 overlay 分别给 ETF 0.1%、期货 0.02%、现券 0.5%
输出：results/f1_improved_20261204.json / daily.csv / holdings.csv
"""
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, ".")
from research.f1_lab import (Data, run, run_cohorts, overlay, ma_scale,
                             stats, slice_stats, evaluate, board_of)

D = Data()
PERIODS = {
    "full": ("2011-04-07", "2026-12-04"),
    "pre20": ("2011-04-07", "2019-12-31"),
    "train": ("2020-01-01", "2023-06-30"),
    "test": ("2023-07-01", "2024-12-31"),
    "oos": ("2025-01-01", "2026-12-04"),
}


def period_metrics(r, scale, tc):
    gross, net, turn = evaluate(r, scale, timing_cost=tc)
    out = {}
    for key, (a, b) in PERIODS.items():
        g = slice_stats(gross, a, b)
        n = slice_stats(net, a, b)
        out[key] = {"ann": g["ann"], "mdd": g["mdd"], "sharpe": g["sharpe"],
                    "net_ann": n["ann"], "net_mdd": n["mdd"]}
    out["turnover_pa"] = float(turn.sum() / (len(r) / 252)) if len(r) else None
    return out, gross, net


def yearly(r):
    rows = []
    for y, x in r.groupby(r.index.year):
        eq = (1 + x).cumprod()
        rows.append({"year": int(y), "ret": float(eq.iloc[-1] - 1),
                     "mdd": float((eq / eq.cummax() - 1).min()), "n": int(len(x))})
    return rows


def main():
    # 基线：单 cohort N4
    base = run(D, n=4, rebal=60, cap_mode="daily")
    # 改进：3 cohort N7
    cand = run_cohorts(D, offsets=(0, 20, 40), n=7, rebal=60, cap_mode="daily")
    # 公平比较：3 个 cohort 都可用之后才起算，基线同步截断
    common = cand.index.min()
    base = base[base.index >= common]
    cand = cand[cand.index >= common]
    base_s = overlay(base, D.idx, "ma", ma=15, cut=0.2)
    cand_s = overlay(cand, D.idx, "ma", ma=15, cut=0.2)
    cand_h_s = ma_scale(cand, D.idx, ma=15, cut=0.2, hyst=0.005)
    PERIODS["full"] = (str(common.date()), "2026-12-04")
    PERIODS["pre20"] = (str(common.date()), "2019-12-31")

    out = {
        "asof": str(D.dates.max().date()),
        "common_start": str(common.date()),
        "config": {
            "factor": "amihud_60", "direction": "high", "rebal": 60,
            "size_range": [0.02, 0.15], "min_adv": 5e6,
            "stock_cost_one_way": 0.005,
            "timing": "000852 close < MA15 -> 20% else 100%",
            "cap_mode": "daily_mktcap",
            "baseline": {"cohorts": 1, "n_per_cohort": 4},
            "improved": {"cohorts": 3, "offsets": [0, 20, 40], "n_per_cohort": 7,
                         "total_slots": 21},
            "improved_h": {"cohorts": 3, "offsets": [0, 20, 40], "n_per_cohort": 7,
                           "total_slots": 21, "ma_hysteresis": 0.005},
        },
        "baseline": {}, "improved": {}, "improved_h": {}, "yearly": {},
    }
    for tc, lab in [(0.001, "etf"), (0.0002, "fut"), (0.005, "cash")]:
        out["baseline"][lab] = {}
        out["improved"][lab] = {}
        out["improved_h"][lab] = {}
        bm, bg, bn = period_metrics(base, base_s, tc)
        cm, cg, cn = period_metrics(cand, cand_s, tc)
        hm, hg, hn = period_metrics(cand, cand_h_s, tc)
        out["baseline"][lab] = bm
        out["improved"][lab] = cm
        out["improved_h"][lab] = hm
        if lab == "etf":
            out["yearly"]["baseline"] = yearly(bg)
            out["yearly"]["improved"] = yearly(cg)
            out["yearly"]["improved_net_etf"] = yearly(cn)
            out["yearly"]["improved_h_net_etf"] = yearly(hn)

    # 当前 21 个槽位
    dates = D.dates
    rows = []
    for off in (0, 20, 40):
        ii = [i for i in range(300 + off, len(dates) - 1, 60)][-1]
        t = dates[ii]
        t1 = dates[ii + 1]
        t2 = dates[min(ii + 1 + 60, len(dates) - 1)]
        valid = (D.seasoned.loc[t] & (D.adv20.loc[t] > 5e6)
                 & D.c.loc[t].notna() & D.fac.loc[t].notna())
        cp = D.mktcap.loc[t]
        lo, hi = cp.quantile(0.02), cp.quantile(0.15)
        valid &= ((cp >= lo) & (cp <= hi)).fillna(False)
        pool = valid[valid].index
        ranked = D.fac.loc[t, pool].nlargest(min(len(pool), max(7 * 8, 40))).index[:7]
        for code in ranked:
            rows.append({"cohort": f"offset{off}", "signal": str(t.date()),
                         "buy": str(t1.date()), "sell": str(t2.date()),
                         "code": code, "board": board_of(code),
                         "weight": round(1 / 21, 6)})
    h = pd.DataFrame(rows)
    h.to_csv("results/f1_improved_holdings_20261204.csv", index=False)

    # 日收益
    bg, bn = evaluate(base, base_s, 0.001)[:2]
    cg, cn_etf = evaluate(cand, cand_s, 0.001)[:2]
    _, cn_fut = evaluate(cand, cand_s, 0.0002)[:2]
    hg, _ = evaluate(cand, cand_h_s, 0.0)[:2]
    _, hn_etf = evaluate(cand, cand_h_s, 0.001)[:2]
    _, hn_cash = evaluate(cand, cand_h_s, 0.005)[:2]
    daily = pd.DataFrame({"base_gross": bg, "cand_gross": cg,
                          "cand_net_etf": cn_etf, "cand_net_fut": cn_fut,
                          "cand_h_gross": hg,
                          "cand_h_net_etf": hn_etf, "cand_h_net_cash": hn_cash})
    daily.index.name = "date"
    daily.to_csv("results/f1_improved_daily_20261204.csv")

    Path("results/f1_improved_20261204.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=2))

    # 打印核心表
    print(f"asof {out['asof']}  baseline days={len(base)}  cand days={len(cand)}")
    print(f"{'':22s} {'full':>16s} {'pre20':>16s} {'train':>16s} {'test':>16s} {'oos':>16s}")
    for name, key in [("baseline gross", "baseline"), ("improved gross", "improved"),
                      ("improved_h gross", "improved_h")]:
        mm = out[key]["etf"]
        print(f"{name:22s} " + " ".join(
            f"{mm[p]['ann']*100:6.1f}/{mm[p]['mdd']*100:6.1f}" for p in
            ["full", "pre20", "train", "test", "oos"]))
    for lab in ["etf", "fut", "cash"]:
        for name, key in [("baseline", "baseline"), ("improved", "improved"), ("improved_h", "improved_h")]:
            mm = out[key][lab]
            print(f"{name+' net_'+lab:22s} " + " ".join(
                f"{mm[p]['net_ann']*100:6.1f}/{mm[p]['net_mdd']*100:6.1f}" for p in
                ["full", "pre20", "train", "test", "oos"]))
    print("\nholdings:")
    print(h.to_string(index=False))
    print("\nfiles: results/f1_improved_20261204.json / daily.csv / holdings.csv")


if __name__ == "__main__":
    main()
