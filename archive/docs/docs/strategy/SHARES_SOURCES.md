# 股本数据来源：渠道、验证与选型

> 生成 2026-12-10
> 相关脚本：`research/fetch_em_share_history.py`、`research/build_em_share_panel.py`、
> `research/validate_shares_em.py`、`research/validate_shares_cninfo.py`、`research/compare_share_sources.py`

## 0. 结论

- **当前默认口径**：Tushare `daily` 价格/qfq + **东方财富 F10 股本变更事件面板**（A 股流通股本），
  文件 `data/pivots_2020_clean.pkl`。
- **静态最新股本不可用**：用 2026 年股本乘历史价格，2020 年截面 55.1% 的股票与当时股本差 >20%；
  F1 的 2%~15% 流通市值池与逐日口径 Jaccard 中位仅 **0.184**。
- **新浪逐日可用但不够准**：中位误差 ~2e-8，但 1.35% 股票-日 >1%、0.63% >5%，
  部分股票在股本变更日滞后 1 天到数月（如 300434、301045）。
- **东财事件更准**：20 只 vs 巨潮官方全部中位误差 ≤0.1%（中位 2.2e-8），
  1.63% 股票-日 >1%、0.48% >5%。
- **Tushare `daily_basic` 仍是官方首选**：当前 token 限频 5 次/天，等额度或权限恢复后可替换。

## 1. 渠道对比

| 渠道 | 接口/文件 | 粒度 | 历史覆盖 | 成本 | 评价 |
|---|---|---|---|---|---|
| **Tushare `daily_basic`** | `pro.daily_basic(trade_date=...)` | 日 × 全市场 | 全历史 | 积分/权限；当前 5 次/天 | 官方首选；一次一天全市场，高权限下最快 |
| **东财 F10 股本结构** | `ak.stock_zh_a_gbjg_em(symbol="000001.SZ")` | 股本变更事件 | 上市至今 | 免费，每股 1 次请求 | **当前采用**；事件日期准，字段干净，约 9 分钟抓完 5030 只 |
| **新浪逐日** | `ak.stock_zh_a_daily(..., adjust="qfq")["outstanding_share"]` | 日 | 2010 至今 | 免费，已在本地 | 覆盖全，但部分变更日滞后；可做回退/对照 |
| **巨潮资讯官方** | `ak.stock_share_change_cninfo(symbol, start_date, end_date)` | 股本变更事件 | 上市至今 | 免费，每股 1 次请求 | 官方口径，字段最全；单位混杂（万股），清洗成本高，适合校验 |
| **换手率反推** | 东财 `stock_zh_a_hist` / BaoStock `turn` | 日 | 全历史 | 免费 | `流通股本 ≈ 成交量 / 换手率`；两位小数噪声大，适合交叉验证 |
| **JQData / RiceQuant** | `get_fundamentals(valuation.circulating_market_cap)` | 日 | 全历史 | 付费/试用 | 干净，机构级 |
| **Wind / Choice / CSMAR** | 终端/数据库 | 日 | 全历史 | 付费 | 质量最高，适合机构 |
| **交易所官网 / 通达信 gbbq** | 交易所每日文件 / 本地股本变迁文件 | 日/事件 | 视来源 | 免费 | 官方但接口不稳；gbbq 需本地 TDX 数据 |

单位提醒：

- Tushare `daily_basic.float_share`：**万股**，乘 1e4 得股；
- 东财 `stock_zh_a_gbjg_em`：**股**，直接用；
- 巨潮 `stock_share_change_cninfo`：**万股**，乘 1e4；
- 新浪 `outstanding_share`：**股**。

A+H 公司要用 **A 股流通股本**：

- 东财：`已上市流通A股`（不要用 `已流通股份`，后者可能含 H/B 股）；
- 巨潮：`人民币普通股`（不要用 `已流通股份`）；
- 新浪：`outstanding_share` 本身就是 A 股流通口径（与东财 `已上市流通A股` 对齐）。

## 2. 本地实现

```bash
# 1) 抓东财 F10 股本变更历史（5030 只，约 9 分钟，可断点续跑）
.venv/bin/python research/fetch_em_share_history.py --workers 4 --sleep 0.2

# 2) 拼逐日面板：首条东财 A 股记录之前回退新浪，之后用东财事件值
.venv/bin/python research/build_em_share_panel.py

# 3) 用东财面板重建 pivots
.venv/bin/python research/build_tushare_pivots.py --universe current --shares-source em_history
```

