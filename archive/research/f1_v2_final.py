"""
F1 v2 最终验证与实盘持仓生成（3C15S-H2）
========================================
针对 review 发现的问题逐项修复后的稳健版本：
  1. 选股：amihud_60 降序；上市>=250日、adv20>500万、daily mktcap 分位 0.02~0.15
  2. 新增 ST 过滤（st_filter=True）：剔除近 250 日最大 |涨跌| <= 5.5% 的风险警示/5%限制股
  3. 扩大容量与分散：3 错峰 cohort（0/20/40）× N=15（合计 45 槽位）
  4. 控制科创板偏科：每个 cohort 限制 STAR(688) <= 5 只（总组合 STAR 上限 33.3%）
  5. 真实可成交执行（tradable=True）：t+1 涨停/停牌不买（保留现金）；卖出日跌停/停牌顺延至开板/复牌卖出；独立子账户不跨相位日频调仓
  6. 降低择时换手：000852 MA15 加 ±2.0% 滞回带（hyst=0.020，cut=0.20）
  7. 真实口径评估：
     - 现券模式（cash）：r * scale - |Δscale| * stock_cost（按 0.5% / 0.8% / 1.0% 压测）
     - 对冲模式（hedge）：r - (1 - scale) * r_idx - |Δscale| * 0.02% - (1 - scale) * basis_ann/252

输出：
  results/f1_v2_20261204.json
  results/f1_v2_daily_20261204.csv
  results/f1_v2_holdings_20261204.csv
  results/f1_v2_report_20261204.md
"""
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from research.f1_lab import (
    Data, _select_picks, run, run_cohorts, run_cohorts_realistic, ma_scale,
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


def pack_periods(r, periods):
    return {k: slice_stats(r, a, b) for k, (a, b) in periods.items()}


def pack_yearly(r):
    out = []
    for y in YEARS:
        x = r[r.index.year == y]
        s = stats(x)
        eq = (1 + x).cumprod() if len(x) else pd.Series([1.0])
        out.append({
            "year": y,
            "ret": float(eq.iloc[-1] - 1) if len(x) else None,
            "mdd": s["mdd"],
            "sharpe": s["sharpe"],
            "n": len(x),
        })
    return out


def pack_trailing(r):
    out = []
    for lab, nd in WINDOWS:
        x = r.iloc[-nd:] if len(r) >= nd else r
        s = stats(x)
        eq = (1 + x).cumprod()
        out.append({
            "window": lab,
            "ret": float(eq.iloc[-1] - 1),
            "ann": s["ann"],
            "mdd": s["mdd"],
            "sharpe": s["sharpe"],
        })
    return out


def eval_suite(name, r, trn, s, D, periods):
    r = r[r.index >= pd.Timestamp(COMMON_START)]
    s = s.reindex(r.index)
    trn = trn.reindex(r.index).fillna(0.0)
    yrs = len(r) / 252.0

    g_cash, n_c05, t_turn = evaluate(r, s, timing_cost=0.005, mode="cash")
    _, n_c08, _ = evaluate(r, s, timing_cost=0.008, mode="cash")
    _, n_c10, _ = evaluate(r, s, timing_cost=0.010, mode="cash")

    g_hdg, n_h00, _ = evaluate(r, s, timing_cost=0.0002, mode="hedge", idx_ret=D.idx_ret, basis_ann=0.00)
    _, n_h05, _ = evaluate(r, s, timing_cost=0.0002, mode="hedge", idx_ret=D.idx_ret, basis_ann=0.05)
    _, n_h08, _ = evaluate(r, s, timing_cost=0.0002, mode="hedge", idx_ret=D.idx_ret, basis_ann=0.08)

    return {
        "name": name,
        "timing_turn_pa": float(t_turn.sum() / yrs),
        "stock_turn_pa": float((trn * s).sum() / yrs),
        "bare": pack_periods(r, periods),
        "cash_gross": pack_periods(g_cash, periods),
        "cash_05": pack_periods(n_c05, periods),
        "cash_08": pack_periods(n_c08, periods),
        "cash_10": pack_periods(n_c10, periods),
        "hedge_gross": pack_periods(g_hdg, periods),
        "hedge_00": pack_periods(n_h00, periods),
        "hedge_05": pack_periods(n_h05, periods),
        "hedge_08": pack_periods(n_h08, periods),
        "yearly_cash_05": pack_yearly(n_c05),
        "yearly_cash_08": pack_yearly(n_c08),
        "yearly_hedge_05": pack_yearly(n_h05),
        "trailing_cash_05": pack_trailing(n_c05),
        "trailing_cash_08": pack_trailing(n_c08),
        "trailing_hedge_05": pack_trailing(n_h05),
        "series": {
            "bare": r, "scale": s,
            "cash_05": n_c05, "cash_08": n_c08,
            "hedge_gross": g_hdg, "hedge_05": n_h05,
        },
    }


def current_holdings(D, n=15, star_cap=5):
    dates = D.dates
    last_dt = dates[-1]
    rows = []
    for off in (0, 20, 40):
        ii = [i for i in range(300 + off, len(dates) - 1, 60)][-1]
        t, t1 = dates[ii], dates[ii + 1]
        t2 = dates[min(ii + 1 + 60, len(dates) - 1)]
        picks = _select_picks(
            D, t, n=n, size=(0.02, 0.15), min_adv=5e6,
            star_cap=star_cap, cap_mode="daily", st_filter=True,
        )
        for code in picks:
            rows.append({
                "cohort": f"offset{off}",
                "signal": str(t.date()),
                "buy": str(t1.date()),
                "sell": str(t2.date()),
                "code": code,
                "board": board_of(code),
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

    # 0. Original F1 N4 (daily mktcap + MA15 cut 0.2) for reference
    r_n4 = run(D, n=4, rebal=60, cap_mode="daily")
    r_n4 = r_n4[r_n4.index >= pd.Timestamp(COMMON_START)]
    s_n4 = ma_scale(r_n4, D.idx, ma=15, cut=0.2, hyst=0.0)
    _, n4_etf, _ = evaluate(r_n4, s_n4, timing_cost=0.001, mode="cash")
    _, n4_cash05, _ = evaluate(r_n4, s_n4, timing_cost=0.005, mode="cash")

    # 0b. Legacy 3C7-H (ETF 0.1% reference)
    r_3c7_leg = run_cohorts(D, offsets=(0, 20, 40), n=7, rebal=60, cap_mode="daily")
    s_3c7_leg = ma_scale(r_3c7_leg, D.idx, ma=15, cut=0.2, hyst=0.005)
    _, c7_leg_etf, _ = evaluate(r_3c7_leg, s_3c7_leg, timing_cost=0.001, mode="cash")

    # 1. Old 3C7-H under honest realistic simulator (baseline for fair comparison)
    r_3c7, trn_3c7, dg_3c7 = run_cohorts_realistic(
        D, offsets=(0, 20, 40), n=7, rebal=60, cost=0.005,
        star_cap=None, st_filter=True, tradable=True,
    )
    s_3c7 = ma_scale(r_3c7, D.idx, ma=15, cut=0.2, hyst=0.005)
    m_3c7 = eval_suite("3C7-H (realistic)", r_3c7, trn_3c7, s_3c7, D, periods)

    # 2. 3C15-H2 (no STAR cap, hyst=0.020)
    r_15, trn_15, dg_15 = run_cohorts_realistic(
        D, offsets=(0, 20, 40), n=15, rebal=60, cost=0.005,
        star_cap=None, st_filter=True, tradable=True,
    )
    s_15 = ma_scale(r_15, D.idx, ma=15, cut=0.2, hyst=0.020)
    m_15 = eval_suite("3C15-H2 (no STAR cap)", r_15, trn_15, s_15, D, periods)

    # 3. Recommended F1 v2: 3C15S-H2 (star_cap=5 per cohort -> max 33.3% STAR, hyst=0.020)
    r_15s, trn_15s, dg_15s = run_cohorts_realistic(
        D, offsets=(0, 20, 40), n=15, rebal=60, cost=0.005,
        star_cap=5, st_filter=True, tradable=True,
    )
    s_15s = ma_scale(r_15s, D.idx, ma=15, cut=0.2, hyst=0.020)
    m_15s = eval_suite("3C15S-H2 (v2 recommended)", r_15s, trn_15s, s_15s, D, periods)

    # Survivorship stress on v2 cash_05, cash_08, hedge_05
    surv = {
        "cash_05_delist3pct": survivorship_stress(m_15s["series"]["cash_05"], n_slots=45, annual_delist_prob=0.03, delist_loss=-0.60),
        "cash_08_delist3pct": survivorship_stress(m_15s["series"]["cash_08"], n_slots=45, annual_delist_prob=0.03, delist_loss=-0.60),
        "cash_08_delist5pct": survivorship_stress(m_15s["series"]["cash_08"], n_slots=45, annual_delist_prob=0.05, delist_loss=-0.60),
        "hedge_05_delist3pct": survivorship_stress(m_15s["series"]["hedge_05"], n_slots=45, annual_delist_prob=0.03, delist_loss=-0.60),
    }

    # Crisis windows
    crises = {}
    for lab, a, b in [("2015_crash", "2015-06-01", "2015-09-30"),
                       ("2018_bear", "2018-01-01", "2018-12-31"),
                       ("2024_microcap", "2024-01-01", "2024-02-29")]:
        crises[lab] = {}
        for k in ["cash_05", "cash_08", "hedge_05"]:
            x = m_15s["series"][k].loc[a:b]
            eq = (1 + x).cumprod()
            crises[lab][k] = {"ret": float(eq.iloc[-1] - 1), "mdd": float((eq / eq.cummax() - 1).min())}

    # Holdings & ADV diagnostics
    h = current_holdings(D, n=15, star_cap=5)
    h.to_csv(f"results/f1_v2_holdings_{tag}.csv", index=False)

    # Daily CSV
    daily = pd.DataFrame({
        "n4_net_etf": n4_etf,
        "c7h_leg_net_etf": c7_leg_etf,
        "c7h_cash_05": m_3c7["series"]["cash_05"],
        "c7h_cash_08": m_3c7["series"]["cash_08"],
        "c7h_hedge_05": m_3c7["series"]["hedge_05"],
        "v2_bare": m_15s["series"]["bare"],
        "v2_scale": m_15s["series"]["scale"],
        "v2_cash_05": m_15s["series"]["cash_05"],
        "v2_cash_08": m_15s["series"]["cash_08"],
        "v2_hedge_05": m_15s["series"]["hedge_05"],
    })
    daily.index.name = "date"
    daily.to_csv(f"results/f1_v2_daily_{tag}.csv")

    # Save JSON (drop raw series)
    def clean(d):
        return {k: v for k, v in d.items() if k != "series"}

    out = {
        "asof": asof_str,
        "common_start": COMMON_START,
        "diagnostics": {"3c7h": dg_3c7, "3c15": dg_15, "3c15s": dg_15s},
        "models": {
            "n4_net_etf": {"trailing": pack_trailing(n4_etf), "yearly": pack_yearly(n4_etf), "full": slice_stats(n4_etf, COMMON_START, asof_str)},
            "n4_cash_05": {"trailing": pack_trailing(n4_cash05), "yearly": pack_yearly(n4_cash05), "full": slice_stats(n4_cash05, COMMON_START, asof_str)},
            "c7h_leg_etf": {"trailing": pack_trailing(c7_leg_etf), "yearly": pack_yearly(c7_leg_etf), "full": slice_stats(c7_leg_etf, COMMON_START, asof_str)},
            "3c7h": clean(m_3c7),
            "3c15_h2": clean(m_15),
            "3c15s_h2": clean(m_15s),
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
    Path(f"results/f1_v2_{tag}.json").write_text(json.dumps(out, ensure_ascii=False, indent=2))

    # Build period report markdown
    def fp(v):
        return "—" if v is None or (isinstance(v, float) and np.isnan(v)) else f"{v*100:+.2f}%"
    def fm(v):
        return "—" if v is None or (isinstance(v, float) and np.isnan(v)) else f"{v*100:.2f}%"

    md = [
        f"# F1 策略滚动区间与历年收益/最大回撤报告（截至 {asof_str}）\n",
        f"> 数据：`data/pivots_2020_clean.pkl`（2010-01-04 ~ {asof_str}，5030 只，共同起算 `2011-09-27`）",
        f"> 复现：`.venv/bin/python research/f1_v2_final.py`\n",
        "## 1. 滚动区间（1m / 3m / 6m / 1y / 2y / 3y）\n",
        "| 窗口 | 原版 N4 (净ETF) | 旧 3C7-H (诚实现券0.8%) | v2 `3C15S-H2` 现券0.5% | **v2 `3C15S-H2` 现券0.8%(基准)** | v2 `3C15S-H2` 对冲5%贴水 |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for i, (lab, _) in enumerate(WINDOWS):
        a = out["models"]["n4_net_etf"]["trailing"][i]
        b = m_3c7["trailing_cash_08"][i]
        c = m_15s["trailing_cash_05"][i]
        d = m_15s["trailing_cash_08"][i]
        e = m_15s["trailing_hedge_05"][i]
        md.append(
            f"| {lab} | {fp(a['ret'])} / {fm(a['mdd'])} | {fp(b['ret'])} / {fm(b['mdd'])} | "
            f"{fp(c['ret'])} / {fm(c['mdd'])} | **{fp(d['ret'])} / {fm(d['mdd'])}** | {fp(e['ret'])} / {fm(e['mdd'])} |"
        )
    md.append("\n## 2. 历年收益与最大回撤（2016 ~ 2026）\n")
    md.append("| 年份 | 原版 N4 (净ETF) | 旧 3C7-H (诚实现券0.8%) | v2 `3C15S-H2` 现券0.5% | **v2 `3C15S-H2` 现券0.8%(基准)** | v2 `3C15S-H2` 对冲5%贴水 |")
    md.append("|---|---:|---:|---:|---:|---:|")
    for i, y in enumerate(YEARS):
        a = out["models"]["n4_net_etf"]["yearly"][i]
        b = m_3c7["yearly_cash_08"][i]
        c = m_15s["yearly_cash_05"][i]
        d = m_15s["yearly_cash_08"][i]
        e = m_15s["yearly_hedge_05"][i]
        md.append(
            f"| {y} | {fp(a['ret'])} / {fm(a['mdd'])} | {fp(b['ret'])} / {fm(b['mdd'])} | "
            f"{fp(c['ret'])} / {fm(c['mdd'])} | **{fp(d['ret'])} / {fm(d['mdd'])}** | {fp(e['ret'])} / {fm(e['mdd'])} |"
        )
    report_path = Path(f"results/f1_periods_report_{tag}.md")
    report_path.write_text("\n".join(md))

    print(f"asof={asof_str}  common_start={COMMON_START}")
    print("\n" + "\n".join(md[3:]))
    print("\n=== Full Period Summary (2011-09-27 ~ " + asof_str + ") ===")
    print(f"  N4 net_etf         : ann={out['models']['n4_net_etf']['full']['ann']*100:5.1f}%  mdd={out['models']['n4_net_etf']['full']['mdd']*100:6.1f}%  Sh={out['models']['n4_net_etf']['full']['sharpe']:.2f}")
    print(f"  3C7-H leg_etf      : ann={out['models']['c7h_leg_etf']['full']['ann']*100:5.1f}%  mdd={out['models']['c7h_leg_etf']['full']['mdd']*100:6.1f}%  Sh={out['models']['c7h_leg_etf']['full']['sharpe']:.2f}")
    print(f"  3C7-H real cash08  : ann={m_3c7['cash_08']['full']['ann']*100:5.1f}%  mdd={m_3c7['cash_08']['full']['mdd']*100:6.1f}%  Sh={m_3c7['cash_08']['full']['sharpe']:.2f}")
    print(f"  v2 3C15S-H2 cash05 : ann={m_15s['cash_05']['full']['ann']*100:5.1f}%  mdd={m_15s['cash_05']['full']['mdd']*100:6.1f}%  Sh={m_15s['cash_05']['full']['sharpe']:.2f}")
    print(f"  v2 3C15S-H2 cash08 : ann={m_15s['cash_08']['full']['ann']*100:5.1f}%  mdd={m_15s['cash_08']['full']['mdd']*100:6.1f}%  Sh={m_15s['cash_08']['full']['sharpe']:.2f}")
    print(f"  v2 3C15S-H2 hdg05  : ann={m_15s['hedge_05']['full']['ann']*100:5.1f}%  mdd={m_15s['hedge_05']['full']['mdd']*100:6.1f}%  Sh={m_15s['hedge_05']['full']['sharpe']:.2f}")
    print("\nSaved:", report_path, f"results/f1_v2_{tag}.json", f"results/f1_v2_holdings_{tag}.csv")


if __name__ == "__main__":
    main()
