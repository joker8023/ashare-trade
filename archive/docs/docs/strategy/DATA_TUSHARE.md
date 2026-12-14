# Tushare 前复权数据：重建与验证

> 生成 2026-12-10
> 脚本：`research/fetch_tushare_daily.py`（全量拉取）、`research/build_tushare_pivots.py`（重建）、
> `research/compare_tushare_sina_pivots.py` + `research/audit_current_pivots.py`（验证）

## 0. 结论速览

| 项 | 结论 |
|---|---|
| 数据源 | **Tushare `daily`（股票）+ `index_daily`（000852）**，2010-01-04 ~ 2026-12-09 |
| 覆盖 | **4112 个交易日 × 5030 只**，长表 13,009,774 行 |
| 复权 | `close/pre_close` 反向链式生成前复权；**最新日 qfq=raw 偏移 0 只** |
| qfq/raw 一致性 | 异常日中位 6、p99 20、最大 34，0 只 >50 |
| 数据卫生 | 零成交旧 bar 0 条（新浪 22 条） |
| 主要修正 | 新浪 56 只 qfq 水平偏移；新浪若干 qfq 因子错误（000536/600691/002326 等） |
| 股本/市值 | **东财 F10 事件面板**（5030 只全量；vs 巨潮官方 20 只中位误差 2.2e-8）；静态快照已废弃 |
| 遗留 | Tushare `daily_basic` 限频 5 次/天，官方股本待额度恢复后替换 |

## 1. 数据资产

| 路径 | 内容 |
|---|---|
| `data/_tushare_daily_cache/<YYYYMMDD>.pkl` | Tushare `daily` 逐日缓存，4112 天 |
| `data/_em_share_history/<code>.pkl` | 东财 F10 股本变更历史缓存，5030 只 |
| `data/em_share_panel.pkl` | 东财逐日股本面板，4112 日 × 5030 只 |
| `data/pivots_tushare.pkl` | 规范数据集（qfq OHLCV/amount + raw_close + outstanding_share + mktcap + shares） |
| `data/pivots_tushare_em_shares.pkl` | 东财事件股本版快照 |
| `data/pivots_tushare_sina_shares.pkl` | 新浪逐日股本版，对照用 |
| `data/pivots_2020_clean_static_20261210.pkl` | 旧静态股本版，回退/对照用 |
| `data/pivots_tushare_20261209.pkl` | 同日快照 |
| `data/ashare_daily_tushare.pkl` | 长表 13,009,774 行 × 10 列 |
| `data/pivots_2020_clean.pkl` | **引擎默认入口，已切换为东财事件股本版** |
| `data/pivots_sina_v2.pkl` | 新浪版保留，回退用 |
| `results/_cache/index_000852.pkl` | Tushare `index_daily` 全量，4356 行 2009-01-05 ~ 2026-12-09；旧缓存备份 `.bak_20261210` |

## 2. 前复权定义

Tushare `daily.pre_close` 是除权调整后的昨收：

```
Q_T = close_T
Q_t = Q_{t+1} × pre_close_{t+1} / close_{t+1}
```

OHLC 用同一比例缩放；volume = `vol × 100`；amount = `amount × 1000`。
不需要 `adj_factor`（当前 token 该接口限频 1 次/小时）。

## 3. 验证

| 检查 | 结果 |
|---|---|
| 结构 | 日期/代码 0 重复，非正价格 0，OHLC 错误 0 |
| 有效价格占比 | 62.9% |
| qfq/raw 异常日 | 中位 6、p90 15、p99 20、最大 34、>50 为 0 |
| 最新日 qfq vs raw | 0 只偏移（新浪 56 只，最大 5.43%） |
| 零成交旧 bar | 0（新浪 22） |
| raw vs 新浪 | 13,007,857 观测；中位/p99 为 0；>0.1% 仅 653 |
| qfq 日收益 vs 新浪 | 中位 0.015%、p99 0.25%、>1% 472 |

