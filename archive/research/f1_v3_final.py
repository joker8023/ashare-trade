"""
F1 v3 最终验证与实盘持仓生成（基于 Tushare + 东财 F10 股本事件面板）
=======================================================================
严格在设计集（<=2023-06-30）重优化后的冻结配置，全样本/样本外对比验证：
  - 数据：data/pivots_2020_clean.pkl（Tushare 日线 + 东财 F10 股本事件，至 2026-12-09）
  - 选股：amihud_60 降序；上市>=250日、adv20>500万、ST过滤、流通市值分位 0.02~0.12
  - 组合：3 错峰 cohort（0/20/40）× N=15（45槽位），每 cohort STAR<=5（<=33.3%），R=60
  - 择时：
      * v3_ma30 (现券主力): 000852 MA30 ±2.5% 滞回（cut=0.20），年择时换手 ~4.7
      * v3_ma15 (对冲备用): 000852 MA15 ±2.0% 滞回（cut=0.20），年择时换手 ~8.3
"""
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from research.f1_lab import (
    Data, _select_picks, run_cohorts_realistic, ma_scale,
    evaluate, stats, slice_stats, survivorship_stress, board_of,
)

COMMON_START = "2011-09-27"
WINDOWS = [("1m", 21), ("3m", 63), ("6m", 126), ("1y", 252), ("2y", 504), ("3y", 756)]
YEARS = list(range(2016, 2027))


def make_periods(asof_str: str):
    return {
        "full": (COMMON_START, asof_str),
        "pre20": (COMMON_START, "2019-12-31"),
        "train": ("2020-01-01", "2023-06-30"),
        "test": ("2023-07-01", "2024-12-31"),
        "oos": ("2025-01-01", asof_str),
    }


def eval_suite(name, r, trn, s, D, periods):
    r = r[r.index >= pd.Timestamp(COMMON_START)]
    s = s.reindex(r.index)
    trn = trn.reindex(r.index).fillna(0.0)
    yrs = len(r) / 252.0

    g_cash, n_c05, t_turn = evaluate(r, s, timing_cost=0.005, mode="cash")
    _, n_c08, _ = evaluate(r, s, timing_cost=0.008, mode="cash")
    _, n_c10, _ = evaluate(r, s, timing_cost=0.010, mode="cash")
    g_hdg, n_h05, _ = evaluate(r, s, timing_cost=0.0002, mode="hedge", idx_ret=D.idx_ret, basis_ann=0.05)

    def pack(ser):
        return {k: slice_stats(ser, a, b) for k, (a, b) in periods.items()}

    def pack_yr(ser):
        out = []
        for y in YEARS:
            x = ser[ser.index.year == y]
            st = stats(x)
            eq = (1 + x).cumprod() if len(x) else pd.Series([1.0])
            out.append({"year": y, "ret": float(eq.iloc[-1] - 1) if len(x) else None, "mdd": st["mdd"], "sharpe": st["sharpe"]})
        return out

    def pack_tr(ser):
        out = []
        for lab, nd in WINDOWS:
            x = ser.iloc[-nd:] if len(ser) >= nd else ser
            st = stats(x)
            eq = (1 + x).cumprod()
            out.append({"window": lab, "ret": float(eq.iloc[-1] - 1), "ann": st["ann"], "mdd": st["mdd"], "sharpe": st["sharpe"]})
        return out

    return {
        "name": name,
        "timing_turn_pa": float(t_turn.sum() / yrs),
        "stock_turn_pa": float((trn * s).sum() / yrs),
        "cash_05": pack(n_c05), "cash_08": pack(n_c08), "cash_10": pack(n_c10), "hedge_05": pack(n_h05),
        "yearly_c05": pack_yr(n_c05), "yearly_c08": pack_yr(n_c08), "yearly_h05": pack_yr(n_h05),
        "trailing_c05": pack_tr(n_c05), "trailing_c08": pack_tr(n_c08), "trailing_h05": pack_tr(n_h05),
        "series": {"bare": r, "scale": s, "cash_05": n_c05, "cash_08": n_c08, "hedge_05": n_h05},
    }


def current_holdings(D, n=15, size=(0.02, 0.12), star_cap=5):
    dates = D.dates
    last_dt = dates[-1]
    rows = []
    for off in (0, 20, 40):
        ii = [i for i in range(300 + off, len(dates) - 1, 60)][-1]
        t, t1 = dates[ii], dates[ii + 1]
        t2 = dates[min(ii + 1 + 60, len(dates) - 1)]
        picks = _select_picks(
            D, t, n=n, size=size, min_adv=5e6,
            star_cap=star_cap, cap_mode="daily", st_filter=True,
        )
        for code in picks:
            rows.append({
                "cohort": f"offset{off}",
                "signal": str(t.date()), "buy": str(t1.date()), "sell": str(t2.date()),
                "code": code, "board": board_of(code),
                "weight": round(1.0 / (3 * n), 6),
                "mktcap_100m": round(float(D.mktcap.loc[last_dt, code]) / 1e8, 2),
                "adv20_10k": round(float(D.adv20.loc[last_dt, code]) / 1e4, 1),
            })
    return pd.DataFrame(rows)


