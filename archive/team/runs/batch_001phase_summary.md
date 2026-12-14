# Batch 001phase — 回测结果摘要

- 生成时间：2026-11-05 22:46:42
- spec 数：**6**（错误 0）
- 耗时：**6.5s**（1076.6 ms/spec）
- harness md5：`75627ee95f1359afea1b0ab72474d522`
- 口径：`stop_exec=next`（主，t 日收盘触发→t+1 收盘卖出）；`same`/`real`/`fresh` 为敏感性列
- 成本：主 0.5%/边（fixed）；real = 佣金0.025%+印花0.05%+过户0.001%+滑点0.2%/边+100股整手
- 网格：`dates[300]` 相位，一直排到数据末端（v1.1 修正）；phase=0；win_period 只计完整段
- 判定：total_2026≥60% / mdd≥-15% / win_period≥80%（主口径 = 无后缀列）

## 1. 分层计数

| Tier | 数量 | 含义 |
|---|---|---|
| A | 2 | total≥60% & mdd≤15% & win_period≥80%（待审计） |
| A-ann | 0 | ann≥60% & mdd≤15% & win_period≥80% |
| B | 1 | total≥60% & mdd≤15%，胜率未达标 |
| C | 1 | 三项中满足两项 |
| ERROR | 0 | 运行失败 |

## 2. Tier A（total≥60% & mdd≤15% & win_period≥80%）

| id | group | selector | n | R | exit | stop_exec | total | ann | mdd | win_period | n_periods | win_trade | n_trades | win_month | fresh_2026 | total_same | total_real | win_period_2025 | total_2025 | mdd_2025 | exposure_target | exposure | n_sleeves | sleeve_offsets | n_hold_avg | n_hold_max | n_distinct_names | n_hold_star | n_stop_events | anchor_first_date | phase_pass_count | fresh_gap_pp | close | flags |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| bphase_amihud60_N8_R30_retail_offp5 | P0_phase_probe | amihud_60 | 8 | 30 | none | next | +72.5% | +98.0% | -14.5% | +83.3% | 6 | +58.9% | 56.0 | +80.0% | +64.8% | +72.5% | +76.4% | +85.7% | +143.4% | -10.8% | 1.000 | 1.000 | 1 |  | 8.0 | 8.0 | 27.0 | 0.0 | 0.0 | 2024-02-06 | 2.0 | 7.698700000000002 | 0.968 | LOW_WIN_TRADE,PHASE_LUCK |
| bphase_amihud60_N5_R30_retail_off0 | P0_phase_probe | amihud_60 | 5 | 30 | none | next | +77.0% | +104.6% | -13.9% | +83.3% | 6 | +55.9% | 34.0 | +70.0% | +67.4% | +77.0% | +80.4% | +85.7% | +120.8% | -11.0% | 1.000 | 0.985 | 1 |  | 4.925373 | 5.0 | 18.0 | 0.0 | 0.0 | 2024-01-30 | 1.0 | 9.554799999999997 | 0.925 | LOW_WIN_TRADE,PHASE_LUCK |

## 3. Tier A-ann（年化口径）

_无_

## 4. Tier B（收益+回撤达标，胜率差一口气）

| id | group | selector | n | R | exit | stop_exec | total | ann | mdd | win_period | n_periods | win_trade | n_trades | win_month | fresh_2026 | total_same | total_real | win_period_2025 | total_2025 | mdd_2025 | exposure_target | exposure | n_sleeves | sleeve_offsets | n_hold_avg | n_hold_max | n_distinct_names | n_hold_star | n_stop_events | anchor_first_date | phase_pass_count | fresh_gap_pp | close | flags |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| bphase_amihud60_N8_R30_retail_off0 | P0_phase_probe | amihud_60 | 8 | 30 | none | next | +60.0% | +80.3% | -14.1% | +66.7% | 6 | +53.6% | 56.0 | +70.0% | +46.7% | +60.0% | +64.5% | +100.0% | +100.6% | -18.3% | 1.000 | 1.000 | 1 |  | 8.0 | 8.0 | 27.0 | 0.0 | 0.0 | 2024-01-30 | 2.0 | 13.2959 | 0.785 | FRESH_GAP,LOW_WIN_TRADE,PHASE_LUCK |

