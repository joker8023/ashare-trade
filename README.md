# AShare-Trade

A 股微盘量化策略运行与实盘配置跟踪系统。

## 目录结构

```text
ashare-trade/
├── server.py               # 统一启动入口（启动每日收盘数据调度 + Web 服务）
├── runs/                   # 独立可运行生产策略（互不依赖、不引用 archive/）
│   └── ts10_lv_tp.py       # 原版 2 TS10 + 2 LV_TP 策略
├── archive/                # 默认所有研究中的策略、历史探索脚本与实验文档均放于此
├── core/                   # 共享基础设施（数据加载、每日增量更新、实盘改价重算、HTTP 服务）
├── frontend/               # 前端控制台页面
│   └── index.html
├── data/                   # 行情数据目录（pivots_2020_clean.pkl、universe_2020.pkl 等）
├── state/                  # 运行时状态（实盘价格覆盖配置与更新日志）
└── tests/                  # 自动化测试
```

## 策略规范

- **研究默认归档**：所有探索中、研究中的策略统一放在 `archive/` 下。
- **生产策略独立**：只有定版策略放入 `runs/`，每个策略模块必须完全自包含（不得导入 `archive/` 或其他策略文件），通过导出 `STRATEGY_META` 与 `run_strategy(market_data, params)` 被自动发现。

## 启动与使用

### 方式一：Docker Compose（推荐，后台常驻 + 每日收盘自动更新）

```bash
docker compose up -d --build
```

启动后访问 `http://127.0.0.1:3001`（映射本地 `./data`、`./state`、`./runs`、`./frontend`，服务在容器内持续运行并每日收盘自动拉取更新）。

### 方式二：本地 Python 环境启动

1. 确保 `.env` 中配置有效 `TUSHARE_TOKEN`（参考 `.env.example`）。
2. 启动服务：

```bash
.venv/bin/python server.py --port 3001
```

3. 浏览器访问 `http://127.0.0.1:3001`：
   - **每日数据自动更新**：服务启动时自动补齐缺失交易日数据，并在每个工作日收盘后（15:15 起）自动拉取当日 A 股日线与中证1000 指数并完成前复权校准。
   - **策略运行与实盘配置**：选择 `runs/` 中的策略与回测区间运行，查看全部调仓日、股票买卖推荐价、当前持仓与止盈止损监控，并可在线配置**实际买入价 / 实际卖出价**实时重算实盘扣费净收益率与盈亏。

## 运行测试

```bash
.venv/bin/python -m unittest discover -s tests -v
```