def main():
    D = Data()
    asof_str = str(D.dates.max().date())
    tag = asof_str.replace("-", "")
    periods = make_periods(asof_str)

    # 1. Old 3C7-H (realistic engine on Tushare+EM)
    r_c7, trn_c7, _ = run_cohorts_realistic(
        D, offsets=(0, 20, 40), n=7, rebal=60, size=(0.02, 0.15), cost=0.005,
        star_cap=None, st_filter=True, tradable=True,
    )
    m_c7 = eval_suite("3C7-H", r_c7, trn_c7, ma_scale(r_c7, D.idx, ma=15, cut=0.2, hyst=0.005), D, periods)

    # 2. Prior v2 (0.02-0.15, MA15 ±2.0%)
    r_v2, trn_v2, _ = run_cohorts_realistic(
        D, offsets=(0, 20, 40), n=15, rebal=60, size=(0.02, 0.15), cost=0.005,
        star_cap=5, st_filter=True, tradable=True,
    )
    m_v2 = eval_suite("v2_3C15S_H2", r_v2, trn_v2, ma_scale(r_v2, D.idx, ma=15, cut=0.2, hyst=0.020), D, periods)

    # 3. Re-optimized v3 stock sleeve (0.02-0.12, N=15, STAR<=5) + MA15 ±2.0% & MA30 ±2.5%
    r_v3, trn_v3, dg_v3 = run_cohorts_realistic(
        D, offsets=(0, 20, 40), n=15, rebal=60, size=(0.02, 0.12), cost=0.005,
        star_cap=5, st_filter=True, tradable=True,
    )
    m_v3_m15 = eval_suite("v3_0212_MA15", r_v3, trn_v3, ma_scale(r_v3, D.idx, ma=15, cut=0.2, hyst=0.020), D, periods)
    m_v3_m30 = eval_suite("v3_0212_MA30", r_v3, trn_v3, ma_scale(r_v3, D.idx, ma=30, cut=0.2, hyst=0.025), D, periods)

    surv = {
        "v3_ma30_c05_delist3": survivorship_stress(m_v3_m30["series"]["cash_05"], n_slots=45, annual_delist_prob=0.03, delist_loss=-0.60),
        "v3_ma30_c08_delist3": survivorship_stress(m_v3_m30["series"]["cash_08"], n_slots=45, annual_delist_prob=0.03, delist_loss=-0.60),
        "v3_ma30_c08_delist5": survivorship_stress(m_v3_m30["series"]["cash_08"], n_slots=45, annual_delist_prob=0.05, delist_loss=-0.60),
        "v3_ma15_h05_delist3": survivorship_stress(m_v3_m15["series"]["hedge_05"], n_slots=45, annual_delist_prob=0.03, delist_loss=-0.60),
    }

    crises = {}
    for lab, a, b in [("2015_crash", "2015-06-01", "2015-09-30"),
                       ("2018_bear", "2018-01-01", "2018-12-31"),
                       ("2024_microcap", "2024-01-01", "2024-02-29")]:
        crises[lab] = {}
        for mname, mod, key in [("v3_ma30_c08", m_v3_m30, "cash_08"),
                                ("v3_ma15_c08", m_v3_m15, "cash_08"),
                                ("v3_ma15_h05", m_v3_m15, "hedge_05")]:
            x = mod["series"][key].loc[a:b]
            eq = (1 + x).cumprod()
            crises[lab][mname] = {"ret": float(eq.iloc[-1] - 1), "mdd": float((eq / eq.cummax() - 1).min())}

    h = current_holdings(D, n=15, size=(0.02, 0.12), star_cap=5)
    h.to_csv(f"results/f1_v3_holdings_{tag}.csv", index=False)

    daily = pd.DataFrame({
        "c7h_cash_08": m_c7["series"]["cash_08"],
        "v2_cash_08": m_v2["series"]["cash_08"],
        "v3_ma15_cash_08": m_v3_m15["series"]["cash_08"],
        "v3_ma15_hedge_05": m_v3_m15["series"]["hedge_05"],
        "v3_ma30_cash_05": m_v3_m30["series"]["cash_05"],
        "v3_ma30_cash_08": m_v3_m30["series"]["cash_08"],
        "v3_ma30_scale": m_v3_m30["series"]["scale"],
    })
    daily.index.name = "date"
    daily.to_csv(f"results/f1_v3_daily_{tag}.csv")

    def clean(d):
        return {k: v for k, v in d.items() if k != "series"}

    out = {
        "asof": asof_str, "common_start": COMMON_START,
        "dataset": "Tushare daily + Eastmoney F10 event shares (pivots_2020_clean.pkl)",
        "diagnostics_v3": dg_v3,
        "models": {
            "3c7h": clean(m_c7), "v2": clean(m_v2),
            "v3_ma15": clean(m_v3_m15), "v3_ma30": clean(m_v3_m30),
        },
        "survivorship_stress": surv,
        "crises": crises,
        "holdings_summary": {
            "total_slots": int(len(h)),
            "unique_stocks": int(h["code"].nunique()),
            "max_single_weight": float(h.groupby("code")["weight"].sum().max()),
            "board_weights": {k: round(float(v), 4) for k, v in h.groupby("board")["weight"].sum().items()},
            "min_adv20_10k": float(h["adv20_10k"].min()),
            "median_adv20_10k": float(h["adv20_10k"].median()),
        },
    }
    Path(f"results/f1_v3_{tag}.json").write_text(json.dumps(out, ensure_ascii=False, indent=2))

    print(f"=== F1 v3 Verification on Tushare+EM ({COMMON_START} ~ {asof_str}) ===")
    for label, mod in [("3C7-H", m_c7), ("v2 (02-15 MA15)", m_v2), ("v3 (02-12 MA15)", m_v3_m15), ("v3 (02-12 MA30)", m_v3_m30)]:
        print(f"\n[{label}]  timing_turn={mod['timing_turn_pa']:.1f}/yr  stock_turn={mod['stock_turn_pa']:.2f}/yr")
        for tier in ["cash_05", "cash_08", "cash_10", "hedge_05"]:
            vals = "  ".join(f"{p}:{mod[tier][p]['ann']*100:5.1f}/{mod[tier][p]['mdd']*100:5.1f}" for p in ["full", "pre20", "train", "test", "oos"])
            print(f"  {tier:8s} Sh={mod[tier]['full']['sharpe']:.2f} Cal={mod[tier]['full']['calmar']:.2f} | {vals}")

    print("\n=== Trailing (1m/3m/6m/1y/2y/3y) ===")
    for i, (lab, _) in enumerate(WINDOWS):
        c7 = m_c7["trailing_c08"][i]; v2 = m_v2["trailing_c08"][i]
        m30_05 = m_v3_m30["trailing_c05"][i]; m30_08 = m_v3_m30["trailing_c08"][i]; m15_h = m_v3_m15["trailing_h05"][i]
        print(f"  {lab:3s}: 3C7H={c7['ret']*100:+6.2f}%/{c7['mdd']*100:6.2f}% | "
              f"v2={v2['ret']*100:+6.2f}%/{v2['mdd']*100:6.2f}% | "
              f"v3_ma30_c05={m30_05['ret']*100:+6.2f}%/{m30_05['mdd']*100:6.2f}% | "
              f"v3_ma30_c08={m30_08['ret']*100:+6.2f}%/{m30_08['mdd']*100:6.2f}% | "
              f"v3_ma15_h05={m15_h['ret']*100:+6.2f}%/{m15_h['mdd']*100:6.2f}%")

    print("\n=== Yearly (2016 ~ 2026) ===")
    for i, y in enumerate(YEARS):
        c7 = m_c7["yearly_c08"][i]; v2 = m_v2["yearly_c08"][i]
        m30_05 = m_v3_m30["yearly_c05"][i]; m30_08 = m_v3_m30["yearly_c08"][i]; m15_h = m_v3_m15["yearly_h05"][i]
        print(f"  {y}: 3C7H={c7['ret']*100:+6.1f}%/{c7['mdd']*100:5.1f}% | "
              f"v2={v2['ret']*100:+6.1f}%/{v2['mdd']*100:5.1f}% | "
              f"v3_ma30_c05={m30_05['ret']*100:+6.1f}%/{m30_05['mdd']*100:5.1f}% | "
              f"v3_ma30_c08={m30_08['ret']*100:+6.1f}%/{m30_08['mdd']*100:5.1f}% | "
              f"v3_ma15_h05={m15_h['ret']*100:+6.1f}%/{m15_h['mdd']*100:5.1f}%")

    print("\n=== Survivorship Stress & Crises & Holdings ===")
    print("surv:", {k: (round(v["ann_median"]*100,1), round(v["mdd_median"]*100,1), round(v["sharpe_median"],2)) for k, v in surv.items()})
    print("crises:", {k: {m: (round(d["ret"]*100,1), round(d["mdd"]*100,1)) for m, d in v.items()} for k, v in crises.items()})
    print("holdings:", out["holdings_summary"])


if __name__ == "__main__":
    main()