## 5. Tier C（三项中满足两项）

| id | group | selector | n | R | exit | stop_exec | total | ann | mdd | win_period | n_periods | win_trade | n_trades | win_month | fresh_2026 | total_same | total_real | win_period_2025 | total_2025 | mdd_2025 | exposure_target | exposure | n_sleeves | sleeve_offsets | n_hold_avg | n_hold_max | n_distinct_names | n_hold_star | n_stop_events | anchor_first_date | phase_pass_count | fresh_gap_pp | close | flags |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| bphase_amihud60_N5_R30_retail_offm5 | P0_phase_probe | amihud_60 | 5 | 30 | none | next | +104.9% | +145.8% | -17.5% | +83.3% | 6 | +65.7% | 35.0 | +80.0% | +98.9% | +104.9% | +108.0% | +100.0% | +137.4% | -15.0% | 1.000 | 1.000 | 1 |  | 5.0 | 5.0 | 19.0 | 0.0 | 0.0 | 2024-01-23 | nan | 5.974999999999985 | 1.000 |  |

## 6. 最接近的 10 个（未分层，按接近度）

| id | group | selector | n | R | exit | stop_exec | total | ann | mdd | win_period | n_periods | win_trade | n_trades | win_month | fresh_2026 | total_same | total_real | win_period_2025 | total_2025 | mdd_2025 | exposure_target | exposure | n_sleeves | sleeve_offsets | n_hold_avg | n_hold_max | n_distinct_names | n_hold_star | n_stop_events | anchor_first_date | phase_pass_count | fresh_gap_pp | close | flags |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| bphase_amihud60_N5_R30_retail_offp5 | P0_phase_probe | amihud_60 | 5 | 30 | none | next | +105.7% | +147.0% | -17.1% | +66.7% | 6 | +57.1% | 35.0 | +80.0% | +97.6% | +105.7% | +110.4% | +85.7% | +123.4% | -9.7% | 1.000 | 1.000 | 1 |  | 5.0 | 5.0 | 17.0 | 0.0 | 0.0 | 2024-02-06 | nan | 8.124600000000004 | 0.833 | LOW_WIN_TRADE |
| bphase_amihud60_N8_R30_retail_offm5 | P0_phase_probe | amihud_60 | 8 | 30 | none | next | +44.5% | +58.7% | -16.9% | +66.7% | 6 | +51.8% | 56.0 | +50.0% | +39.2% | +44.5% | +47.6% | +100.0% | +118.8% | -18.8% | 1.000 | 1.000 | 1 |  | 8.0 | 8.0 | 27.0 | 0.0 | 0.0 | 2024-01-23 | nan | 5.259999999999998 | 0.618 | LOW_WIN_TRADE |

## 7. Top 20（按 total_2026 排序）

## Top20

