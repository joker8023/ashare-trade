# Batch illiqu_b — 回测结果摘要

- 生成时间：2026-11-09 10:09:49
- spec 数：**3**（错误 0）
- 耗时：**0.7s**（221.1 ms/spec）
- harness md5：`639cbc610b768fc5e95742a1160ea867`
- 口径：`stop_exec=next`（主，t 日收盘触发→t+1 收盘卖出）；`same`/`real`/`fresh` 为敏感性列
- 成本：主 0.5%/边（fixed）；real = 佣金0.025%+印花0.05%+过户0.001%+滑点0.2%/边+100股整手
- 网格：`dates[300]` 相位，一直排到数据末端（v1.1 修正）；phase=0；win_period 只计完整段
- **Round 3 起主表用 fresh 口径**（2026-01-05 空仓起步、基数 1.0、现实费率含 0.2%/边滑点、5 万整手）：`fresh_total / fresh_mdd / fresh_win_period / fresh_win_month / fresh_win_trade / fresh_top3_pnl_share / fresh_exposure`
- 连续口径列（无前缀）保留作参考，不再作为判定主表

## 1. 分层计数

| Tier | 数量 | 含义 |
|---|---|---|
| A | 1 | total≥60% & mdd≤15% & win_period≥80%（待审计） |
| A-ann | 0 | ann≥60% & mdd≤15% & win_period≥80% |
| B | 1 | total≥60% & mdd≤15%，胜率未达标 |
| C | 0 | 三项中满足两项 |
| ERROR | 0 | 运行失败 |

## 2. Tier A（total≥60% & mdd≤15% & win_period≥80%）

| id | group | selector | n | R | exit | stop_exec | total | ann | mdd | win_period | n_periods | win_trade | n_trades | win_month | fresh_total | fresh_mdd | fresh_win_period | fresh_win_month | fresh_win_trade | fresh_n_trades | fresh_calmar | fresh_top3_pnl_share | fresh_exposure | fresh_2026 | total_same | total_real | win_period_2025 | total_2025 | mdd_2025 | exposure_target | exposure | n_sleeves | sleeve_offsets | n_hold_avg | n_hold_max | n_distinct_names | n_hold_star | n_stop_events | anchor_first_date | phase_pass_count | fresh_gap_pp | close | flags |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| bIq_oc_N4_TP45 | oc_probe | oc_illiq_60 | 4 | 30 | tp0.45 | next | +75.7% | +102.7% | -14.1% | +83.3% | 6 | +60.7% | 28.0 | +70.0% | +68.1% | -13.9% | +66.7% | +70.0% | +62.5% | 24.0 | 7.283556 | +66.0% | 0.863363 | +68.1% | +65.1% | +75.7% | +100.0% | +183.3% | -9.6% | 1.000 | 0.906 | 1 |  | 3.751244 | 4.0 | 15.0 | 0.0 | 10.0 | 2024-01-30 | — | 7.625900000000008 | 0.937 |  |

## 3. Tier A-ann（年化口径）

_无_

## 4. Tier B（收益+回撤达标，胜率差一口气）

| id | group | selector | n | R | exit | stop_exec | total | ann | mdd | win_period | n_periods | win_trade | n_trades | win_month | fresh_total | fresh_mdd | fresh_win_period | fresh_win_month | fresh_win_trade | fresh_n_trades | fresh_calmar | fresh_top3_pnl_share | fresh_exposure | fresh_2026 | total_same | total_real | win_period_2025 | total_2025 | mdd_2025 | exposure_target | exposure | n_sleeves | sleeve_offsets | n_hold_avg | n_hold_max | n_distinct_names | n_hold_star | n_stop_events | anchor_first_date | phase_pass_count | fresh_gap_pp | close | flags |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| bIq_oc_N6_TP50 | oc_probe | oc_illiq_60 | 6 | 30 | tp0.5 | next | +64.8% | +87.1% | -12.7% | +66.7% | 6 | +54.8% | 42.0 | +80.0% | +53.5% | -12.1% | +83.3% | +60.0% | +50.0% | 36.0 | 6.428143 | +59.2% | 0.82167 | +53.5% | +58.9% | +64.8% | +100.0% | +151.0% | -11.6% | 1.000 | 0.902 | 1 |  | 5.656716 | 6.0 | 19.0 | 0.0 | 12.0 | 2024-01-30 | — | 11.361699999999997 | 0.704 | FRESH_GAP,LOW_WIN_TRADE |

## 5. Tier C（三项中满足两项）

_无_

## 6. 最接近的 10 个（未分层，按接近度）

| id | group | selector | n | R | exit | stop_exec | total | ann | mdd | win_period | n_periods | win_trade | n_trades | win_month | fresh_total | fresh_mdd | fresh_win_period | fresh_win_month | fresh_win_trade | fresh_n_trades | fresh_calmar | fresh_top3_pnl_share | fresh_exposure | fresh_2026 | total_same | total_real | win_period_2025 | total_2025 | mdd_2025 | exposure_target | exposure | n_sleeves | sleeve_offsets | n_hold_avg | n_hold_max | n_distinct_names | n_hold_star | n_stop_events | anchor_first_date | phase_pass_count | fresh_gap_pp | close | flags |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| bIq_oc_N4_TPnone | oc_probe | oc_illiq_60 | 4 | 30 | none | next | +77.7% | +105.7% | -20.7% | +66.7% | 6 | +57.1% | 28.0 | +70.0% | +71.1% | -20.5% | +66.7% | +70.0% | +62.5% | 24.0 | 5.184514 | +68.8% | 0.949734 | +71.1% | +77.7% | +77.7% | +100.0% | +199.4% | -9.6% | 1.000 | 0.986 | 1 |  | 4.0 | 4.0 | 15.0 | 0.0 | 0.0 | 2024-01-30 | — | 6.639699999999992 | 0.833 | LOW_WIN_TRADE |