产物：

| 路径 | 内容 |
|---|---|
| `data/_em_share_history/<code>.pkl` | 东财原始股本变更历史（date / em_share / em_src / reason） |
| `data/em_share_panel.pkl` | 逐日面板，4112 日 × 5030 只，单位股 |
| `data/em_share_panel_raw.pkl` | 仅东财 A 股记录、未回退新浪的原始面板 |
| `data/pivots_tushare_em_shares.pkl` | Tushare 价格 + 东财股本 |
| `data/pivots_tushare_sina_shares.pkl` | Tushare 价格 + 新浪逐日股本，对照用 |
| `data/pivots_2020_clean_static_20261210.pkl` | 旧静态股本版，回退用 |

## 3. 验证

### 3.1 新浪逐日 vs 东财（70 只抽样）

报告：`results/shares_validation_20261210.md`

| 指标 | 结果 |
|---|---|
| 成功校验 | 70 / 70 |
| 逐股中位误差 ≤0.1% | 70 / 70 |
| 单日误差 >1% 的股票-日 | 2,446 / 181,805（1.345%） |
| 单日误差 >5% 的股票-日 | 1,139 / 181,805（0.626%） |
| >5% 天数超过 10 天的股票 | 14 / 70 |
| >5% 天数超过 100 天的股票 | 2 / 70 |

误差结构：绝大多数交易日完全一致；少部分股票在股本变更日前后滞后，
表现为 5%~50% 的局部误差，不是整体偏移。

### 3.2 东财面板 vs 巨潮官方（20 只抽样）

报告：`results/shares_validation_cninfo_20261210.md`

| 指标 | 结果 |
|---|---|
| 成功校验 | 20 / 20 |
| 逐股中位误差 ≤0.1% | 20 / 20 |
| 逐股中位误差中位数 | 2.23e-8 |
| 单日误差 >1% 的股票-日 | 1,141 / 70,255（1.624%） |
| 单日误差 >5% 的股票-日 | 340 / 70,255（0.484%） |

结论：东财事件面板与巨潮官方高度一致；剩余误差主要是变更日 T+1 对齐，
不是股本水平错误。

### 3.3 三种口径对 F1 选股池的影响

报告：`results/share_source_impact_20261210.md`
方法：价格、成交额、Amihud 因子完全相同，只替换 `mktcap`，在每个截面计算
2%~15% 流通市值池的 Jaccard 重合度（1.0 = 完全一致）。

| 口径对 | Jaccard 中位 | 均值 | p10 | <0.9 的截面 |
|---|---:|---:|---:|---:|
| 静态 vs 新浪逐日 | **0.184** | 0.267 | 0.089 | 180 / 184 |
| 静态 vs 东财事件 | **0.188** | 0.267 | 0.088 | 180 / 184 |
| 新浪逐日 vs 东财事件 | **0.983** | 0.981 | 0.964 | 0 / 184 |

解读：

- 静态快照会把 F1 的选股池换掉 80% 以上，**必须废弃**；
- 新浪逐日与东财事件对池子的影响只有约 1.7%，但东财事件在变更日更准；
- 因此当前默认用东财事件，新浪逐日作为回退/对照。

## 4. 选型建议

1. **默认**：东财事件面板（当前已切换）。
2. **回退**：`ASHARE_PIVOTS=pivots_tushare_sina_shares.pkl` 使用新浪逐日；
   `ASHARE_PIVOTS=pivots_sina_v2.pkl` 回到纯新浪版。
3. **等 Tushare 额度恢复**：拉 `daily_basic` 后，把 `build_tushare_pivots.py` 的
   `auto` 或新增 `tushare_panel` 源指向 Tushare 逐日股本，替换东财。
4. **不建议**：继续用 `pivots_2020_clean_static_20261210.pkl` 或任何静态最新股本做历史回测。

## 5. 注意事项

- 东财 F10 是第三方免费接口，可能有反爬/字段变更风险；已做本地缓存，抓崩可续跑。
- 东财首条 A 股流通记录之前（IPO 初期）回退新浪；不要用 `bfill` 把首个解禁日股本倒灌到上市初期。
- 变更日与交易日可能有 T+1 对齐差异；对市值分位的影响约 1%~2%，可接受。
- 巨潮官方数据单位是万股，且部分字段含 H/B 股；校验时务必用 `人民币普通股`。
- 所有校验只证明抽样范围内的一致性，不证明全市场无错；重要结论仍应做策略级回测复核。