新浪 vs Tushare 已确认的 qfq 因子错误：

| 日期 | 代码 | 新浪 qfq 收益 | Tushare qfq 收益 | 说明 |
|---|---|---:|---:|---|
| 2015-07-09 | 600691 | +10.54% | +0.25% | 新浪过度调整 |
| 2019-09-30 | 002326 | -2.34% | -6.24% | 新浪少调整 |
| 2017-04-24 | 000409 | -7.23% | -9.97% | 新浪少调整 |
| 2011-03-25 | 000536 | +1.70% | -0.97% | 新浪错误除权（Tushare dividend 显示当日无除权） |

## 4. 流通股本 / 市值

- **价格/qfq/成交量/成交额 100% Tushare；股本/市值采用东财 F10 事件面板**，不再是静态快照。
- 三种口径与结论：

| 口径 | 文件 | 结论 |
|---|---|---|
| 最新静态股本 | `pivots_2020_clean_static_20261210.pkl` | 2020-06-30 截面 55.1% 股票与最新股本差 >20%；F1 2%~15% 池与逐日口径 Jaccard 中位仅 0.184，废弃 |
| 新浪逐日 | `pivots_tushare_sina_shares.pkl` | 中位误差 ~2e-8，但 1.35% 股票-日 >1%、0.63% >5%；部分股票在变更日滞后 1 天到数月 |
| **东财事件（采用）** | `pivots_tushare_em_shares.pkl` | vs 巨潮官方 20 只全部中位误差 ≤0.1%（中位 2.2e-8）；1.63% 股票-日 >1%、0.48% >5% |

- 实现：
  - `research/fetch_em_share_history.py`：5030 只全量抓取，约 9 分钟，0 失败，缓存可续跑；
  - `research/build_em_share_panel.py`：拼 4112×5030 面板；首条东财 A 股流通记录之前回退新浪，之后用东财事件值；
  - `build_tushare_pivots.py --shares-source em_history`：重建 pivots。
- 口径：
  - `outstanding_share` = 东财 `已上市流通A股`（缺失时 `已流通股份`），单位为股；
  - `mktcap = raw_close × outstanding_share`；
  - `shares = mktcap(最新)/close(最新)`。
- F1 v2 回测影响：`3C15S-H2` 现券 0.8% 由 20.5%/-33.0%/1.11 变为 **19.7%/-33.1%/1.07**；
  现券 0.5% 由 23.5% 变为 22.7%；对冲 5% 贴水由 33.9% 变为 32.3%。当前 25 只持仓不变。
- 遗留：Tushare `daily_basic` 仍是官方首选；当前 token 限频 5 次/天，等额度或权限恢复后可替换。
- 校验报告：`results/shares_validation_cninfo_20261210.md`、`results/shares_validation_20261210.md`、`results/share_source_impact_20261210.md`。

## 5. 复现

```bash
# 全量拉取（约 90 分钟，50 次/分钟）
.venv/bin/python research/fetch_tushare_daily.py

# 股本：抓东财 F10 历史 + 拼面板
.venv/bin/python research/fetch_em_share_history.py --workers 4 --sleep 0.2
.venv/bin/python research/build_em_share_panel.py

# 重建（东财事件股本）
.venv/bin/python research/build_tushare_pivots.py --universe current --shares-source em_history

# 对照 + 审计
.venv/bin/python research/compare_tushare_sina_pivots.py
.venv/bin/python research/audit_current_pivots.py \
  --piv data/pivots_tushare.pkl --long ashare_daily_tushare.pkl \
  --out results/data_audit_tushare.json

# 股本专项校验
.venv/bin/python research/validate_shares_cninfo.py --n 20
.venv/bin/python research/validate_shares_em.py --piv data/pivots_tushare_sina_shares.pkl --n 60
.venv/bin/python research/compare_share_sources.py
```

回退新浪：`ASHARE_PIVOTS=pivots_sina_v2.pkl .venv/bin/python research/f1_periods.py`