## 7. Top 20（按 total_2026 排序）

## Top20

| id | group | selector | n | R | exit | stop_exec | total | ann | mdd | win_period | n_periods | win_trade | n_trades | win_month | fresh_total | fresh_mdd | fresh_win_period | fresh_win_month | fresh_win_trade | fresh_n_trades | fresh_calmar | fresh_top3_pnl_share | fresh_exposure | fresh_2026 | total_same | total_real | win_period_2025 | total_2025 | mdd_2025 | exposure_target | exposure | n_sleeves | sleeve_offsets | n_hold_avg | n_hold_max | n_distinct_names | n_hold_star | n_stop_events | anchor_first_date | phase_pass_count | fresh_gap_pp | close | flags |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| bIq_oc_N4_TPnone | oc_probe | oc_illiq_60 | 4 | 30 | none | next | +77.7% | +105.7% | -20.7% | +66.7% | 6 | +57.1% | 28.0 | +70.0% | +71.1% | -20.5% | +66.7% | +70.0% | +62.5% | 24.0 | 5.184514 | +68.8% | 0.949734 | +71.1% | +77.7% | +77.7% | +100.0% | +199.4% | -9.6% | 1.000 | 0.986 | 1 |  | 4.0 | 4.0 | 15.0 | 0.0 | 0.0 | 2024-01-30 | — | 6.639699999999992 | 0.833 | LOW_WIN_TRADE |
| bIq_oc_N4_TP45 | oc_probe | oc_illiq_60 | 4 | 30 | tp0.45 | next | +75.7% | +102.7% | -14.1% | +83.3% | 6 | +60.7% | 28.0 | +70.0% | +68.1% | -13.9% | +66.7% | +70.0% | +62.5% | 24.0 | 7.283556 | +66.0% | 0.863363 | +68.1% | +65.1% | +75.7% | +100.0% | +183.3% | -9.6% | 1.000 | 0.906 | 1 |  | 3.751244 | 4.0 | 15.0 | 0.0 | 10.0 | 2024-01-30 | — | 7.625900000000008 | 0.937 |  |
| bIq_oc_N6_TP50 | oc_probe | oc_illiq_60 | 6 | 30 | tp0.5 | next | +64.8% | +87.1% | -12.7% | +66.7% | 6 | +54.8% | 42.0 | +80.0% | +53.5% | -12.1% | +83.3% | +60.0% | +50.0% | 36.0 | 6.428143 | +59.2% | 0.82167 | +53.5% | +58.9% | +64.8% | +100.0% | +151.0% | -11.6% | 1.000 | 0.902 | 1 |  | 5.656716 | 6.0 | 19.0 | 0.0 | 12.0 | 2024-01-30 | — | 11.361699999999997 | 0.704 | FRESH_GAP,LOW_WIN_TRADE |

## 8. 按维度聚合

### group

| group | n | total 中位 | total 最大 | mdd 中位 | win_period 中位 | A | B |
|---|---|---|---|---|---|---|---|
| oc_probe | 3 | +75.7% | +77.7% | -14.1% | +66.7% | 1 | 1 |

### selector

| selector | n | total 中位 | total 最大 | mdd 中位 | win_period 中位 | A | B |
|---|---|---|---|---|---|---|---|
| oc_illiq_60 | 3 | +75.7% | +77.7% | -14.1% | +66.7% | 1 | 1 |

### R

| R | n | total 中位 | total 最大 | mdd 中位 | win_period 中位 | A | B |
|---|---|---|---|---|---|---|---|
| 30 | 3 | +75.7% | +77.7% | -14.1% | +66.7% | 1 | 1 |

### exit

| exit | n | total 中位 | total 最大 | mdd 中位 | win_period 中位 | A | B |
|---|---|---|---|---|---|---|---|
| none | 1 | +77.7% | +77.7% | -20.7% | +66.7% | 0 | 0 |
| tp0.45 | 1 | +75.7% | +75.7% | -14.1% | +83.3% | 1 | 0 |
| tp0.5 | 1 | +64.8% | +64.8% | -12.7% | +66.7% | 0 | 1 |

## 9. 分布（total_2026）

- 分位：p0=+64.8%  p10=+67.0%  p25=+70.2%  p50=+75.7%  p75=+76.7%  p90=+77.3%  p100=+77.7%
- 满足 total≥60%：3 / 3
- 满足 mdd≥-15%：2 / 3
- 满足 win_period≥80%：1 / 3

## 11. 可复现性抽检（同 spec 跑两次，除耗时外必须完全一致）

- `bIq_oc_N4_TP45`：差异字段 0 个 ✅
- `bIq_oc_N4_TPnone`：差异字段 0 个 ✅
- `bIq_oc_N6_TP50`：差异字段 0 个 ✅

## 12. 错误 / 跳过

- 无

## 13. harness 限制（引用数字时必须一起引用）

- 涨跌停/停牌不可成交未建模：成交价一律用当日收盘（缺失则 ffill 停牌前收盘）。
- 总股本 shares 为当前快照（非历史），市值分位有轻微前视；与 engine.py / ledger_10k.py 一致。
- 幸存者偏差：数据仅含当前仍上市股票，无法修复。
- 择时 index_ma / dd_breaker 只在调仓日决策（与原仓库策略一致）。
- 现金默认 0 收益；out_asset='bond' 时按 511880 收盘日收益（停牌日按年化 3%/252 兜底）。
- 同一调仓日先执行 pending 止损再换仓：被止损且又入选的股票多付一次双边成本（保守）。
- fresh_2026 的首个调仓日由固定相位决定（R30 = 2026-01-23 信号 / 01-26 建仓），之前为现金。