| id | group | selector | n | R | exit | stop_exec | total | ann | mdd | win_period | n_periods | win_trade | n_trades | win_month | fresh_2026 | total_same | total_real | win_period_2025 | total_2025 | mdd_2025 | exposure_target | exposure | n_sleeves | sleeve_offsets | n_hold_avg | n_hold_max | n_distinct_names | n_hold_star | n_stop_events | anchor_first_date | phase_pass_count | fresh_gap_pp | close | flags |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| bphase_amihud60_N5_R30_retail_offp5 | P0_phase_probe | amihud_60 | 5 | 30 | none | next | +105.7% | +147.0% | -17.1% | +66.7% | 6 | +57.1% | 35.0 | +80.0% | +97.6% | +105.7% | +110.4% | +85.7% | +123.4% | -9.7% | 1.000 | 1.000 | 1 |  | 5.0 | 5.0 | 17.0 | 0.0 | 0.0 | 2024-02-06 | nan | 8.124600000000004 | 0.833 | LOW_WIN_TRADE |
| bphase_amihud60_N5_R30_retail_offm5 | P0_phase_probe | amihud_60 | 5 | 30 | none | next | +104.9% | +145.8% | -17.5% | +83.3% | 6 | +65.7% | 35.0 | +80.0% | +98.9% | +104.9% | +108.0% | +100.0% | +137.4% | -15.0% | 1.000 | 1.000 | 1 |  | 5.0 | 5.0 | 19.0 | 0.0 | 0.0 | 2024-01-23 | nan | 5.974999999999985 | 1.000 |  |
| bphase_amihud60_N5_R30_retail_off0 | P0_phase_probe | amihud_60 | 5 | 30 | none | next | +77.0% | +104.6% | -13.9% | +83.3% | 6 | +55.9% | 34.0 | +70.0% | +67.4% | +77.0% | +80.4% | +85.7% | +120.8% | -11.0% | 1.000 | 0.985 | 1 |  | 4.925373 | 5.0 | 18.0 | 0.0 | 0.0 | 2024-01-30 | 1.0 | 9.554799999999997 | 0.925 | LOW_WIN_TRADE,PHASE_LUCK |
| bphase_amihud60_N8_R30_retail_offp5 | P0_phase_probe | amihud_60 | 8 | 30 | none | next | +72.5% | +98.0% | -14.5% | +83.3% | 6 | +58.9% | 56.0 | +80.0% | +64.8% | +72.5% | +76.4% | +85.7% | +143.4% | -10.8% | 1.000 | 1.000 | 1 |  | 8.0 | 8.0 | 27.0 | 0.0 | 0.0 | 2024-02-06 | 2.0 | 7.698700000000002 | 0.968 | LOW_WIN_TRADE,PHASE_LUCK |
| bphase_amihud60_N8_R30_retail_off0 | P0_phase_probe | amihud_60 | 8 | 30 | none | next | +60.0% | +80.3% | -14.1% | +66.7% | 6 | +53.6% | 56.0 | +70.0% | +46.7% | +60.0% | +64.5% | +100.0% | +100.6% | -18.3% | 1.000 | 1.000 | 1 |  | 8.0 | 8.0 | 27.0 | 0.0 | 0.0 | 2024-01-30 | 2.0 | 13.2959 | 0.785 | FRESH_GAP,LOW_WIN_TRADE,PHASE_LUCK |
| bphase_amihud60_N8_R30_retail_offm5 | P0_phase_probe | amihud_60 | 8 | 30 | none | next | +44.5% | +58.7% | -16.9% | +66.7% | 6 | +51.8% | 56.0 | +50.0% | +39.2% | +44.5% | +47.6% | +100.0% | +118.8% | -18.8% | 1.000 | 1.000 | 1 |  | 8.0 | 8.0 | 27.0 | 0.0 | 0.0 | 2024-01-23 | nan | 5.259999999999998 | 0.618 | LOW_WIN_TRADE |

## 8. 按维度聚合

### group

| group | n | total 中位 | total 最大 | mdd 中位 | win_period 中位 | A | B |
|---|---|---|---|---|---|---|---|
| P0_phase_probe | 6 | +74.7% | +105.7% | -15.7% | +75.0% | 2 | 1 |

### selector

| selector | n | total 中位 | total 最大 | mdd 中位 | win_period 中位 | A | B |
|---|---|---|---|---|---|---|---|
| amihud_60 | 6 | +74.7% | +105.7% | -15.7% | +75.0% | 2 | 1 |

### R

| R | n | total 中位 | total 最大 | mdd 中位 | win_period 中位 | A | B |
|---|---|---|---|---|---|---|---|
| 30 | 6 | +74.7% | +105.7% | -15.7% | +75.0% | 2 | 1 |

### exit

| exit | n | total 中位 | total 最大 | mdd 中位 | win_period 中位 | A | B |
|---|---|---|---|---|---|---|---|
| none | 6 | +74.7% | +105.7% | -15.7% | +75.0% | 2 | 1 |

## 9. 分布（total_2026）

- 分位：p0=+44.5%  p10=+52.3%  p25=+63.1%  p50=+74.7%  p75=+97.9%  p90=+105.3%  p100=+105.7%
- 满足 total≥60%：5 / 6
- 满足 mdd≥-15%：3 / 6
- 满足 win_period≥80%：3 / 6

## 10. 相位扫描（phase = -10/-5/0/+5/+10 交易日，Tier 候选）

| id | phase | total | mdd | win_period | n_periods |
|---|---|---|---|---|---|
| bphase_amihud60_N8_R30_retail_offp5 | -10 | +54.4% | -17.5% | +66.7% | 6.0 |
| bphase_amihud60_N8_R30_retail_offp5 | -5 | +44.5% | -16.9% | +66.7% | 6.0 |
| bphase_amihud60_N8_R30_retail_offp5 | +0 | +60.0% | -14.1% | +66.7% | 6.0 |
| bphase_amihud60_N8_R30_retail_offp5 | +5 | +72.5% | -14.5% | +83.3% | 6.0 |
| bphase_amihud60_N8_R30_retail_offp5 | +10 | +62.7% | -13.7% | +80.0% | 5.0 |
| bphase_amihud60_N5_R30_retail_off0 | -10 | +72.1% | -16.4% | +83.3% | 6.0 |
| bphase_amihud60_N5_R30_retail_off0 | -5 | +104.9% | -17.5% | +83.3% | 6.0 |
| bphase_amihud60_N5_R30_retail_off0 | +0 | +77.0% | -13.9% | +83.3% | 6.0 |
| bphase_amihud60_N5_R30_retail_off0 | +5 | +105.7% | -17.1% | +66.7% | 6.0 |
| bphase_amihud60_N5_R30_retail_off0 | +10 | +62.3% | -15.4% | +80.0% | 5.0 |
| bphase_amihud60_N8_R30_retail_off0 | -10 | +54.4% | -17.5% | +66.7% | 6.0 |
| bphase_amihud60_N8_R30_retail_off0 | -5 | +44.5% | -16.9% | +66.7% | 6.0 |
| bphase_amihud60_N8_R30_retail_off0 | +0 | +60.0% | -14.1% | +66.7% | 6.0 |
| bphase_amihud60_N8_R30_retail_off0 | +5 | +72.5% | -14.5% | +83.3% | 6.0 |
| bphase_amihud60_N8_R30_retail_off0 | +10 | +62.7% | -13.7% | +80.0% | 5.0 |

相位通过数（三线同时满足的档数，≥3 才不看 PHASE_LUCK）：

- bphase_amihud60_N8_R30_retail_offp5: **2/5**
- bphase_amihud60_N5_R30_retail_off0: **1/5**
- bphase_amihud60_N8_R30_retail_off0: **2/5**

## 10b. 相位通过数（5 档中三线全过几档）

| id | phase_pass | total | mdd | win_period | fresh_2026 | fresh_gap_pp |
|---|---|---|---|---|---|---|
| bphase_amihud60_N8_R30_retail_offp5 | **2/5** | +72.5% | -14.5% | +83.3% | +64.8% | 7.7 |
| bphase_amihud60_N8_R30_retail_off0 | **2/5** | +60.0% | -14.1% | +66.7% | +46.7% | 13.3 |
| bphase_amihud60_N5_R30_retail_off0 | **1/5** | +77.0% | -13.9% | +83.3% | +67.4% | 9.6 |

## 11. 可复现性抽检（同 spec 跑两次，除耗时外必须完全一致）

- `bphase_amihud60_N5_R30_retail_offm5`：差异字段 0 个 ✅
- `bphase_amihud60_N5_R30_retail_off0`：差异字段 0 个 ✅
- `bphase_amihud60_N5_R30_retail_offp5`：差异字段 0 个 ✅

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
