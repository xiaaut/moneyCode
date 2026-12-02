# 项目进度与技术手册（PROGRESS.md）

> 生成时间：2026-11-06 · 当前状态：**前后端已全面切换到 FastAPI + NAS PostgreSQL，已接入 AKShare 全市场数据底座**

本文档是系统的完整技术索引，包含：目录树、数据库表结构、接口路由清单、后台异步任务机制、本地启动命令。

---

## 1. 架构总览

```
┌───────────────┐        /api/*（Vite proxy）        ┌──────────────────┐        ┌──────────────────┐
│  stock-web    │ ─────────────────────────────────▶ │   stock-service   │ ─────▶ │  NAS PostgreSQL   │
│  Vue3 + Vite  │   http://127.0.0.1:8000            │  FastAPI + async  │  async │  portfolio_db:5434 │
│  Element Plus │                                    │  SQLAlchemy 2.0   │  pg    │  （Docker 外部映射）│
└───────────────┘                                    └──────────────────┘        └──────────────────┘
                                                            │
                              ┌─────────────────────────────┼──────────────────────────────┐
                              ▼                             ▼                              ▼
                       同花顺 F10 / 东财 F10        东财 push2 / 腾讯行情            国资委央企名录
                       （实控人穿透）                （现价 / PE / PB / ROE）          （集团 → 央企映射）
```

- 前端 `stock-web/`：Vue3 + Vite + Element Plus，所有数据读写统一走 `/api/*`，由 `server.proxy` 转发到 FastAPI。
- 后端 `stock-service/`：FastAPI + SQLAlchemy 2.0（async + asyncpg），业务数据落 NAS PostgreSQL，行情/实控人按需抓取上游并缓存。
- 数据库：NAS `192.168.31.122:5434`，库名 `portfolio_db`（Docker 容器内 5432 → 宿主机 5434）。

---

## 2. 完整目录树

```
my-finance-system/
├── stock-service/                    # FastAPI 后端
│   ├── requirements.txt              # 依赖清单
│   ├── .env.example                  # 环境变量模板（.env 已 gitignore）
│   ├── init_db.py                    # 建表脚本（幂等，打印建表结果）
│   ├── migrate_json.py               # 历史 JSON 清洗导入脚本（幂等，支持 --dry-run）
│   ├── migrate_stocks.py             # stocks 表字段平滑扩展（ALTER TABLE ADD COLUMN IF NOT EXISTS，幂等）
│   ├── migrate_strategy.py           # strategy_config 表建表（CREATE TABLE IF NOT EXISTS，幂等）
│   ├── migrate_fund_flow.py          # 资金流/龙虎榜建表（CREATE TABLE IF NOT EXISTS，幂等）
│   ├── migrate_system_meta.py        # system_meta 表建表（CREATE TABLE IF NOT EXISTS，幂等）
│   ├── migrate_kline.py              # stock_kline_daily 表建表（CREATE TABLE IF NOT EXISTS，幂等）
│   ├── migrate_financials.py         # 财报三表/笔记表建表（stock_financial_statements + stock_analysis_notes）
│   ├── migrate_rebalance.py          # rebalance_plans 表建表（调仓工单，CREATE TABLE IF NOT EXISTS，幂等）
│   ├── migrate_positions_updated_at.py # positions.updated_at 隔离迁移（存量锚定 2026-01-01，幂等）
│   ├── migrate_positions_actual.py   # positions 新增 realized_profit / dividend_amount（幂等，支持 --target local|nas|both 与 --compare 双库结构比对）
│   └── app/
│       ├── main.py                   # 入口：lifespan + CORS + 路由挂载 + 统一异常
│       ├── core/config.py            # pydantic-settings 配置（NAS 连接、连接池、同花顺数据源）
│       ├── db/
│       │   ├── base.py               # DeclarativeBase + 约束命名规范
│       │   └── session.py            # async engine + AsyncSession + get_db
│       ├── adapters/                 # 数据源适配器层（主备双引擎）
│       │   ├── ths_client.py         #   同花顺主通道（行情/估值/财务指标/基金，代码双向转换）
│       │   ├── free_client.py        #   免费热备通道（东财 push2/腾讯/东财单股财务）
│       │   └── data_router.py        #   主备路由器（ths_first 优先 + 异常自动降级 + source 标注）
│       ├── models/                   # SQLAlchemy 2.0 模型（Mapped / mapped_column）
│       │   ├── stock.py              #   stocks
│       │   ├── portfolio.py          #   positions / trade_history
│       │   ├── grid.py               #   grid_strategies / grid_trade_records
│       │   ├── watchlist.py          #   watchlist_items
│       │   ├── msci_meta.py          #   msci_meta（单例）
│       │   ├── strategy.py           #   strategy_config（选股策略配置，单例）
│       │   ├── fund_flow.py          #   stock_fund_flow_daily / stock_lhb_daily
│       │   ├── system_meta.py        #   system_meta（系统元信息，单例）
│       │   ├── kline.py              #   stock_kline_daily（全市场复权日线）
│       │   ├── financial.py          #   stock_financial_statements / stock_analysis_notes
│       │   └── rebalance.py          #   rebalance_plans（调仓工单）
│       ├── schemas/                  # Pydantic 模型（camelCase 对齐前端）
│       │   ├── common.py             #   CamelModel 基类 + 脏值转换工具
│       │   ├── portfolio.py / grid.py / stocks.py / quote.py / strategy.py
│       ├── services/
│       │   ├── quotes.py             # 东财 push2 行情 + 腾讯行情 + ROE（TTL 内存缓存）
│       │   ├── ths.py                # 同花顺/东财实控人抓取 + 国企关键字分类 + 央企名录
│       │   ├── msci_parse.py         # Excel(TXT/CSV) 解析（openpyxl + xlrd）
│       │   ├── akshare_sync.py       # AKShare 全市场同步引擎（asyncio.to_thread + 分批 upsert）
│       │   ├── fund_flow.py          # 资金流/龙虎榜采集（to_thread + 防封限流 + 席位明细）
│       │   ├── daily_sync.py         # 收盘一键更新（五合一异步流水线编排）
│       │   ├── writeback.py          # 统一回写 stocks（防零值 + name 兜底 + coalesce）
│       │   ├── kline_sync.py         # K线 Parquet 流式入库 + ETF 前复权日线补偿
│       │   ├── grid_backtest.py      # 网格历史回测（防未来函数撮合 + 绩效指标）
│       │   ├── financial_analysis.py # 张新民财报分析（核心指标 + 六大雷区 + 健康分）
│       │   ├── rebalance_service.py  # 四维联动调仓雷达（持仓/自选/K线/财报聚合 + 信号 + 工单 CRUD）
│       │   ├── onboarding.py         # 新增股票自动入驻（日线 + 财报三表体检，挂新增持仓/自选钩子）
│       │   ├── position_metrics.py   # 持仓派生指标统一计算（position_ratio 全表重算，四个写入口共用）
│       │   └── jobs.py               # 后台任务（国企扫描 / MSCI 分析）+ JobState
│       └── api/v1/
│           ├── router.py             # 路由聚合
│           └── endpoints/
│               ├── portfolio.py      # 持仓 / 自选 / 清仓
│               ├── stocks.py         # 股票池筛选 / 快速检索 / 单股刷新
│               ├── grid.py           # 网格策略
│               ├── quote.py          # 行情 / ROE / 名称
│               ├── controller.py     # 实际控制人
│               ├── msci.py           # MSCI 成份股
│               ├── state_owned.py    # 国资扫描
│               ├── strategy.py       # 选股策略配置
│               ├── fund_flow.py      # 资金流 / 龙虎榜
│               ├── kline.py          # K线同步（全市场 Parquet / ETF 日线）
│               ├── financials.py     # 财报透视与排雷报告 / 复盘笔记
│               ├── rebalance.py      # 四维调仓雷达总览 / 调仓工单 CRUD
│               └── system.py         # 收盘一键更新
│
└── stock-web/                        # Vue3 前端
    ├── vite.config.ts                # 仅剩 Vite 配置 + /api 代理（旧中间件已全部移除）
    ├── package.json / index.html
    ├── data/                         # 历史 JSON 数据（已迁移进 PG，保留作为迁移源）
    └── src/
        ├── App.vue                   # 布局 + 观察列表/持仓加载
        ├── utils/holdingsImport.js / gridCalculator.js
        └── components/
            ├── Positions.vue         # 持仓股票
            ├── ClosedPositions.vue   # 已清仓
            ├── WatchList.vue         # 观察列表
            ├── Strategy.vue          # 选股策略（Davis 双因子）
            ├── GridTrading.vue       # 网格交易
            ├── MsciData.vue          # MSCI 数据
            ├── StateOwned.vue        # 国资控股
            └── AStockMarket.vue      # A股全市场（AKShare 展示面板）
            ├── FundFlow.vue          # 资金与异动（抢筹榜 + 龙虎榜双 Tab）
            ├── FundFlowDrawer.vue    # 个股资金与异动详情抽屉（3 图）
            └── FundFlowSpark.vue     # 近5日主力迷你柱状图（内嵌持仓/自选）
```

---

## 3. NAS 数据库表结构（`portfolio_db`，14 张表）

### 3.1 stocks（≈5900 行）— 股票主数据（多来源合并统一视图）

| 字段 | 类型 | 说明 |
|---|---|---|
| code | varchar | **主键**，6 位证券代码 |
| name | varchar | 名称（index） |
| industry / board | varchar | 行业 / 板块（沪主板·深主板·北交所） |
| controller | varchar | 实际控制人 |
| controller_category | varchar | 实控人类型：sasac-central/sasac-local/government/state-finance/state-group/collective/person/none/other/unknown |
| pe_ttm / pb / roe | numeric | 滚动市盈率 / 市净率 / 净资产收益率 |
| eps_current / eps_forecast | numeric | 当前 / 预测 EPS |
| price / change_pct / market_cap_yi | numeric | 现价 / 涨跌幅 / 总市值（亿） |
| volume / turnover_amount / turnover_rate | numeric | 成交量（手）/ 成交额（元）/ 换手率(%) |
| circ_mv / change_60d / change_ytd | numeric | 流通市值（元）/ 60 日涨跌幅(%) / 年初至今涨跌幅(%) |
| revenue / revenue_yoy | numeric | 营业总收入（元）/ 营收同比增长(%) |
| net_profit / net_profit_yoy | numeric | 净利润（元）/ 净利润同比增长(%) |
| gross_margin / report_period | numeric / varchar | 销售毛利率(%) / 最新财报期（如 2026Q3） |
| is_watchlist | bool | 是否自选 |
| **in_msci** | bool | 是否 MSCI 成份股（index） |
| **state_owned** | bool | 是否国企/政府控股（index） |
| extra | jsonb | 未结构化指标（source/note/穿透明细/controller_detail…） |
| msci_extra | jsonb | MSCI 导入行原始列值（如「权重」「序号」） |
| created_at / updated_at | timestamptz | 时间戳 |

> 行情与财报字段由 `akshare_sync.py` 写入（AKShare `stock_zh_a_spot_em` + `stock_yjbb_em`）；字段扩展走 `migrate_stocks.py`（`ALTER TABLE ... ADD COLUMN IF NOT EXISTS`），保留原有 controller / state_owned / in_msci 数据。

### 3.2 positions（22 行）— 当前持仓

`id`(bigint PK) · `code`(varchar **unique**+index) · `name` · `shares`(int) · `cost_price` · `current_price` · `market_value` · `profit_amount` · `profit_ratio` · `sector` · `position_ratio` · `realized_profit`(numeric 18,2 默认 0) · `dividend_amount`(numeric 18,2 默认 0) · `extra`(jsonb) · `created_at` · `updated_at`。
> 市值/盈亏/占比为按现价的快照值；同一代码多条持仓在迁移时按股数加权合并成本。
>
> **已落袋两列（2026-11-19 新增）**：`realized_profit` = 做T已实现盈亏（同花顺「实现盈亏」）、`dividend_amount` = 累计现金分红（同花顺「分红收益」）。**只服务前端附属行的「实际持仓还原」展示，不进入主行/汇总行任何计算**。两列为 nullable + `DEFAULT 0`：整数组覆盖 `POST /api/portfolio` 不带这两个字段时，服务端用 `COALESCE(excluded, 原值)` 保留库中数据，只有显式传 `0` 才清零。
>
> **`position_ratio` 是纯派生列（2026-11-20 统一）**：口径唯一 —— `单只市值(ROUND(shares×current_price,2)) ÷ Σ单只市值 × 100`，由 `app/services/position_metrics.py::recalc_position_ratios()` 在四个写入口（整表覆盖 / 新增改单 / PATCH / 收盘刷新现价）后统一重算。`ON CONFLICT` 的 SET 里**不含**该列（历史 bug：`excluded.position_ratio` 恒为 NULL，整表保存会把全表占比清空）。
>
> **updated_at 隔离铁律**：仅用户主动「新增持仓 `POST /api/portfolio/positions` / 修改持仓 `PUT /api/portfolio/positions/{code}`」时刷新为当前时间；后台「刷新现价 / 刷新 ROE / 收盘一键更新」只更新 stocks/kline/financials，**严禁触碰 positions.updated_at**（模型已移除 `onupdate`，整数组覆盖 `POST /api/portfolio` 也不更新该字段）。存量记录由 `migrate_positions_updated_at.py` 统一锚定为 `2026-01-01 00:00:00+08`，便于区分「尚未整理」。

### 3.3 trade_history（0 行）— 已清仓/历史成交

`id`(bigint PK) · `code`(index) · `name` · `quantity` · `buy_price`/`sell_price`/`fee` · `buy_date`/`sell_date` · `hold_days` · `profit_amount`/`profit_ratio` · `note` · `source_key`(varchar **unique**，迁移幂等键) · `created_at`。

### 3.4 grid_strategies（1 行）— 网格策略

`id`(varchar PK，如 `grid_1793558185068`) · `code`(index) · `name` · `base_price`/`upper_price`/`lower_price` · `mode`(arithmetic/geometric) · `grid_count` · `step_value`(等差步长) / `step_pct`(等比每档%) · `grid_amount`(单格资金) · `shares_per_grid` · `initial_shares`/`initial_cost` · `commission_rate`/`stamp_duty_rate`/`free_five` · `last_price` · `status`(active/paused) · `current_shares` · `diluted_cost`(动态摊薄成本) · `realized_profit` · `note` · 时间戳。

### 3.5 grid_trade_records（0 行）— 网格档位成交

`id`(varchar PK) · `strategy_id`(FK→grid_strategies **ON DELETE CASCADE**, index) · `code` · `executed_at` · `side`(buy/sell) · `price`/`shares`/`fee`/`realized_profit` · `level_index` · `created_at`。

### 3.6 watchlist_items（3 行）— 观察列表

`id`(bigint PK，前端毫秒时间戳) · `stock_code`(index) · `stock_name` · `current_eps`/`target_eps` · `current_pe`/`historical_avg_pe`/`mean_pe` · `hold_years` · `g_percent`/`peg`/`annualized_return_percent` · `pass_count`/`total_conditions`/`all_passed` · `details`(jsonb) · `note` · `created_at`。

### 3.7 msci_meta（1 行，单例 id=1）— MSCI 数据集元信息

`file_name` · `imported_at`/`updated_at`/`analyzed_at` · `columns`(jsonb 额外列名)。

### 3.8 strategy_config（0~1 行，单例 id=1）— 选股策略配置

`stock_name`/`stock_code` · `current_eps`/`target_eps` · `current_pe`/`historical_avg_pe`/`mean_pe` · `hold_years` · `portfolio_count`/`max_industry_count` · `updated_at`。
> 对应前端 Strategy.vue「Davis 双因子选股策略器」的输入参数，跨设备持久化；`epsYears`(3 年) 为前端硬编码常量不入库。由 `migrate_strategy.py` 建表（CREATE TABLE IF NOT EXISTS）。

### 3.9 stock_fund_flow_daily（个股资金流向日表）

联合主键 `code`(varchar) + `trade_date`(date) · `close_price`/`change_pct` · `main_net_inflow`/`main_net_ratio` · `super_net_inflow`/`large_net_inflow`/`medium_net_inflow`/`small_net_inflow` · `updated_at`。

### 3.10 stock_lhb_daily（龙虎榜每日明细）

联合主键 `code` + `trade_date` + `reason`(上榜原因) · `stock_name` · `lhb_net_buy`/`lhb_buy_amount`/`lhb_sell_amount` · `turnover_ratio`(成交占比%) · `inst_net_buy`(机构净买) · `seat_details`(jsonb，买卖前五席位+机构/北向标签) · `updated_at`。

> 由 `migrate_fund_flow.py` 建表（CREATE TABLE IF NOT EXISTS）；席位明细仅对持仓/自选上榜个股按需拉取，机构净买额按「名称+买卖金额」三元组去重后对「机构专用」席位净额求和。

### 3.11 system_meta（1 行，单例 id=1）— 系统元信息

`last_daily_sync_at`（最近一次收盘一键更新完成时间）· `updated_at`。

> 持久化「收盘一键更新」完成时间，避免进程重启后内存态丢失；由 `migrate_system_meta.py` 建表。`GET /api/system/daily-sync/progress` 按「内存 → system_meta → stocks 表 max(updated_at)」三级兜底返回 `last_completed_at`。

### 3.12 stock_kline_daily（全市场复权日线）

联合主键 `code`(varchar) + `trade_date`(date)，另建 `trade_date` 索引 · `open`/`high`/`low`/`close`/`pre_close`(NUMERIC 10,3) · `volume`/`amount`(NUMERIC 18,2) · `turnover_ratio`(NUMERIC 6,3) · `adjust_factor`(NUMERIC 10,4) · `qfq_close`(前复权收盘) · `updated_at`。

> 由 `migrate_kline.py` 建表。A 股全市场来自同花顺 market-dumps Parquet（`/api/dump/market-dumps/{daily-k,daily-k-10d}/download-url` 拿预签名链接，pyarrow `iter_batches` 分块流式入库）；**持仓/自选批量日线**走 `/api/a-share/prices/historical-batch`（`adjust=forward` 前复权，每批 10 只，`ths_client.chunk_symbols` 切片）；ETF 来自 `/api/fund/market/historical`（前复权日线）。批量 upsert 单批 ≤2500 行（每行 10 字段 = 25000 参数，规避 asyncpg 32767 上限）。

### 3.13 stock_financial_statements（财报三表 + 张氏衍生指标）

联合主键 `code`(varchar) + `report_date`(date) · `report_label`/`report_type`/`source` · 利润表 21 字段 + 资产负债表 38 字段 + 现金流量表 10 字段（均 NUMERIC(20,2)）· `derived_metrics`(jsonb，张新民核心利润/两头吃/有息负债率/获现率等) · `updated_at`。

> 由 `migrate_financials.py` 建表。三表经 `data_router.get_financial_statements` 主备双通道拉取：同花顺三表接口字段有限（资产负债表仅 7 字段），张氏分析缺关键字段时自动降级东财 F10（`RPT_F10_FINANCE_GINCOME/GBALANCE/GCASHFLOW`，完整字段）补全。

### 3.14 stock_analysis_notes（个人财报复盘笔记）

`code`(varchar) 主键 · `notes`(text) · `tags`(varchar) · `rating`(varchar) · `updated_at`。

### 3.15 rebalance_plans（调仓工单）

`id`(serial 主键) · `code`/`name`/`account_tag`(多账户标记) · `action_type`(BUY_ADD/SELL_PROFIT/SELL_RISK/GRID_T) · `trigger_condition`(<=/>=) · `target_price`/`plan_shares`/`current_cost` · `reason_tag`/`notes` · `status`(PENDING/TRIGGERED/DONE) · `created_at`/`updated_at`。

> 由 `migrate_rebalance.py` 建表。`GET /api/rebalance/dashboard` 时自动对 PENDING 工单做到价判定（BUY_ADD/GRID_T 现价<=触发价 或 SELL_* 现价>=触发价 → TRIGGERED）。

---

## 4. FastAPI 接口路由清单

路由同时挂载在 **`/api/v1`**（进 OpenAPI 文档）与 **`/api`**（兼容前端历史路径，`include_in_schema=False`），两条入口路径内容完全一致，Vite 代理原样透传、无需 rewrite。

### 4.1 持仓 / 自选 / 清仓（portfolio.py）

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/portfolio` | 持仓列表（纯数组，camelCase；含 `realizedProfit` / `dividendAmount`） |
| POST | `/api/portfolio` | 整数组覆盖持仓（按 code upsert + **删除未提交的 code**；已落袋两列缺省时 COALESCE 保留原值；带**防误删熔断**，见下） |
| POST | `/api/portfolio/positions` | 新增/修改单条持仓（刷新 updated_at，异步触发 auto_onboard_stock） |
| PUT | `/api/portfolio/positions/{code}` | 按代码整行修改持仓（刷新 updated_at，兼容旧调用） |
| **PATCH** | **`/api/portfolio/{code}`** | **按代码局部更新（只 UPDATE 单行、绝无 DELETE）：只写入本次提交的字段（含 `sector` 板块、`currentPrice`），其余保持原值；自动重算市值/盈亏/盈亏率/仓位占比并刷新 updated_at** |
| DELETE | `/api/portfolio/{code}` | 删除持仓（`archive=true` 时写入 trade_history） |
| GET | `/api/portfolio/positions/{code}/dividend-preview` | 分红除权成本试算（`current_cost=`/`current_shares=` 可选，主通道同花顺 adjustment-factors + 东财 RPT_SHAREBONUS_DET 备用） |
| GET | `/api/watchlist` | 观察列表 |
| POST | `/api/watchlist` | 整数组覆盖观察列表 |
| POST | `/api/watchlist/items` | 新增单条观察项 |
| DELETE | `/api/watchlist/{item_id}` | 删除观察项 |
| GET | `/api/closed-positions` | 清仓记录列表 |
| POST | `/api/closed-positions` | 整数组覆盖清仓记录（缺字段服务端兜底推导盈亏/持有天数） |

> ⚠️ **`POST /api/portfolio` 是「全量覆盖」语义**：服务端会 `DELETE FROM positions WHERE code NOT IN (提交的 code)`。
> 用部分数组调用会静默删掉未提交的持仓（2026-11-19 已踩过一次，靠 NAS 冷备 `db_sync.py` 的 positions 快照复原）。
> 单条写入一律走 `PATCH /api/portfolio/{code}`；只有前端「整表保存」才允许打全量接口。
>
> 🛡️ **防误删熔断**（2026-11-19 加固）：库内现有 >3 条、而本次提交 ≤1 条 **或** 少于现有的 50% 时，
> 直接返回 `400` 并提示改用 `PATCH`，**不执行任何 DELETE**。确需批量清理要显式加 `?force=true`。
> 逐条删除（每次 N-1）不会触发；批量导入（数组变长）不会触发。

### 4.2 股票池筛选 / AKShare 全市场（stocks.py）

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/stocks` | 多条件筛选 + 后端分页：`keyword/industry/controller_category/board/state_owned/in_msci/watchlist_only/pe_min/pe_max/roe_min/roe_max/mv_min/sort_by/sort_order/page/page_size`，返回 `total/items/industries/summary`（summary=总家数/涨跌家数/国企数/MSCI数/最后同步时间） |
| GET | `/api/stocks/filters` | 筛选项下拉数据（行业/控制人类型/板块） |
| GET | `/api/stocks/lookup` | 快速检索：`q=` 代码/名称模糊匹配（前 15 条），同时返回持仓/自选快捷列表 |
| POST | `/api/stocks/refresh-single/{code}` | 实时拉取单股行情（腾讯）+财报（业绩报表）并写回 stocks，返回最新字段 |
| POST | `/api/stocks/sync-akshare` | 启动后台单例同步任务（AKShare 全市场入库，重入 409） |
| GET | `/api/stocks/sync-progress` | 同步进度（`job` + `updatedAt` + `updated`） |
| GET | `/api/stocks/{code}` | 单只详情 |

### 4.3 网格（grid.py）

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/grid` | 策略列表（trades 内嵌，camelCase） |
| POST | `/api/grid` | 对象=按 id upsert；数组=整体覆盖；自动重算 step/摊薄成本/套利 |
| POST | `/api/grid/{strategy_id}/trades` | 档位成交打卡（重算 current_shares/diluted_cost/realized_profit） |
| DELETE | `/api/grid/{strategy_id}` | 删除策略（级联删成交） |
| POST | `/api/grid/backtest` | 网格历史回测（code/start_date/end_date/initial_cash/base_price/step_pct/grid_amount/max_grids/commission_rate），返回绩效指标 + 每日净值 + 交易流水 |

### 4.4 K 线同步（kline.py）

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/api/kline/sync-historical` | 全市场 10 年日 K Parquet 全量同步（后台单例，重入 409） |
| GET | `/api/kline/sync-historical/progress` | 全量同步进度（phase/done/total/耗时） |
| POST | `/api/kline/sync-incremental` | 近 10 交易日日 K 增量同步 |
| POST | `/api/kline/sync-etf/{code}` | 单只 ETF 前复权日线补偿（`years=` 默认 5） |
| POST | `/api/kline/sync-portfolio` | 批量同步持仓+自选 22 只标的 5 年前复权日线（A 股走 `historical-batch` 每批 10 只，ETF 走 `fund-market/historical`） |
| GET | `/api/kline/drawer/{code}` | 详情抽屉 K 线透视舱：`period=` 3m/6m/1y/3y/5y，返回日K+MA20/60/250（完整序列算 MA 再截取）+ position_info + rebalance_plans + financial_summary |

### 4.5 财报透视与排雷（financials.py）

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/financials/report/{code}` | 财报透视报告（`refresh=` 强制重拉三表），返回张氏衍生指标 + 六大雷区 + 健康分 + 一句话透视 + 笔记 |
| POST | `/api/financials/notes/{code}` | 保存个人复盘笔记与评级 |
| POST | `/api/financials/batch-prewarm` | 批量补齐持仓/自选 A 股三表体检（过滤 ETF，每只间隔 0.25s 礼貌限流，`force=` 全量重算） |

> 读库缓存分支（`refresh=false`）用库内原始三表字段 `financial_analysis.analyze()` 全量重算（含驱动类型），确保 `compute_derived`/`_driver_type` 逻辑升级后旧库数据即时反映新定性；顶层另返回 `driver_type`、`bargaining_label`（净占款>0 → 产业链两头吃）。
>
> **张氏驱动类型定性**：① 内部造血(经营负债+留存收益)/总资产 ≥50%，或 ② 留存收益>股东入资 且 净有息负债率((有息债-类现金)/总资产)<20%，即判「经营与盈利驱动型」。**雷区4 标题动态化**：仅有息负债率 ≥50%（danger）显示「刚性偿债与违约前兆」，30%~50% 且类现金可覆盖有息债（≥80%）且获现率≥0.9 时 warn 文案「无实质违约风险」，其余 warn/safe 一律「刚性偿债」（避免对白马股误报违约前兆）。

### 4.6 行情（quote.py）

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/quote` | 批量行情（`secids=` 或 `symbol=`），东财 push2，30s TTL 缓存，不可用时 502/stale |
| GET | `/api/roe` | 批量加权 ROE（`codes=SH600519`），7 天缓存 |
| GET | `/api/stock-name` | 腾讯行情快照（名称/现价/PE/PB/市值） |

### 4.5 实际控制人（controller.py）

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/controller` | `codes=SH600519,SZ000725&refresh=1`，同花顺穿透 + 东财兜底，回写 stocks.controller/controller_category/state_owned |

### 4.6 MSCI（msci.py）

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/msci` | 从 stocks(in_msci=True) + msci_meta 组装回显 |
| POST | `/api/msci` | 保存导入结果（重置 in_msci 后标记新成份股） |
| POST | `/api/msci/parse` | 解析上传 Base64（TXT/CSV/Excel） |
| POST | `/api/msci/analyze` | 后台补全行业/PE/ROE |
| GET | `/api/msci/progress` | 分析进度 |
| POST | `/api/msci/refresh` | 刷新行情 |

### 4.7 国资扫描（state_owned.py）

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/state-owned` | 从 stocks 表组装全市场国资数据 |
| POST | `/api/state-owned/start` | `{force,limit}` 启动后台全量扫描（重入 409） |
| GET | `/api/state-owned/progress` | 扫描进度 |

### 4.8 选股策略配置（strategy.py，单例 id=1）

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/strategy-config` | 读取配置（无记录时返回前端默认值） |
| PUT / POST | `/api/strategy-config` | 整体 upsert（幂等，POST 为 PUT 别名） |
| DELETE | `/api/strategy-config` | 重置为默认值 |

### 4.9 资金流 / 龙虎榜（fund_flow.py）

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/api/fund-flow/sync-portfolio` | 同步持仓+自选资金流（后台单例，重入 409） |
| GET | `/api/fund-flow/sync-progress` | 资金流同步进度 |
| GET | `/api/fund-flow/stock/{code}` | 单股近 60 日资金流 + 龙虎榜（缺/旧自动补拉） |
| GET | `/api/fund-flow/mini-summary` | `codes=` 近 5 日主力净流入数组 + 5日累计 + 龙虎榜徽章 |
| GET | `/api/fund-flow/market-rank` | `indicator=今日/5日/10日` 全市场主力净流入 TOP100；返回 `{rows,count,source,stale,updatedAt,message}`，上游异常**不抛 500**（见 §17） |
| POST | `/api/lhb/sync` | 龙虎榜同步（汇总 + 持仓/自选席位明细，重入 409） |
| GET | `/api/lhb/progress` | 龙虎榜同步进度 |
| GET | `/api/lhb/daily` | `instOnly=` 龙虎榜每日总览（含机构净买） |

### 4.10 系统（system.py）

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/api/system/daily-sync` | 启动收盘一键更新（五合一流水线：刷现价→全市场→资金流→龙虎榜→持仓日线增量，重入 409） |
| GET | `/api/system/daily-sync/progress` | 流水线进度（running/current_step/percent/steps[]/last_completed_at） |
| GET | `/` | 服务信息 |
| GET | `/api/v1/health` | 健康检查（真实 `SELECT 1`，DB 不可用时 503） |

### 4.11 四维调仓雷达（rebalance.py）

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/rebalance/dashboard` | 四维聚合总览：持仓/自选 + 5 年分位/MA20/MA250 + 张氏健康分/雷达 + 4 类调仓信号 + 工单（自动到价判定） |
| POST | `/api/rebalance/plans` | 新增调仓工单 |
| PUT | `/api/rebalance/plans/{plan_id}` | 更新调仓工单（含 status） |
| DELETE | `/api/rebalance/plans/{plan_id}` | 删除调仓工单 |
| POST | `/api/rebalance/plans/{plan_id}/done` | 标记工单已执行 |

---

## 5. 后台异步任务机制

两个后台任务均由 `app/services/jobs.py` 管理，进程内**单例**，接口用 `asyncio.create_task` 派发，前端轮询进度。

### 5.1 Job 状态机（`JobState`，camelCase 序列化）

```json
{ "running": false, "phase": "idle", "label": "空闲", "done": 0, "total": 0,
  "message": "", "startedAt": null, "finishedAt": null, "error": "" }
```

`phase` 取值：`idle → universe/industry → quotes → controllers/roe → save → done | error`。`launch_*` 入口先**同步置 running=true** 再 `create_task`，保证 `/start` 立即返回可见的 `running` 状态。

### 5.2 全市场国企扫描（`run_state_owned_job`）

1. **universe**：翻页拉取东财「公司概况」（500/页），过滤沪深主板+北交所、剔除 ST/退市。
2. **quotes**：腾讯行情校验上市状态、取现价。
3. **controllers**：先国资委央企名录匹配「国有法人→央企」，剩余用同花顺 F10 穿透（**2 并发** + 同花顺 **0.9s 最小间隔**防封，命中 30 天内存缓存）。
4. **save**：汇总分类，**分批 upsert**（500 行/批，规避 asyncpg 32767 参数上限），写回 stocks 的 controller/controller_category/state_owned/extra。

### 5.3 MSCI 分析（`run_msci_analyze_job`）

1. 取 stocks(in_msci=True) 代码 → 2. 行业（东财 EM2016，2 天缓存）→ 3. PE/PB/现价（腾讯）→ 4. ROE（东财批量 + 逐只兜底）→ 5. 分批 upsert 回 stocks + 更新 msci_meta.analyzed_at。

### 5.4 AKShare 全市场同步（`run_akshare_sync`）

单例任务 `akshare_job`（复用 `JobState`），`phase` 取值：`spot → financial → save → done | error`。akshare 是同步阻塞库，所有抓取经 `asyncio.to_thread` 放入线程池，严禁阻塞主事件循环。

1. **spot**：`ak.stock_zh_a_spot_em()` 抓 5900+ 只 A 股实时行情（现价/涨跌幅/成交量/成交额/换手率/市盈率动态/市净率/总市值/流通市值/60 日涨跌幅/年初至今涨跌幅）。
2. **financial**：自动推算最近 4 个财报期（如 20260930/20260630/20260331/20251231），逐期 `ak.stock_yjbb_em(date=…)` 抓 ROE/EPS/营收/净利/毛利率，最新报告期优先。
3. **save**：清洗 NaN/Inf/'-'→None、代码统一 6 位，分批 upsert（**≤400 条/批**，规避 asyncpg 32767 参数上限），`ON CONFLICT (code)` 仅更新行情与财报字段，`coalesce` 保留 controller/state_owned/in_msci。

> 避坑：① PostgreSQL `ORDER BY ... DESC` 默认 NULL 排最前，按市值/PE/ROE 降序时需显式 `.nulls_last()`；② `stock_yjbb_em` 的半年报/年报会额外包含约 5700 只新三板/北交所挂牌公司（代码 43x/83x/87x），合并时以 spot 全市场代码为准自然剔除。

### 5.5 收盘一键更新（`run_daily_sync`，四合一流水线）

单例状态 `daily_state`，`current_step` 1~4，`percent` 按权重累加（15/35/30/20）。单步报错记录 warning 但不中断后续步骤：

1. **Step 1 (15%)**：腾讯行情刷新持仓现价，重算 positions 的 market_value / profit_amount / profit_ratio。
2. **Step 2 (35%)**：`akshare_sync.run_akshare_sync()` 同步全市场行情与季报业绩。
3. **Step 3 (30%)**：`fund_flow.run_fund_flow_sync()` 同步持仓/自选主力资金流。
4. **Step 4 (20%)**：`fund_flow.run_lhb_sync()` 同步龙虎榜汇总与席位明细。

> 前端 App.vue 侧边栏「⚡ 收盘一键更新」轮询 `/api/system/daily-sync/progress`，完成后经 `provide/inject` 的 `appRefreshSignal` 触发持仓/全市场/资金异动三页自动重载。

### 5.6 缓存策略（进程内存，等价原 JSON 缓存文件）

| 数据 | TTL |
|---|---|
| 行情（push2） | 30 秒 |
| ROE | 7 天 |
| 实际控制人（同花顺/东财） | 30 天 |
| 央企名录 | 5 天 |
| 行业分类（EM2016） | 2 天 |

> 已知限制：单实例部署下这些缓存与 Job 状态均在内存中，进程重启即失效（`state_owned` 的 `sourceStats` 也会丢失，`updatedAt` 有 `max(updated_at)` 兜底）。

### 5.7 数据源主备双引擎（`app/adapters/`）

同花顺官方 API（`fuyao.aicubes.cn`）为主通道，东财/腾讯/AKShare 免费接口为备用通道，实现「主备双活，主通道优先 + 异常自动降级」。

- **配置**（`.env`）：`THS_API_KEY`、`THS_BASE_URL`（默认 `https://fuyao.aicubes.cn`）、`DATA_SOURCE_MODE`（`ths_first` 默认 / `free_only`）。
- **主通道 `ths_client.py`**：行情快照 `prices/snapshot` + 估值快照 `valuations/snapshot`（pe_ttm/pb_mrq/name）+ 财务指标 `financials/indicators`（ROE/营收同比/净利同比/毛利率）+ 利润表 `income-statements`（basic_eps）+ 基金快照 `fund/market/snapshot`（ETF/LOF）。代码进出自动转换后缀（6/5→.SH，0/3/15/16/18→.SZ，4/8/92→.BJ），自动区分 A 股与场内基金。错误码 `2001/2003/3001/3004/4001/429/5001/5002/5003` 触发降级，`4001/5002/5003/429` 指数退避重试 3 次。
- **热备 `free_client.py`**：封装原东财 push2/腾讯 qt.gtimg/东财 datacenter 财务；单股财务用东财 `RPT_F10_FINANCE_MAINFINADATA` 单股接口（EPSJB/ROEJQ/TOTALOPERATEREVETZ/PARENTNETPROFITTZ/XSMLL），替代原先「为 1 只股票拉全市场 5500 行」的慢逻辑。
- **路由器 `data_router.py`**：暴露 `get_quotes / get_stock_name / get_single_financial_indicators`，按 `DATA_SOURCE_MODE` 执行主通道优先 + 降级，返回项标注 `source`（`ths` / `free_fallback`）。
- **统一回写 `writeback.py`**：`/api/quote` 与 `/api/stocks/refresh-single/{code}` 获取有效行情（price>0）与 PE/PB/ROE/EPS 后统一回写 stocks 表，name 用 `nullif+coalesce` 兜底（新代码 INSERT 用 code、已有代码保留库内 name），彻底消除持仓/全市场/选股策略三页数据不一致。

> 避坑：① 财务指标接口实际返回的 `index_id` 带 `calculate_`/`parent_holder_` 前缀（与文档示例略异），需用包含匹配；② 估值快照无市值、行情快照无 name/PE，需跨接口拼接；③ 基金快照不含名称，ETF 名称由 stocks 表已有值兜底。

---

## 6. 本地启动命令

```bash
# 0) 首次准备（已做过可跳过）
cd stock-service
cp .env.example .env        # 填入 NAS 真实 IP 与 POSTGRES_PASSWORD
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# 1) 建表 + 迁移（幂等，可重复执行）
python init_db.py
python migrate_json.py      # 可选 --dry-run 先看清洗统计
python migrate_stocks.py    # stocks 表字段平滑扩展（AKShare 行情/财报字段）
python migrate_strategy.py  # strategy_config 表建表（选股策略配置）
python migrate_fund_flow.py # 资金流/龙虎榜建表（stock_fund_flow_daily + stock_lhb_daily）
python migrate_system_meta.py # system_meta 表建表（系统元信息，持久化收盘更新完成时间）
python migrate_kline.py     # stock_kline_daily 表建表（全市场复权日线）
python migrate_financials.py # 财报三表/笔记表建表（stock_financial_statements + stock_analysis_notes）
python migrate_rebalance.py # rebalance_plans 表建表（调仓工单）

# 2) 启动后端（端口 8000）
uvicorn app.main:app --reload --port 8000
# API 文档：http://127.0.0.1:8000/docs   健康检查：/api/v1/health

# 3) 启动前端（另开终端，端口 3000）
cd ../stock-web
pnpm install                # 首次
pnpm dev
# 打开 http://localhost:3000

# 后端换端口时前端代理可覆盖：
VITE_BACKEND_ORIGIN=http://127.0.0.1:9000 pnpm dev
```

> 提示：前端依赖后端已在 8000 端口运行；若 8000 被旧进程占用需先重启该进程。

---

## 7. 数据来源与迁移

`stock-web/data/` 下的历史 JSON（`state-owned.json`、`msci.json`、`portfolio.json`、`watchlist.json`、`grid-strategies.json`、`closed-positions.json`）已通过 `migrate_json.py` 清洗并入 PG：

- `state-owned.json` → stocks（板块/控制人/分类）
- `msci.json` → stocks(in_msci=True, msci_extra) + msci_meta
- `portfolio.json` → positions（同代码按股数加权合并成本）+ stocks 补全
- `watchlist.json` → watchlist_items
- `grid-strategies.json` → grid_strategies + grid_trade_records（trades 拆表）
- `closed-positions.json` → trade_history

迁移可重复执行（`ON CONFLICT DO UPDATE` + `coalesce` 保留已有值），不会产生重复数据。

## 8. 存储统一排查结论（2026-11-06）

全量排查 `stock-web/src/` 后确认：**前端已无任何 `localStorage`/`sessionStorage`/`indexedDB` 引用**，所有业务数据统一走 `/api/*` 落 NAS PostgreSQL：

| 侧边栏模块 | 组件 | 数据来源 |
|---|---|---|
| 持仓股票 | Positions.vue | `/api/portfolio` |
| 已清仓 | ClosedPositions.vue | `/api/closed-positions` + `/api/portfolio` |
| A股全市场 | AStockMarket.vue | `/api/stocks/*` |
| MSCI数据 | MsciData.vue | `/api/msci` |
| 国资控股 | StateOwned.vue | `/api/state-owned` |
| 选股策略 | Strategy.vue | `/api/strategy-config`（本次接入，自动保存） |
| 观察列表 | WatchList.vue | `/api/watchlist`（App 管理） |
| 网格交易 | GridTrading.vue | `/api/grid` |
| 待调仓股票 | 无组件（占位） | 无业务数据 |
| 分析报告 | 无组件（占位） | 无业务数据 |

- `stock-web/data/*.json` 与 `data/cache/*.json` 均为历史迁移源文件，`src/` 已无任何引用，仅作备份保留，可安全删除。
- 「待调仓股票」「分析报告」两个菜单目前是占位项（无组件、无数据），本次不涉及迁移。

---

## 9. 数据库主备角色互换（2026-11-12）

**背景**：飞牛 NAS 不再常开，日常运行必须脱离 NAS。

| 角色 | 位置 | 连接串 | 用途 |
|---|---|---|---|
| 主库 Primary | Mac 本地 PostgreSQL 17.11 | `127.0.0.1:5432/portfolio_db` | 日常运行 / 开发，NAS 关机 100% 可用 |
| 冷备 Backup | 飞牛 NAS PostgreSQL 17.5 | `192.168.31.122:5434/portfolio_db` | 按需开机，仅 `push-to-nas` 备份时连接 |

### 9.1 Mac 本地 PostgreSQL 部署（无 Homebrew 环境）

本机没有 Homebrew、无 `sudo` 权限、GitHub 直连超时，`brew install postgresql@17` 无法执行，改用 **micromamba + conda-forge 官方 PostgreSQL 17.11 二进制**（用户级安装，效果等价）：

```bash
# 已完成的安装步骤（重装时参考）
curl -sSL -o mm.tar.bz2 https://micro.mamba.pm/api/micromamba/osx-arm64/latest
tar -xjf mm.tar.bz2 bin/micromamba && mv bin/micromamba ~/.local/bin/
export MAMBA_ROOT_PREFIX=$HOME/.local/mamba
~/.local/bin/micromamba create -y -p $HOME/.local/pg17 -c conda-forge "postgresql=17"
~/.local/pg17/bin/initdb -D ~/.local/pgdata17 -U postgres --encoding=UTF8 --locale=C -A trust
```

- 二进制：`~/.local/pg17/bin`（psql / pg_ctl / pg_dump 等）
- 数据目录：`~/.local/pgdata17`，日志 `~/.local/pgdata17/server.log`
- 认证：`pg_hba.conf` 对 `127.0.0.1` / `::1` 为 **trust 免密**；`postgres` 角色密码同时设为 `mypg123456`，两种方式都能连
- 自启：**刻意不设任何系统级自启**（不改 `~/.zshrc`、不装 launchd），需要时手动拉起，不用时彻底停掉
- 启停脚本：日常用 VS Code `Command + Shift + B` 左右分屏（`.vscode/tasks.json` + `.vscode/scripts/*.sh`，自动清场 + 关闭即停库）；命令行备用 `./dev.sh {start|stop|restart|status}`；只操作数据库时用 `cd stock-service && ./pg_local.sh {start|stop|status}`

### 9.2 配置分层（.env）

```dotenv
# 主库：日常默认
DATABASE_URL=postgresql+asyncpg://postgres:mypg123456@127.0.0.1:5432/portfolio_db
# 冷备：NAS 开机时才用
NAS_DATABASE_URL=postgresql+asyncpg://postgres:mypg123456@192.168.31.122:5434/portfolio_db
NAS_DB_CONNECT_TIMEOUT=3
```

- `app/core/config.py`：`ASYNC_DATABASE_URL` 由 `DATABASE_URL` 派生；配置后自动回填 `POSTGRES_HOST/PORT/DB`，`/health` 展示的永远是真实主库。
- `POSTGRES_*` 仅作兜底（`DATABASE_URL` 留空时生效），`.env.example` 中已注释。
- **运行期除 `db_sync.py` 外无任何 NAS 依赖**（全仓已核查无硬编码 NAS IP）。

### 9.3 db_sync.py 用法

```bash
cd stock-service

python db_sync.py pull-from-nas   # NAS -> Mac：首次迁移 / 从冷备恢复
python db_sync.py push-to-nas     # Mac -> NAS：NAS 开机后推送备份（离线自动安全退出）
python db_sync.py status          # 双库逐表行数对比（NAS 离线自动降级）
python db_sync.py pull-from-nas --no-verify   # 跳过内容指纹校验，更快
```

实现要点：

1. **表结构对齐**：以 `Base.metadata` 为准 `create_all`，再逐列 `ALTER TABLE ADD COLUMN IF NOT EXISTS` + `CREATE INDEX IF NOT EXISTS`，自动吃到所有 `migrate_*.py` 里的最新字段与索引，新库无需跑 migrate。
2. **数据搬运**：asyncpg `COPY ... TO STDOUT`（CSV）→ 临时文件 → `COPY ... FROM STDIN`，**单事务**内 `TRUNCATE ... RESTART IDENTITY CASCADE` + 逐表搬运，失败整单回滚，42k 行约 1 秒。
3. **序列校准**：对每个 SERIAL / IDENTITY 列执行 `setval(pg_get_serial_sequence(...), MAX(col))`，Mac 新增记录不会主键冲突。
4. **结果校验**：逐表行数 + 内容指纹（`ROW(显式列序)::text` 的 md5 聚合，规避两端物理列序不同导致的误报）。
5. **离线处理**：NAS 探活 2~3 秒超时，`status` 打印「NAS 当前离线（Mac 本地主库独立运行中）」，`push-to-nas` 打印「NAS 当前离线，已安全退出」并返回码 1，主库不受影响。

### 9.4 首次迁移结果（2026-11-12）

- 迁移 15 张表 / 42,587 行，耗时 0.87 s，行数与内容指纹 **100% 一致**
- `push-to-nas` 反向验证通过（1.62 s），NAS 端序列同样校准
- 后端切库后 `/health` 返回 `host=127.0.0.1 port=5432 latency≈3ms`
- 前端实机（headless Chrome）逐页验证：持仓股票(25 行)、已清仓、A股全市场(5940 只)、MSCI数据、国资控股、资金与异动、选股策略、待调仓股票(21 信号)、观察列表、网格交易、分析报告(健康分 76)、详情抽屉 K 线全部正常
- 已知外部限制：`/api/fund-flow/market-rank` 依赖东方财富 push2，触发 IP 限流时前端显示「读取排行榜失败：HTTP 500」，与数据库无关，约 5 分钟后自恢复

### 9.5 日常操作约定

| 场景 | 操作 |
|---|---|
| **日常开发（首选，常驻）** | VS Code 内 `Command + Shift + B`：底部左右分屏，左「后端 + 数据库」、右「前端」；后端 `--reload --reload-dir app`、前端 Vite HMR 都已开启 |
| 关闭分屏 | 点终端垃圾桶或 `Ctrl+C`：trap 钩子自动释放 8000、关停 PostgreSQL（左侧）；右侧自动释放 3000 |
| 收工 / 不看盘 | 关掉两个分屏即可，0 残留；命令行等价 `./dev.sh stop` |
| 临时用命令行起全部 | `cd my-finance-system && ./dev.sh start`（数据库 → 后端 8000 → 前端 3000） |
| 看三者状态 | `./dev.sh status` |
| NAS 开机后想备份 | `cd stock-service && python db_sync.py push-to-nas` |
| 换了新 Mac / 重装 | `python db_sync.py pull-from-nas`（自动建表 + 校准序列） |
| 只想看差异 | `python db_sync.py status` |
| 本地库异常 | `cd stock-service && ./pg_local.sh status`，日志 `~/.local/pgdata17/server.log` |

#### 维护铁律（AI 会话必须遵守）

1. 日常运行由用户通过 `Command + Shift + B` 在 VS Code 分屏常驻，**前后端都带热更新**，改完代码刷新网页即生效。
2. **严禁在 AI 会话中执行 `./dev.sh restart`、`./dev.sh stop`、`kill 8000/3000`、`pkill uvicorn|vite`、`./pg_local.sh stop`**（用户明确要求时除外）。
3. 改完代码保持用户的分屏进程不动，**不要重启、不要清场**；需要验证就发只读请求（`curl /api/v1/health`）。
4. 只有用户说「帮我重启/停一下」时，才允许触碰上述命令，并在执行后立即告知结果。
5. `dev.sh` 仅作为「不想开 VS Code 时」的备用通道，口径与分屏脚本保持一致（同为 `--reload --reload-dir app`）。

### 9.6 VS Code 分屏任务实现

| 文件 | 作用 |
|---|---|
| `.vscode/tasks.json` | 默认 build 复合任务 `🚀 启动前后端（左右分屏）`，`dependsOn` 两个子任务 + `dependsOrder: parallel`；两个子任务同 `presentation.group: "dev-split"` 且 `panel: "shared"`，触发即底部左右分屏 |
| `.vscode/scripts/backend.sh` | 左侧：清 8000 残留 → `./pg_local.sh start` → `uvicorn --host 0.0.0.0 --port 8000 --reload --reload-dir app` |
| `.vscode/scripts/frontend.sh` | 右侧：清 3000 残留 → `npm run dev` |

退出钩子的关键写法（踩过的坑）：

```bash
trap cleanup EXIT INT TERM HUP QUIT          # 覆盖 Ctrl+C、终端垃圾桶（SIGHUP）
uvicorn ... & UVICORN_PID=$!; wait "$UVICORN_PID"   # 必须后台 + wait
```

- **不能用 `exec`**：shell 被替换后 trap 直接丢失，数据库不会关。
- **不能直接前台运行**：bash 在前台命令执行期间收到 TERM/HUP 会把 trap 延迟到命令结束，实测「关分屏后 8000 仍占着」。
- **`cleanup()` 用 `CLEANED` guard**：EXIT 与 INT/TERM/HUP 会连续触发，重复执行会二次 `pkill` 并输出误导日志。
- 清理动作：`pkill -f "uvicorn app.main:app"`（连带 reloader 父进程）+ 按端口 `kill/kill -9` + `./pg_local.sh stop`。

实测（`kill -TERM <脚本PID>` 模拟关分屏）：后端日志打印「🧹 正在清理 / ⏹ 已释放 8000 端口 / ⏹ 已关停本地 PostgreSQL」，8000、5432、3000 全部释放，`pgrep` 无残留。

---

## 10. 行业/板块名称统一清洗（2026-11-12）

**问题**：申万二级行业名带分级后缀，各源写法还不一致——同花顺/AKShare 常见 `中药Ⅱ`、`白酒Ⅱ`（全角罗马数字），东财常见 `中药 II`（半角空格 + ASCII）。入库后 `中药` 与 `中药Ⅱ` 会被当成两个行业，行业筛选、行业占比、调仓雷达的「单行业数量」全部失真。

### 10.1 统一函数

`stock-service/app/utils/industry.py`

```python
INDUSTRY_SUFFIX_RE = re.compile(r"[\s\u3000]*([IⅠⅡⅢⅣV]+)$")   # 半/全角空白 + ASCII/Unicode 罗马数字

def clean_industry_name(val: str | None) -> str:      # None -> ""；保留「整串都是罗马数字」的兜底
def clean_industry_or_none(val: str | None) -> str | None  # 入库专用：洗成空返回 None，配合 coalesce 不覆盖旧值
```

样例：`中药 II → 中药`、`白酒 II → 白酒`、`化学制药Ⅱ → 化学制药`、`中药 → 中药`、`None → ""`。

### 10.2 已接入的写入入口（源头拦截）

| 入口 | 位置 | 处理 |
|---|---|---|
| AKShare 全市场财报（`所处行业`） | `services/akshare_sync.py::_build_fin_rows` | `clean_industry_or_none` |
| 统一回写（主备双通道共用） | `services/writeback.py::extract_valid_fields` | 清洗后为空则剔除该字段 |
| 同花顺主通道单股指标 | `adapters/ths_client.py::get_single_financial_indicators` | 出口清洗 |
| 免费备用通道单股指标 | `adapters/free_client.py::get_single_financial_indicators` | 出口清洗 |
| 持仓新增/修改/批量覆盖 → `positions.sector` | `api/v1/endpoints/portfolio.py::_position_row` | `clean_industry_or_none` |
| 持仓行业回填 `stocks.industry` | `portfolio.py::_sync_stocks_from_positions` | `clean_industry_or_none` |
| MSCI 分析（东财 `EM2016`，形如 `医药生物-中药Ⅱ`） | `services/jobs.py` | `clean_industry_name` |
| 历史 JSON 导入 | `migrate_json.py`（positions / stocks 两处） | `clean_industry_or_none` |

`daily_sync.py` 的五合一流水线第 2 步调 `akshare_sync.run_akshare_sync`，天然覆盖；观察列表无行业字段，无需处理。

### 10.3 存量清洗（只改单列，绝不碰 updated_at）

⚠️ 注意：PostgreSQL 正则**不支持** `\u3000` 转义，`'[\s\u3000]*'` 里的 `\u` 会被当成字面量 `u`。必须写字面全角空格：

```sql
BEGIN;
UPDATE stocks
SET industry = trim(regexp_replace(trim(industry), '[[:space:]　]*[IⅠⅡⅢⅣV]+$', ''))
WHERE industry ~ '[IⅠⅡⅢⅣV]+$';

-- positions 只 SET sector 单列；表上无触发器，updated_at 不会被连带刷新
UPDATE positions
SET sector = trim(regexp_replace(trim(sector), '[[:space:]　]*[IⅠⅡⅢⅣV]+$', ''))
WHERE sector ~ '[IⅠⅡⅢⅣV]+$';
COMMIT;
```

执行结果：`stocks` 更新 956 行、`positions` 更新 11 行；`positions.updated_at` 的 md5 指纹改前改后完全一致（25 行逐行比对 0 变化）。

### 10.4 验证记录

- `stocks.industry` 与 `positions.sector` 命中后缀的行数均为 **0**；`stocks` 无空串（NULL 356 行为 ETF/未采集标的，正常）
- 指定个股双表一致：`000423 东阿阿胶`、`000538 云南白药`、`002349 精华制药`、`600085 同仁堂`、`600129 太极集团` → `中药`；`000568 泸州老窖` → `白酒`
- 真实单股同步（`POST /stocks/refresh-single/600085`，走同花顺主通道 `source=ths`）后库内仍为 `中药`
- 脏值守卫：向 `writeback_stock` 直接灌 `中药Ⅱ` 与 `" 中药 II "`，库内落库结果均为 `中药`
- 清洗前后 `distinct industry`：134 → 132（`中药/中药Ⅱ`、`白酒/白酒Ⅱ` 两组归并）

### 10.5 后续维护约定

1. **任何新的写库入口都必须调用 `clean_industry_or_none`**，否则又会带进后缀；
2. 新增「行业敏感」的 SQL 清洗时，务必只 SET 目标列，`positions.updated_at` 是用户的整理时间锚点，不得触碰；
3. 若上游出现以 ASCII `I/V` 结尾且前面没有空白的行业名（例如 `AI`），现有正则会把末位 `I` 当后缀剥掉——届时改为「仅当后缀前有空白或整串为罗马数字时才剥离」。

---

## 11. 网格交易模块全面升级（2026-11-13）

对照金融口径逐项核查 `GridTrading.vue` + `gridCalculator.js` + `grid.py` + `grid_backtest.py`，修复 4 项计算偏差、补齐 4 项 UX 能力。

### 11.1 计算口径修复

| # | 问题 | 修复后 |
|---|---|---|
| 1 | 底仓档的买入本金误用 `basePrice` | **全部档位**本金 = `buyPrice × sharesPerGrid`；收益率分母 = `本金 + 买入费` |
| 2 | 最低佣金写死 5 元 / 免五二选一 | 新增 `单笔最低佣金(元)` 输入（默认 0.20，可填 5.00 / 0）；佣金率支持 0.5/10000 |
| 3 | ETF 照收印花税 | 51/15/56/58 开头自动免征并**置灰锁定**，服务端二次强制归零（`is_etf_code`）；A 股恢复 5.00（万分之 5） |
| 4 | 底仓股数与档位初始状态脱节 | 高抛区按 `floor(初始底仓股数 / 每格股数)` 从高到低标 `已持仓·待卖出`，其余 `待买入`；标尺圆点与表格**共用同一份 `levelHoldings`** |

单格公式（`gridCalculator.js`）：
```
买入费 = max(buyPrice × 股数 × 佣金率, 最低佣金)
卖出费 = max(sellPrice × 股数 × 佣金率, 最低佣金) + sellPrice × 股数 × 印花税率
单格净利 = (sellPrice − buyPrice) × 股数 − 买入费 − 卖出费
单格收益率 = 单格净利 / (buyPrice × 股数 + 买入费)
```

### 11.2 UX 升级

1. **按基准价步长生成**：`genMode = range | step`；step 模式以基准价为 0 号轴，支持 `百分比 / 固定差价` 步长 + 向上卖出格数 + 向下买入格数，自动生成 ±N 格线。
2. **手动补录成交**：新增「关联档位」下拉（可留空按成交价自动匹配最近档位）；卖出按 **FIFO 配对**同档买入批次，不足部分按底仓成本核算，单边买入不计已实现利润；`levelIndex` 随成交入库（`grid_trade_records.level_index`）。
3. **档位表倒序 + 现价分割线**：从高到低排列（上橙下蓝），在现价所在相邻两档间用 `span-method` 插入整行提示：
   `>>> 当前现价 ¥4.114（基准价 ¥4.070 | 距离最近买档 -1.07% / 距离最近卖档 +1.90%）<<<`
4. **第 4 / 第 5 张卡片改口径**：
   - 安全垫 = `(现价 − 价格下限) / 现价`；副标题按 `浮亏 ÷ 单格均利` 换算「距回本还需套利 X.X 格」，盈利时显示「已全面盈利」
   - 极限备用金 = **仅 `待买入` 档**的 `Σ(buyPrice × 股数 + 买入费)`，不重复计算已持有的高抛档

另：切换标的 / 从持仓导入时自动按现价铺开区间（`下限 = 现价×0.85`、`上限 = 现价×1.15`、基准取现价或持仓成本），并强制校验 `下限 < 基准价 < 上限`。

### 11.3 回测引擎同步

`grid_backtest.py` 新增 `order_fee()`：`max(金额×佣金率, 最低佣金) + 卖出印花税`；接口新增 `min_commission` / `stamp_duty_rate`，ETF 由服务端强制印花税 0。买入费按**各档真实买入价**计算（原实现已是，补充最低佣金兜底）。

### 11.4 数据与接口变更

- `migrate_grid_ux.py`（幂等）：`grid_strategies` 新增 `min_commission / gen_mode / step_type / step_input / grids_up / grids_down`，并把存量 ETF 策略的 `stamp_duty_rate` 归零
- `GridStrategyIn/Out`、`GridTradeIn/Out` 同步新增字段（`stepInput`、`levelIndex` 等）

### 11.5 实测结果（2026-11-13）

**510300（现价 4.114 / 底仓 3000 股 / 每格 500 股 / 万 0.5 / 最低 0.2 / ETF 免印花税 / 区间 3.46~4.68 / 10 档）**

| 档位 | 买入价 | 卖出价 | 单格本金 | 双边费 | 单格净利 | 收益率 |
|---|---|---|---|---|---|---|
| 10 | 4.558 | 4.680 | 2,279.00 | 0.40 | 60.60 | 2.66% |
| 7 | 4.192 | 4.314 | 2,096.00 | 0.40 | 60.60 | 2.89% |
| 1 | 3.460 | 3.582 | 1,730.00 | 0.40 | 60.60 | 3.50% |

- 本金逐档递减（2,279 / 2,218 / … / 1,730）→ 证明未使用基准价
- 分割线落在第 7 与第 6 档之间；标尺 5 蓝（待买入）+ 5 橙（已持仓）与表格完全一致
- 卡片：安全垫 15.90%、距回本「已全面盈利」、极限备用金 ¥9,261.00（5 个待买入档）、累计占用 ¥20,047.00

**600298 安琪酵母（现价 36.62 / 底仓 2000 股 / 每格 500 股 / 万 1 / 最低 5 元 / 印花税万 5 / 步长 1.5% 上 5 下 6）**

- 生成 11 档（36.62×1.015=37.169 起），4 档已持仓 / 7 档待买入，极限备用金 ¥122,661.00
- 第 11 档：本金 19,433.50、双边费 19.86（买 5 + 卖 5 + 印花 9.86）、净利 271.64、收益率 1.40%
- 距回本还需套利 5.8 格（浮亏 1,464 ÷ 单格均利 251.70）

**回测（510300 / 近 2 年 / 步长 1.5%）**：11 次配对，首笔买入费 0.24（=4,810.74×0.00005），首笔卖出费 0.25（ETF 无印花税），落袋利润 9,041.99。

`npm run build`（vue-tsc + vite）通过；验证用临时策略已删除，仅保留原有 510300 策略。

---

## 12. 网格配对小账本（Round-Trip 回合制）2026-11-13

解决两个遗留问题：① 上方底仓高抛后回落，旧逻辑拿「卖出价 − 底仓成本」算利润，产生虚假盈亏；② 同档多笔进出时无法指定配对批次。

### 12.1 数据模型 `grid_cycles`

| 字段 | 说明 |
|---|---|
| `cycle_type` | `LONG_FIRST` 低吸先买后卖 / `SHORT_FIRST` 底仓高抛倒差价 |
| `status` | `HOLDING_LONG` 持仓待卖 / `WAITING_REBUY` 高抛待接回 / `CLOSED` 已闭环 |
| 开仓腿 | `open_trade_id / open_direction / open_price / open_shares / open_fee / open_time` |
| 目标 | `target_close_price`（低吸档取档位卖出价，高抛档取档位买入价） |
| 平仓腿 | `close_trade_id / close_price / close_shares / close_fee / close_time` |
| `net_profit` | **仅 CLOSED 有值** =（卖出价 − 买入价）× 配对股数 − 双边手续费；未闭环强制为 NULL |

另在 `grid_trade_records` 增加 `pair_cycle_id`（手工指定配对目标）。

**配对规则**：按时间重放成交流水；优先使用 `pair_cycle_id`，否则同档位 **LIFO** 自动配对；无对手方则按方向新开回合。
回合 ID 采用 `cyc_<开仓成交ID>`，保证多次保存后手工指定的配对关系不失效。

### 12.2 指标口径（严格）

- 累计已实现网格净利 = `Σ net_profit (status = CLOSED)`；`HOLDING_LONG` / `WAITING_REBUY` 一律不计
- 动态摊薄成本 = `(初始底仓成本价 × 初始底仓股数 − 累计已实现净利) / 初始底仓股数`（无底仓时退化为净投入/持仓）
- 平仓腿的 `realized_profit` 由服务端回写为对应回合净利，原始流水可直接与券商交割单核对

### 12.3 前端

1. **补录弹窗**：新增「配对动作」下拉（`🔗 平仓接回 / 平仓止盈` 或 `🆕 新开仓回合`），默认选中同档最近回合；实时预览三种状态：
   - 闭环：`🎯 本回合闭环预计净赚 +¥XX.XX（底仓成本将再降 ¥0.0XX/股）`（绿）
   - 低吸开仓：`🎯 对应目标卖出价 ¥X.XXX（届时平仓预计净赚 +¥XX.XX）`（蓝）
   - 底仓高抛：`📤 底仓高抛开仓（待回落至 ¥X.XXX 接回），接回后预计锁利 +¥XX.XX`（紫）
2. **底部双视图**：胶囊切换 `🔄 网格配对小账本（回合制）` / `📋 原始交割流水（单边明细）`；账本支持 `全部 / ⏳待平仓待接回(X) / ✅已闭环结清(X)` 筛选，行内展示 档位&模式 → 开仓腿 → 状态&目标（含 `⚡ 一键填入平仓`）→ 平仓腿 → 本回合净利&摊薄贡献 → 撤销（撤销平仓腿会自动退回待平仓）
3. **第 3 张卡片**：`初始 ¥4.050 ➔ 当前 ¥4.030 | 💡 已完成 N 次闭环套利，累计抵扣底仓 ¥XX.XX（每股已降 ¥0.0XX）` + Tooltip 说明回合独立核算（LIFO）与券商移动加权平均法的差异

### 12.4 迁移

`migrate_grid_cycles.py`（幂等）：建表 + 加列 + 为「有成交但无回合」的历史策略自动回填账本。

### 12.5 实测（510300，底仓 3000 股 / 每格 500 股 / 成本 4.05）

| 场景 | 操作 | 结果 |
|---|---|---|
| A 低吸先买后卖 | 第 5 档买 3.948 → 卖 4.070 | 买入后 `HOLDING_LONG`、目标 4.070、净利 NULL、已实现 0；卖出后 `CLOSED`、净利 **+60.60**、已实现 60.60、摊薄成本 4.05 → **4.0298** |
| B 底仓高抛先卖后买 | 第 7 档卖 4.314 → 买 4.192 | 卖出后 `SHORT_FIRST/WAITING_REBUY`、目标 4.192、净利 NULL，已实现**仍为 60.60**（无虚假亏损）；接回后 `CLOSED`、净利 **+60.60**、已实现 121.20、摊薄 4.0096 |
| 手工指定配对 | 同档两笔卖出 4.314 / 4.350，买入时 `pairCycleId=cyc_c1` | 买入准确平掉 c1（+60.60），c2 仍 `WAITING_REBUY` |

UI 实测：牌面 2 个回合（1 待接回 / 1 已闭环）、标尺圆点与档位状态一致（第 7 档高抛后转「待买入」）、`⚡ 一键填入平仓` 自动带出 4.192×500 且预览 +¥60.60，提交后账本转为 `✅ 已完成套利闭环`，卡片 3 更新为「2 次闭环 / 抵扣 ¥121.20 / 每股降 ¥0.040」，摊薄成本 4.010。
`npm run build` 通过；验证策略已删除，库内无残留流水。

### 12.6 已知限制

- 配对的股数不一致时，按较小股数结算，差额不会自动拆出新回合（网格按固定每格股数交易，正常不会触发）
- 回合按「成交流水重放」推导，手工改数据库流水会导致账本在下次保存时按规则重算

---

## 13. 网格参数「严谨正交模式」（2026-11-13）

参数区只保留两个按钮组，**步长单位由网格模式自动绑定**（等比→百分比 %，等差→固定元），默认组合 = **按基准价步长 + 等比网格 + 1.5%**。

### 13.1 UI 布局与联动

| 维度 | 左 | 右 | 默认 |
|---|---|---|---|
| 网格生成方式（永远显示） | 按区间等分 | 按基准价步长 | **按基准价步长** |
| 网格模式（永远显示） | 等差网格 | 等比网格 | **等比网格** |
| 步长输入（仅步长模式） | `网格步长 (%)`（等比，复利） | `网格步长 (元)`（等差，固定差价） | 随模式自动切换，1.50% |

联动规则（`watch(form.mode)` 单向驱动，删除原 `step_type` 按钮组与反向 watch，避免循环）：
- 等比网格 → 步长单位 `%`，标签 `网格步长 (%)`，按复利 `P(k)=P0×(1+r)^k` 生成
- 等差网格 → 步长单位 `元`，标签 `网格步长 (元)`，按固定差价 `P(k)=P0+k×V` 生成
- 切换模式时按基准价自动换算输入值（`1.5% ↔ 4.14×1.5%=0.062`），保证换算法后网格密度基本不变
- 加载历史策略时同样按 `mode` 派生单位，若存量 `step_type` 与派生值不一致则先换算再赋值，避免「1.5% 被当成 1.5 元」
- 回测抽屉同步：删除「步长类型」单选项，输入框标签与单位随「网格算法」切换

### 13.2 四种正交组合的数学口径

以基准价 P0、向上 upCount、向下 downCount、百分比步长 r、固定差价 V 表示（`step_type` 仍独立落库，由模式派生）：

| 生成方式 | 网格模式 | 步长类型 | 节点公式 |
|---|---|---|---|
| 按基准价步长 | 等比 | percent（UI 自动） | `P(k) = round(P0 × (1+r)^k, 3)`（复利，单格收益率恒定） |
| 按基准价步长 | 等差 | amount（UI 自动） | `P(k) = round(P0 + k×V, 3)`（固定差价） |
| 按基准价步长 | 等差 | percent（仅接口/历史） | `δ = round(P0 × r, 3)`；`P(k) = round(P0 + k×δ, 3)`（单利） |
| 按区间等分 | 等差 / 等比 | — | 保持 `(max−min)/N` 与 `(max/min)^(1/N)` 不变 |

实现要点：等差百分比先把单格价差 `P0×r` 四舍五入到 3 位再按整数倍叠加，否则逐档四舍五入会让相邻差价在 0.549/0.550 之间抖动。每档买价 `P(k)`、卖价 `P(k+1)` 的口径不变。后端仍保留 `percent/amount` 两种取值（接口与历史数据兼容），只是 UI 不再让用户手选。

### 13.3 默认值与字段持久化

- 前端新建 / 重置 / 从持仓导入 → 默认 `step + geometric + percent`，步长 1.5%、上 5 下 6
- 数据库三列独立保存：`gen_mode`（range/step）、`mode`（arithmetic/geometric，即 grid_type）、`step_type`（percent/amount）+ `step_input`
- 列默认值同步改为 `step / geometric / percent`；迁移 `migrate_grid_orthogonal.py`（幂等）把历史 `step_type` 的 `fixed→amount`、`pct→percent`，并纠正「等比 + 固定差价」的历史脏组合
- 保存 → 重新加载实测不丢状态：`{genMode: step, mode: geometric, stepType: percent, stepInput: 1.5}`
- 存量策略 `510300` 已按新默认改写：`gen_mode=step / mode=geometric / step_type=percent / step_input=1.5 / 上5下6`，区间同步为 `lower=round(P0×1.015^-6,3)=3.786`、`upper=round(P0×1.015^5,3)=4.460`


### 13.4 实测（600298，P0 = 36.62，r = 1.5%，上 5 下 6）

**等比 + 百分比**：节点 `33.491 / 33.993 / 34.503 / 35.020 / 35.546 / 36.079 / 36.620 / 37.169 / 37.727 / 38.293 / 38.867`

| 相邻差价 | 0.502 | 0.510 | 0.517 | 0.526 | 0.533 | 0.541 | 0.549 | 0.558 | 0.566 | 0.574 |
|---|---|---|---|---|---|---|---|---|---|---|
| 单格收益率 | 1.499% | 1.500% | 1.498% | 1.502% | 1.500% | 1.500% | 1.499% | 1.501% | 1.500% | 1.499% |

差价随价格递增、单格收益率恒定 ≈1.50%（±0.002% 为三位小数取整误差）。

**等差 + 百分比**：节点 `33.326 / 33.875 / 34.424 / 34.973 / 35.522 / 36.071 / 36.620 / 37.169 / 37.718 / 38.267 / 38.816`，**每一档差价恒为 0.549 元**（= 36.62 × 1.5%）。等差口径下单格收益率随价位递减（1.65% → 1.43%）属数学必然，但每格落袋净利一致。

**回测**（600298 近 2 年，5 格）：等比百分比 / 等差百分比 / 等差固定元三组均跑通，各 17 次套利，首笔买入价 36.071，收益 9.51% / 9.53% / 9.53%。

`npm run build` 通过；验证策略已清理。（本节后续已精简为两组单选、步长单位随网格模式自动绑定，见 13.1）


### 13.4 实盘细节修正（2026-11-13，6 项）

以 510300（现价 4.088 / 基准 4.140 / 步长 1.5% / 上 5 下 6 / 底仓 4.629×3000 / 每格 500）实测核对：

| # | 问题 | 修复口径 |
|---|---|---|
| 1 | 步长模式下上下限可被手改，与档位不一致 | 输入框 `:disabled="form.genMode === 'step'"` + 标签旁「自动推算」微标；`watch(plan.config)` 实时回填最高档卖出价 / 最低档买入价（4.460 / 3.786）；切回「按区间等分」解除禁用 |
| 2 | 最近买/卖档取错档 | 最近买档 = **待买入**档中最大 `buyPrice`（第 6 档 4.079，-0.22%）；最近卖档 = **已持仓**档中最小 `sellPrice`（第 7 档 4.202，+2.79%）。严禁取未持仓档的卖出价 |
| 3 | 标尺圆点全画在 `buyPrice`，右侧留白 | 待买入画 `buyPrice`、已持仓画 `sellPrice`，第 7~11 档落在 4.202~4.460，第 11 档正好压在右边界 |
| 4 | 卡片 1 把日内涨跌幅与距基准混为一谈 | 拆为 `今日 -0.63% | 距基准 -1.26% (4.140)`，后者按 `(现价−基准)/基准` 单独着色 |
| 5 | 含底仓占用用档位理论买入价 | `maxTotalCapital = 初始建仓均价 × 初始建仓股数 + 待买入备用金`（4.629×3000 + 11794.70 = 25,681.70）；`buildGridPlan` 新增 `initialCost` 入参与 `summary.baseCostAmount`，无底仓时退回档位本金 |
| 5b | 底仓股数与上方格数不匹配无提示 | 「初始建仓股数」下方提示：`当前上方 5 格共分配 2,500 股底仓（剩余 500 股未挂网，可将向上卖出格数设为 6 格以全部分配）`，超配时反向提示 |
| 6 | 操作列可乱点、相邻两档不醒目 | `待买入`行禁用「记录卖出」、`已持仓`行禁用「记录买入」；`row-nearest-buy`（淡蓝 #f6fbff）/ `row-nearest-sell`（淡橙 #fffbf5）给现价相邻一买一卖加底色 |

实现位置：`GridTrading.vue`（模板禁止用态、`priceDivider`、`ruler.dots`、`levelRowClass`、`baseAllocationHint`、`toBasePct`）、`gridCalculator.js`（`initialCost` → `baseCostAmount` → `maxTotalCapital`）。

⚠️ 注意：`levelHoldings` 会把成交回合叠到底仓之上，若库内残留测试流水（如第 6 档 buy 4.078）会让「待买入」档变「已持仓」，导致最近买/卖档整体错位一档。核对前先确认 `grid_trade_records` / `grid_cycles` 为空。


### 13.5 策略参数八宫格重构（2026-11-17）

原参数区 3 行 × 6 列共 18 个控件（含重复的代码/名称/现价与 3 个低频费率），按同花顺条件单逻辑压缩为 **2 行 × 4 列**：

| 位置 | 第一行「定网格形状」 | 第二行「定底仓与格数」 |
|---|---|---|
| 1 | 初始基准价（元）+ `用现价 4.042` | 初始建仓股数（股） |
| 2 | 涨跌类型：左 `按比例 (等比%)` / 右 `按差价 (等差元)` | 初始建仓均价（元） |
| 3 | 单格步长（%）+ 灰字 `≈ ¥0.062/格` | 向上卖出格数 + 蓝字 `（上限 ¥4.512）` + `⚡ 配平底仓：设为 6 格` |
| 4 | 每格委托股数（股） | 向下买入格数 + 蓝字 `（下限 ¥3.768）` |

**顶栏收纳**

- 左侧：`策略参数` + 已保存标记 + `从现有持仓导入`；仅 `!selectedId`（新建）时在标题栏旁展开轻量「代码 / 名称」输入。
- 右侧：费率胶囊 `费率：佣金万1.0（最低¥0.20）· ETF免印花税 [⚙️ 费率设置]`（`el-popover` 内 3 个费率输入，ETF 时印花税禁用）+ `高级：按区间等分` 开关 + 回测按钮。
- 高级开关打开后：第 3/7/8 格语义替换为「网格数量 / 价格上限 / 价格下限」（解除禁用可手填），布局仍是 2×4 不跳动。

**底部速查条**（`flex-basis:100%` 另起一行）

```
📋 同花顺条件单速查 ➔ 价格区间：3.768 ~ 4.512 元 | 初始基准价：4.140 元 | 按差价：上涨 ¥0.062 卖出 / 下跌 ¥0.062 买入 | 每笔委托：500 股
```

切「按比例」后自动变为 `按比例：上涨 1.50% 卖出 / 下跌 1.50% 买入`，区间同步取档位真实上下限。

**实现要点 / 踩坑**

1. **CSS 优先级**：`.param-grid` 与 `.form-grid` 同权重时，后定义的 `.form-grid`（`auto-fit`）会覆盖 4 列 → 必须写 `.form-grid.param-grid`，否则渲染成 5 列。
2. **computed 取值**：`feeSummary` 里 `num(commissionWan)` 会把 computed 对象转成 0，显示「佣金万0.0」→ 必须 `commissionWan.value`。
3. 配平按钮放 `field-head` 右侧（label 行内），配平后 `baseAllocationHint` 变 null，按钮自动消失。
4. `advancedRange` 用可写 computed 映射 `form.genMode`，避免双向 watch 互相触发。
5. 速查条区间取 `plan.config`（档位实际值），不是手填的 `form.upper/lowerPrice`。

**实测**（510300）：4 列坐标 `330.75px × 4`、8 字段；`用现价 4.042`；胶囊「佣金万1.0（最低¥0.20）· ETF免印花税」；蓝字上限 4.512 / 下限 3.768（当前库 6 上 6 下）；切「按比例」→ 标签变 `单格步长 (%)`、速查变 `按比例 1.50%`、上限 4.526；高级开关切换后第 3/7/8 格语义正确替换、上下限可编辑；`npm run build` 通过。


### 13.6 下线「按区间等分」，固定按基准价步长（2026-11-18）

实盘不用区间等分，清除全部相关冗余：

| 清理项 | 说明 |
|---|---|
| `高级：按区间等分` 开关 | 标题栏已移除，`.advanced-switch` 样式一并删除 |
| range 分支 UI | 第 3 格固定「单格步长/单格差价」；第 7/8 格固定「向上/向下格数」，不再出现「网格数量 / 价格上限 / 价格下限」输入框 |
| 状态与监听 | 删除 `advancedRange` 可写 computed；`form.genMode` 字段及所有赋值/判断/`watch` 依赖全部移除；回填上下限的 watch 只依赖 `plan.config` |
| 提交口径 | `buildGridPlan` 与保存 payload 均显式写死 `genMode: 'step'` |

⚠️ **踩坑**：清理时把 `genMode` 从 `buildGridPlan({...})` 入参里**整个删掉**，`validateGridConfig` 里 `input.genMode === 'step' ? 'step' : 'range'` 直接回落到 **range**，页面表面正常（标签/格数都对）但切「按比例 1.5%」后上限仍是 4.512（等差值）而非 4.526，属静默算错。**必须保留显式 `genMode: 'step'` 传参**，不能只删字段。

**验证**（510300，6 上 6 下，基准 4.14）：

- 按差价 0.062 元：区间 `3.768 ~ 4.512`，速查 `按差价：上涨 ¥0.062 卖出 / 下跌 ¥0.062 买入`
- 按比例 1.50%：区间 `3.787 ~ 4.526`（= 4.14×1.015^6 / 4.14÷1.015^6），速查同步
- 页面上不再有「高级」开关、网格数量、上下限输入框；8 宫格字段不变；`npm run build` 通过


### 13.7 明细表横幅位置 + 标尺刻度精度修复（2026-11-18）

**问题 1：现价横幅插错行**

原 `levelRows` 用 `现价 >= level.buyPrice` 决定插入点。当某档为「已持仓·待卖出」且 `buyPrice < 现价 < sellPrice`（最低一档恰好买入价=基准价、卖价高于现价）时，横幅被插到该档**之前**，把它压到线下方，与顶部标尺（该档是橙色）矛盾。

修复：**按状态分区**——所有 `holding` 档排在上方，所有 `idle` 档排在下方，横幅固定落在两者分界处。等价语义是「有效触发价」：已持仓取 `sellPrice`、待买入取 `buyPrice`。

```js
const holdingRows = ordered.filter(l => levelStatus(l).code === 'holding');
const idleRows    = ordered.filter(l => levelStatus(l).code !== 'holding');
const rows = [...holdingRows, ...(divider ? [dividerRow] : []), ...idleRows];
```

**问题 2：标尺刻度被截成 2 位**

模板里 `ruler.lower.toFixed(2)` / `ruler.upper.toFixed(2)` / `basePrice.toFixed(2)` 把 `0.380 / 0.434 / 0.524` 显示成 `0.38 / 0.43 / 0.52`。

修复：新增 `priceDigits` computed —— ETF（51/15/56/58）或任一价格含 3 位小数时返回 3，普通股票返回 2：

```js
const priceDigits = computed(() => {
  if (isEtf.value) return 3;
  const need3 = [basePrice, stepInput, planUpper, planLower]
    .some(v => v > 0 && Math.abs(v * 100 - Math.round(v * 100)) > 1e-6);
  return need3 ? 3 : 2;
});
```

**实测**（510300，把基准价临时改 4.00 构造边界场景）：

- 标尺：`下限 3.628 / 基准 4.000 / 上限 4.372`（3 位）
- 现价 4.058，档 7 `买 4.000 / 卖 4.062` 为已持仓：横幅落在档 5 之后，档 1~4（待买入）全部在线下
- 自动校验：线上无「待买入」、线下无「已持仓」→ **OK 橙上蓝下**
- 横幅百分比同步正确：最近买档 `3.814 → -6.01%`、最近卖档 `4.062 → +0.10%`
- `npm run build` 通过

## 14. 持仓「实际成本还原」附属行（做T / 分红）2026-11-19

### 14.1 需求口径

主行保持同花顺摊薄口径不动（成本价 15.02 / 成本金额 3004.000 / 盈亏额 4656.000 / 盈亏% 154.99%），底部「汇总」行也仍按主行汇总。做T与分红属于**已落袋现金**，摊薄成本价不含它，但本金确实收回了，所以另起一条小字附属行还原「真金白银投入」：

| 指标 | 公式 | 达仁堂实测 |
|---|---|---|
| 已落袋 | `realized_profit + dividend_amount` | 2526.51 + 1821.00 = **4347.51** |
| 实际成本金额 | 主行成本金额 + 已落袋 | 3004.000 + 4347.51 = **7351.510** |
| 实际成本价 | 实际成本金额 ÷ 持仓量（3 位小数） | 7351.51 ÷ 200 = **36.758** |
| 当前实际获利 | 主行市值 − 实际成本金额（≡ 主行盈亏额 − 已落袋） | 7660.00 − 7351.51 = **+308.49** |
| 当前实际盈亏% | 当前实际获利 ÷ 实际成本金额 × 100 | **+4.20%** |

### 14.2 数据与接口

| 层 | 变更 |
|---|---|
| `positions` 表 | 新增 `realized_profit` / `dividend_amount`（`NUMERIC(18,2) DEFAULT 0`，nullable） |
| 迁移 | `stock-service/migrate_positions_actual.py`（幂等 `ADD COLUMN IF NOT EXISTS` + 存量 NULL → 0） |
| Schema | `PositionOut.realized_profit/dividend_amount: float = 0.0`；`PositionIn` 两者默认 **None = 未提供** |
| 写入 | 两处 upsert 统一走 `_conflict_set_map()`：这两列用 `COALESCE(excluded, 原值)`，**整数组覆盖（刷新现价）不会把它们清零** |
| 编辑入口 | 「修改」弹窗新增 `做T实现盈亏` / `分红收益` 两个 `el-input-number`（默认 0，可负） |

### 14.3 前端实现（Positions.vue）

el-table 没有「在主行下方插一条数据之外的 `<tr>`」能力（`type="expand"` 会多一列、破坏 14 列布局），因此走 **DOM 托管**：

```js
syncActualSubRows()  // 只对 hasActualAdjustment(row) 的行插入/更新 tr.actual-sub-row
```

三条防错设计：

1. **按代码回查行数据**：不按 `tbody.children` 下标取 `tableData[index]`（排序后必错位），改读主行第 2 个 cell 的代码文本 → `Map<code, row>`。
2. **MutationObserver 兜底**：监听 body tbody 的 `childList/subtree/characterData`，覆盖 el-table 内部重渲染、排序、行内容 patch；同步前后 `disconnect/observe` + `actualSubRowSyncing` 标志防止自触发死循环。
3. **签名比对**：每行用 `JSON.stringify(cells)` 存到 `tr.dataset.signature`，内容没变就不重建，避免逐帧闪烁。

样式：`padding: 1px 0` / `font-size: 12px` / 顶部 `1px dashed` / 底色 `#f7fbfe`（黄底风险行自动切 `#fffbe8` 同色系）/ 序号列留空不占号。

### 14.4 踩坑记录

| 现象 | 根因 | 修法 |
|---|---|---|
| 「盈亏额」列文字被省略号截断 | 该列实宽仅 **112px**，`已落袋 4347.51 \| 当前获利 +308.49` 需要 **202px** | 按 `\|` 折成两行（`span.subrow-line` 块级），实测行高 36px，仍远矮于主行 46px |
| 黄底行悬停说明整行错位 | `handleRiskTipMove` 用 `parent.children` 下标反查 `tableData[index]`，附属行把行序顶乱 | 先过滤掉 `.actual-sub-row` 再 `indexOf` |
| 点附属行会打开资金流抽屉 | el-table 的 row-click 是行内绑定（本不该触发），但保险起见 | `openDrawer(row)` 增加 `if (!row || !row.code) return` |

### 14.5 实测（本地 3000 + 8000，临时写入后已还原）

- 达仁堂 600329：附属行紧贴主行，15 列逐列 `left/width` 误差 < 1px，字号 12px，`+308.49` / `+4.20%` 显示红色（`#f56c6c`，正数）
- 伊利股份 600887（非黄底行）：`实际 29.996 / 实际 5999.200 / 已落袋 1500.00 +478.80 / 当前 +7.98%`，浅蓝底 + 虚线正常
- 点「修改时间」表头升/降序：附属行始终跟住 600329，未错位
- 汇总行仍为 `204418.29 / 187321.40 / -17096.89 / -8.36%`（= 主行口径，未被已落袋污染）
- `npm run build`（vue-tsc + vite build）通过

## 15. 双库同构 + PATCH 单条更新 + 防误删熔断（2026-11-19）

### 15.1 NAS 冷备库表结构同构

`migrate_positions_actual.py` 升级为「可指定目标库」：

```bash
python migrate_positions_actual.py                  # 只迁本地主库（默认）
python migrate_positions_actual.py --target nas     # 只迁 NAS 冷备库
python migrate_positions_actual.py --target both    # 双库一起迁
python migrate_positions_actual.py --compare        # 只读比对双库列结构（不写任何数据）
```

- 迁移只做 `ADD COLUMN IF NOT EXISTS ... NUMERIC(18,2) DEFAULT 0` + 新列空值补 0，**不搬运任何持仓数据**；
  NAS 旧数据不会被反向覆盖到本地（这是「结构同构」，不是「数据回灌」；数据回灌只在 `db_sync.py pull-from-nas` 时发生）。
- `--compare` 只读 `information_schema.columns`，逐列比对 `data_type / numeric_precision / numeric_scale / is_nullable / column_default`，有差异时退出码 1。
- 执行结果：本地 16 列 / NAS 16 列，**两库 positions 列结构完全一致**。

> 备份口径提醒：`db_sync.py` 的 `ensure_schema()` 本来就会按 ORM 给目标库补列，所以下次 `push-to-nas` 也会自动带上这两列；
> 本迁移的意义是「不等下次推送、当场把 NAS 结构对齐」，避免回灌时缺列。

### 15.2 `PATCH /api/portfolio/{code}`：单条更新，永不含 DELETE

| 项 | 说明 |
|---|---|
| 入参 | `PositionPatch`（全部字段可空，`model_dump(exclude_unset=True)` 只取「本次提交」的键） |
| 写入 | 只 `UPDATE positions WHERE code = :code`；未提交字段一律保持原值；`code` 由路径决定，不接受改代码 |
| 重算 | 该行 `market_value / profit_amount / profit_ratio` 按 `cost_price × shares`、`current_price × shares` 重算 |
| 占比 | 全表 `position_ratio` 批量重算（派生快照，**不触碰其他行 updated_at**） |
| 时间 | 显式刷新该行 `updated_at`（用户主动修改，符合隔离铁律） |
| 边界 | 代码非 6 位 → 400；持仓不存在 → 404；空 body → 400 |

前端 `Positions.vue` 的「修改 → 保存」已从 `PUT /positions/{code}` 切到 `PATCH /{code}`，且 payload 只带弹窗能改的 7 个字段
（`costPrice / quantity / realizedProfit / dividendAmount / avgPe / eps / eps3y`），彻底脱离全量覆盖路径。

### 15.3 `POST /api/portfolio` 防误删熔断

```python
existing = count(*) from positions
submitted = len(payload)
if not force and existing > 3 and (submitted <= 1 or submitted < existing * 0.5):
    raise HTTPException(400, "...改用 PATCH /api/portfolio/{code}；确需批量清理请加 ?force=true")
```

| 场景 | submitted | 是否熔断 |
|---|---|---|
| 前端整表保存 / 刷新现价（25→25） | 25 | 否 |
| 逐条删除（25→24→23…） | 每次 N-1 | 否（永远 > 50%） |
| 批量导入（数组变长） | N+k | 否 |
| 单行数组 / 空数组 | 1 / 0 | **是（400，不执行 DELETE）** |
| 一次删掉一半以上 | < N/2 | **是**（需 `?force=true`） |
| 库内 ≤3 条时清空 | 0 | 否（`existing > 3` 不成立） |

前端 `saveTableData()` 已把后端 `message` 透出到 `ElMessage`，熔断时用户能直接看到「改用 PATCH / force」的提示。

### 15.4 附属行除零兜底

负数做T可能把「实际成本金额」压到 ≤0，此时 `当前实际盈亏%` 会算出 `NaN` / `Infinity`：

```js
const ratioValid = actualCost > 0;
{ text: ratioValid ? formatSigned(actualRatio, 2, '%') : '--', className: ratioValid ? tone : 'is-muted' }
```

同时 `formatSigned()` 对非有限值统一返回 `--`；持仓量为 0 时成本价显示 `实际 --`。

### 15.5 验收记录（2026-11-19）

| 断言 | 结果 |
|---|---|
| `PATCH /api/portfolio/600329` 写已落袋 / 改数量 200→210→200 | 200，市值 8011.5（=38.15×210）、成本 3154.2（=15.02×210）自动重算，改回后还原原值 |
| 每次 PATCH 后持仓行数 | 恒为 **25** |
| 每次 PATCH 后汇总（成本 / 市值 / 盈亏） | `204418.29 / 188093.40 / -16324.89` 全程不变 |
| `POST` 单行数组 / 两行数组 / 空数组 | 均 **400** 熔断，库内仍 25 行、成本仍 `204418.29` |
| `PATCH` 不存在代码 / 空 body | 404 / 400 |
| 双库结构比对 | 16 列完全一致 |
| `npm run build` | 通过（vue-tsc + vite） |

> 测试全程只动了达仁堂一行，测完已用 `PATCH` 还原其 `realized_profit=2526.51 / dividend_amount=1821.00`，
> 并把 `updated_at` 恢复为测试前的 `2026-11-18T17:39:42.360715+00:00`；未执行任何 `./dev.sh` 或 kill。

## 16. 精度 / 板块 / 仓位占比一致性修复（2026-11-20）

### 16.1 ETF 市值精度（前端不再截断现价）

| 位置 | 修法 |
|---|---|
| `Positions.vue::recalcRow()` | 中间计算全部用原始精度 `currentPrice × quantity`，**只在赋值展示/落盘时** `toFixed(2)` |
| `Positions.vue::getPriceFromQuoteItem(item, code)` | ETF/LOF（51/15/56/58）刷现价保留 **3 位**小数，个股仍 2 位 |
| 后端 `_position_to_out()` | `current_price` 输出从 `round(…,2)` 改为 `round(…,4)`，与库内 `NUMERIC(14,4)` 同精度 |
| 后端 `list_positions()` / PATCH / upsert | 分母统一为 `Σ ROUND(price×qty, 2)`，与逐只 `market_value` 同口径 |

实测：`510300` 现价 `4.058 × 4000` → **API 市值 16232.00 = 前端单元格 16232.000**（修复前 4.06×4000=16240，差 8 元）。

### 16.2 板块语义统一

| 项 | 说明 |
|---|---|
| `app/utils/industry.py::clean_industry_or_none` | `'-' / '--' / '—' / '–' / '－' / 纯空白` 一律返回 `None`（新增 `_PLACEHOLDER_RE`），占位符不再入库 |
| `holdingsImport.js` | 新增 `normalizeSectorText / resolveSector / isFundCode`：剥 `II·II·Ⅲ` 后缀、占位符归空；ETF 无行业时默认 `基金` |
| `Positions.vue` | 新增 `normalizeSectorLabel()`：聚合与「板块」列展示统一口径（脏后缀/空值 → 未分类）；`sectorBreakdown`、`stockBreakdown`、板块列 formatter 全部走它 |
| 编辑弹窗 | 新增「板块」输入框，`PATCH` payload 带 `sector`（留空 = `null` → 未分类），可给个股/ETF 设自定义板块 |
| 刷现价补全 | 仅当本地板块为空时才用行情 f100 补，**不覆盖用户自定义板块** |
| `_sync_stocks_from_positions` | ETF（51/15/56/58）不再回写 `stocks.industry`，避免「白酒 / 宽基ETF / 黄金」污染全市场行业筛选 |
| 整表覆盖 `sector` | 纳入 `_COALESCE_COLUMNS`：占位符洗成 None 时保留库中原值，不会被整表保存清空 |

**存量清洗**（本地库，单事务）：

```sql
UPDATE positions SET sector = trim(regexp_replace(trim(sector), '[[:space:]　]*[IⅠⅡⅢⅣV]+$', ''))
WHERE sector ~ '[IⅠⅡⅢⅣV]+$';             -- 10 行：中药Ⅱ/白酒Ⅱ/旅游零售Ⅱ → 去后缀
UPDATE positions SET sector='白酒'      WHERE code='512690';
UPDATE positions SET sector='宽基ETF'   WHERE code='510300';
UPDATE positions SET sector='黄金'      WHERE code='518880';
```

`updated_at` 的 md5 指纹改前改后完全一致（25 行 0 变化）。

### 16.3 `position_ratio` 不再被整表保存清空

- 新增 `app/services/position_metrics.py::recalc_position_ratios(db)`：唯一口径
  `占比 = ROUND(shares×current_price, 2) ÷ ΣROUND(…,2) × 100`，落库 4 位小数。
- `_conflict_set_map()` 把 `position_ratio` 从 upsert 的 SET 里**排除**（此前 `excluded.position_ratio` 恒为 NULL，每次整表保存都会清空全表）。
- 四个写入口统一在写完后调用该函数：`replace_positions`（整表覆盖）、`upsert_position`（新增/改单）、`patch_position`（PATCH）、`daily_sync._step_positions`（收盘刷新现价，先 flush 再重算）。

### 16.4 验收（2026-11-20）

| 断言 | 结果 |
|---|---|
| `positions` 行数 | **25** |
| 板块带 `II/Ⅱ` 后缀行数 | **0**（改前 10） |
| 板块为 `'-'` 或 NULL 行数 | **0**（改前 1 行 `'-'`） |
| `position_ratio IS NULL` 行数 | **0**（整表 POST 后仍为 0） |
| 全量 POST 前后指纹（含 updatedAt/市值/占比/板块） | **完全一致**（`2b8536b3`），无副作用 |
| POST 局部数组 | 仍 400 熔断 |
| 板块分组 | 中药 **单组 9 只 26.99%**（改前裂成 9.71% + 17.27%）；白酒 3 只（含 512690）；宽基ETF 8.63%；黄金 0.40%；无 `-`/未分类分组 |
| 汇总行 | 成本 `204418.29` / 市值 `188085.40` / 盈亏 `-16332.89` / 仓位 `100.00%`，与 API 合计一致 |
| 510300 / 512690 市值 | 前后端均 `16232.00` / `8932.00`，无 2 位截断尾差 |
| `npm run build` | 通过 |

## 17. 全市场主力抢筹榜 500 修复（2026-11-21）

### 17.1 现象与根因

`GET /api/fund-flow/market-rank?indicator=今日|5日|10日` 三个维度全部 **HTTP 500（约 0.1s 内失败）**，同日 `/api/lhb/daily`、`/api/fund-flow/stock/{code}` 均正常。

**第 1 层（上游）**：原实现调 `ak.stock_individual_fund_flow_rank()`，该函数按 `total/100` **翻完全部页面**——
全市场约 5900 只 ≈ **每次点击 50 次 push2 请求**，直接触发东财风控。堆栈：

```
akshare/stock/flow/stock_fund_em.py:162  stock_individual_fund_flow_rank → r = http.get(url, params)
akshare/utils/http.py:138                get → request("get", ...)
akshare/utils/http.py:122                request → _raise_if_push2_ban(url, exc)
akshare/utils/http.py:97                 _raise_if_push2_ban → raise Push2RateLimitError
caused by requests.exceptions.ConnectionError:
    ('Connection aborted.', RemoteDisconnected('Remote end closed connection without response'))
    host=push2.eastmoney.com  path=/api/qt/clist/get?fid=f62&pz=100&...
```

**第 2 层（应用）**：路由直接 `await svc.market_rank()`，无缓存、无异常捕获 → 异常冒泡成裸 500。

**上游探测结论（2026-11-21 实测，`trust_env=False`）**：

| 探测目标 | 结果 |
|---|---|
| `push2/push2delay/push2his` 的 `/api/qt/clist/get`（含 http、去 ut、加 cb、换 fs 等 7 种变体） | **全部 RemoteProtocolError**（路径级风控 RST） |
| `push2his` 的 `/api/qt/stock/kline/get` | 200 ✅ |
| `push2 / push2his` 的 `/api/qt/ulist.np/get` | **200 ✅**，单次 400 只 0.14s，且自带 f62/f164/f174 多周期资金流字段 |
| `datacenter-web` / 腾讯 / 新浪 | 200 ✅ |

结论：**东财只封了 `clist` 排名接口，`ulist` 批量接口完全正常**。

### 17.2 修复方案

| 项 | 做法 |
|---|---|
| 数据源 | 改为 `ulist.np/get`：从 `stocks` 表取全市场 A 股代码（排除 5/1 开头的基金债券），**500 只/批、4 并发、共 12 批**，一次抓取同时带回今日/5日/10日字段 |
| 排序 | 本地按对应维度 `mainNetInflow` 降序（None 排最后）取 TOP100，替代上游排序 |
| 缓存 | 模块级快照 `_rank_snapshot`（**300 秒 TTL，三个维度共享**）+ `asyncio.Lock` 双检，切 Tab 不再打上游（复测 8~13ms） |
| 容错 | `trust_env=False` 绕开系统/终端代理；三网关回退（push2 → push2his → push2delay）；单批失败不影响整体，日志记 warning |
| 降级 | 上游失败 → 有快照则回快照并标 `stale=true` + `updatedAt` + "已展示 X 分 Y 秒前的缓存"；无快照则 `rows=[]` + 可读 `message`，**HTTP 200，绝不裸 500** |
| 数值清洗 | 统一走既有 `_to_float` / `_clean_scalar` / `_normalize_code`：`"-"` / `NaN` / `Inf` → `None`，不参与排序 |

接口返回结构（向后兼容，`rows` 字段不变）：

```json
{"indicator":"今日","rows":[...],"count":100,"source":"eastmoney-ulist 12/12批",
 "stale":false,"updatedAt":"2026-11-22T01:45:33+08:00","message":""}
```

前端 `FundFlow.vue` 只读 `data.rows`，**无需改动**。

### 17.3 验收（2026-11-22 01:4x）

| 维度 | HTTP | 耗时 | count | 榜首 | 字段完整 | 降序 |
|---|---|---|---|---|---|---|
| 今日 | 200 | 0.52s（首拉）/ 0.013s（缓存） | 100 | 000530 冰山冷热 +8.93亿 | 无缺失 | ✓ |
| 5日 | 200 | 0.37s / 0.011s | 100 | 688012 中微公司 +18.85亿 | 无缺失 | ✓ |
| 10日 | 200 | 10.3s（首拉，含网关回退）/ 0.008s | 100 | 688256 寒武纪 +37.08亿 | 无缺失 | ✓ |

降级分支单测（monkeypatch 抛错）：有快照 → `count=1, stale=true, message="…已展示 10 分 20 秒前的缓存"`；无快照 → `count=0, stale=true` + 可读原因。

## 18. 抽屉图表浮窗裁切修复（2026-11-23）

### 18.1 问题与定位

`FundFlowDrawer.vue` 的两个自绘 SVG 图表都用「光标坐标 + 固定偏移」摆浮窗，**没有翻转与边界钳制**：

| 图表 | 原实现 | 现象 |
|---|---|---|
| 股价涨跌 vs 主力吸筹/出货（近 30 日） | `left: hoverPos.x` + CSS `transform: translate(14px, -50%)` | 悬停最后几日，浮窗右半截被卡片/抽屉裁掉 |
| K 线透视舱 | `left: klineHoverPos.x + 14`、`top: y - 10` | 同上（同一套绝对定位逻辑） |

项目内其余浮窗：`Positions.vue::handleRiskTipMove` 已按视口宽度翻转 + 8px 边距；`.pie-tip` 为固定定位且出现位置在卡片中部，未复现该问题 —— 本次只改抽屉这两个。

### 18.2 修复

新增**共用定位函数**（两个图表共用一份，避免再次分叉）：

```js
const TOOLTIP_GAP = 14, TOOLTIP_MARGIN = 8;
function placeTooltip(anchorX, anchorY, tipW, tipH, boxW, boxH) {
  const maxLeft = Math.max(boxW - TOOLTIP_MARGIN - tipW, TOOLTIP_MARGIN);
  let left = anchorX + TOOLTIP_GAP;
  if (left + tipW > boxW - TOOLTIP_MARGIN) {
    const flipped = anchorX - TOOLTIP_GAP - tipW;      // 右侧放不下 → 翻到左侧
    left = flipped >= TOOLTIP_MARGIN ? flipped : maxLeft;
  }
  left = Math.min(Math.max(left, TOOLTIP_MARGIN), maxLeft);
  const maxTop = Math.max(boxH - TOOLTIP_MARGIN - tipH, TOOLTIP_MARGIN);
  const top = Math.min(Math.max(anchorY - tipH / 2, TOOLTIP_MARGIN), maxTop);
  return { left, top };
}
```

- **尺寸测量**：浮窗尺寸不固定（日期/金额位数、K 线有无「距成本」行），首帧用估算尺寸 `170×88 / 180×112` 先定位避免闪到左上角，再在 `requestAnimationFrame` 里按 `offsetWidth/offsetHeight` 校正（rAF 去重，不逐帧刷布局）。
- **不再用 CSS `transform` 偏移**：全部由 JS 算绝对坐标，杜绝「transform 把浮窗推到容器外」。
- `pointer-events: none`（原有，保留）+ `z-index: 10 → 30`，浮窗既不拦截 hover（防闪烁），也不会被卡片内其他层遮住。

### 18.3 验收（本地 3017 + 无头 Chrome，达仁堂 600329）

| 图表 | 悬停位置 | 浮窗左边界 | 右边界 | 容器宽 | 是否在界内 |
|---|---|---|---|---|---|
| 股价 vs 主力 | 首日（0.5%） | 17 | 162.6 | 690 | ✅ |
| 股价 vs 主力 | 中间（50%） | 359 | 519 | 690 | ✅ |
| 股价 vs 主力 | 最新一日（99.5%） | 515 | **672.4** | 690 | ✅（翻转到左侧） |
| K 线 | 首日 | 17 | 143.9 | 690 | ✅ |
| K 线 | 最新一日 | 545 | **671.9** | 690 | ✅（翻转到左侧） |

- 两处浮窗计算样式均为 `pointer-events: none` / `z-index: 30`；
- 最右一日浮窗内容完整（`2026-11-20 / 收盘价 37.47 / 主力净流入 -1165.3万 / 10日累计 -5571.3万`），无裁切；
- `npm run build`（vue-tsc + vite）通过。

## 19. 🔥 龙虎榜图标永久常亮修复（2026-11-24）

### 19.1 根因

`mini_summary()` 里的判定是 `SELECT DISTINCT code FROM stock_lhb_daily WHERE code IN (...)` —— **没有任何时间条件**。
而 `run_lhb_sync()` 每次只拉「今日往前 10 天」的数据但**只增不删**，历史行永久留在表里，于是任何上过一次榜的股票 🔥 就永久点亮（000568 泸州老窖 2026-10-30 上榜，25 天后仍在亮）。

### 19.2 修复

**后端** `app/services/fund_flow.py::mini_summary()`：

```python
lhb_rows = await session.execute(
    select(StockLhbDaily.code, func.max(StockLhbDaily.trade_date))
    .where(
        StockLhbDaily.code.in_(normalized),
        StockLhbDaily.trade_date >= text("CURRENT_DATE - INTERVAL '7 days'"),
    )
    .group_by(StockLhbDaily.code)
)
lhb_dates = {code: latest for code, latest in lhb_rows}
...
"lhb": latest_lhb is not None,                      # 兼容原有布尔字段
"lhbDate": latest_lhb.isoformat() if latest_lhb else None,   # 新增：最新上榜日
```

- 窗口：`CURRENT_DATE - INTERVAL '7 days'`（近 7 个自然日，含今天）；`CURRENT_DATE` 取数据库时区当天，不做应用层推算。
- 一次性 `GROUP BY` 同时拿到「是否上榜 + 最新日期」，不额外增加查询次数。
- **不删除任何历史记录**（同步逻辑与 `stock_lhb_daily` 数据均未触碰）。

**前端** `Positions.vue:1346`：`v-if` 逻辑不变，`title` 改为动态日期：

```html
<span v-if="fundSummary[scope.row.code]?.lhb" class="lhb-badge"
      :title="`近期龙虎榜 (${fundSummary[scope.row.code]?.lhbDate || '—'})`">🔥</span>
```

### 19.3 验收

| 断言 | 结果 |
|---|---|
| `GET /api/fund-flow/mini-summary?codes=000568` | `lhb: false`、`lhbDate: null`（10-30 已超出 7 日窗口） |
| 窗口内股票 `000530`（11-20 上榜） | `lhb: true`、`lhbDate: "2026-11-20"` |
| `stock_lhb_daily` 总行数 | **1422**（改前改后一致，无删除） |
| 窗口起点核对 | `CURRENT_DATE - INTERVAL '7 days'` = 2026-11-17 |
| `npm run build` | 通过 |

## 20. 持仓页改版「隔离预览」（2026-11-26）

### 20.1 隔离方式（原 `Positions.vue` 零改动）

| 项 | 做法 |
|---|---|
| 新文件 | `stock-web/src/components/PositionsPreview.vue`（由 `Positions.vue` 整份复制，2074 行 → 独立演进） |
| 临时路由 | 本项目没有 vue-router，用「菜单 key + history」实现：`/positions-preview` ↔ `activeMenu='positionsPreview'`。`App.vue` 的 `onMounted` 读 `location.pathname` 直接进预览页，`watch(activeMenu)` 用 `history.replaceState` 同步地址，刷新不丢 |
| 菜单项 | `sideMenus` 末尾追加 `{ key: 'positionsPreview', label: '持仓改版预览', icon: View }`，`menuTitleMap` 加同名标题 |
| 回滚 | 删 `PositionsPreview.vue` + 移除 `App.vue` 里 import / 菜单项 / menuTitleMap / 模板分支 / history 同步（共 5 处，均有注释标记） |

`Positions.vue` 校验：改动前后 md5 均为 `25dde2f9678c820e3ffe53cf58b15557`。

### 20.2 五项优化

**① Top10 环图补「其他」切片**（`stockPieData`）
Top10 之外还有 15 只，原实现把它们丢弃后由 `buildPieSlices` 把 Top10 归一化铺满 360°，面积被放大（实际只占 68%）。
现补一块灰色 `其他（剩余 15 只）`，占比 = `100 - Σ前10（保留 2 位）`，保证图例百分比之和严格 `100.00%`。

**② 仓位分类表去冗余**（模板 + `sectorBreakdown`）
- 「XX 汇总」行仅当 `sector.stocks.length >= 2` 时渲染（单只标的板块不再重复一行）；
- 「持仓数量」列 → 「持仓市值」（2 位小数，分组求和 + 总计同步换）；
- 主表汇总行「持仓量」→ `-`（股与 ETF 份额不同量纲，不再相加）。

**③ 板块环图**
- 调色板 10 色 → 16 色且相邻色相错开（蓝/绿/黄/红/紫/青/橙/宝蓝/粉/橄榄…），13 板块不再循环撞色；
- `占比 < 2%` 的尾部板块折叠为灰色 `其他（N 个板块）`，悬停浮窗按行展示被折叠的明细（`white-space: pre-line`）；
- 环心新增「总市值 / 紧凑金额（亿·万）/ N 只」，`pointer-events: none` 不挡 hover。

**④ 数值格式**
| 列 | 规则 |
|---|---|
| 成本价 | 统一 `toFixed(3)`（纵向按小数点对齐） |
| 现价 | 个股 2 位；ETF/LOF（51/15/56/58）3 位（`formatPriceCell`） |
| 成本金额 / 市值 / 盈亏额 | 统一 2 位（主表 + 汇总行） |
| 附属行「实际成本金额」 | 3 位 → 2 位（与主表金额一致；「实际成本价」仍 3 位） |

**⑤ 盈亏红绿**（`tableCellClassName` + `formatSignedMoneyCell` / `formatSignedPctCell`）
盈亏额与盈亏% 按符号上色：盈利 `#e34d4d`（红，补 `+`）、亏损 `#16a34a`（绿）、零值中性；不再沿用「盈利整行变红」的老样式。附属行沿用原有 `is-up / is-down`。

### 20.3 验收（3017 临时端口 + 无头 Chrome）

| 断言 | 结果 |
|---|---|
| `/positions-preview` 直达 + 菜单末尾「持仓改版预览」 | ✅ 高亮、标题正确 |
| 板块环图切片数 / 百分比合计 / 颜色去重 | 10 块（9 大 + 其他）/ **100.00%** / **10 个颜色互不相同** |
| 折叠浮窗内容 | `其他（4 个板块）: 2.86%` + 航空机场/黄金/化学原料/教育 逐行明细 ✅ |
| Top10 环图 | 11 块（10 + `其他（剩余 15 只） 31.89%`），合计 **100.00%** ✅ |
| 分类表 | 表头「持仓市值」；仅中药/白酒/调味发酵品（≥2 只）有汇总行；总计 29 行 ✅ |
| 主表汇总行 | 持仓量 `-`，成本 206281.19 / 市值 184099.40 / 盈亏 -22181.79 / `100.00%` ✅ |
| 格式 | 成本价 `4.486/98.273/15.020`；现价 ETF `3.959`、个股 `78.01`；金额 `15836.00` ✅ |
| 红绿 | `+4422.00 / +147.20%` → `rgb(227,77,77)`；`-2108.00 / -11.75%` → `rgb(22,163,74)` ✅ |
| 原持仓页 | 市值仍 `15836.000`、Top10 仍 10 块无其他、分类表仍「持仓数量」、环心无文字 ✅ |
| `npm run build` | 通过 |

## 21. 环图悬停浮窗裁切 + 切片错位/白缝（2026-11-27）

### 21.1 排查结论

打开 `PositionsPreview.vue` 发现 01:13 的版本已包含「Teleport + fixed + 翻转钳制 + is-active/is-dimmed」的骨架，
本次逐切片实测（768/1280/1680 三种视口 × 两张环图共 21 个切片）确认：浮窗未越界、切片 bbox 无位移，
但仍存在三处**结构性隐患**，按你的要求一并加固：

| 隐患 | 后果 |
|---|---|
| `placePieTip` 直接用 `offsetWidth/offsetHeight` | 元素首帧/隐藏时读到 0，按 0 宽算边界 → 浮窗会被定位到视口外（偶发“右侧冲出”） |
| 切片只靠 `fill` 无描边 | SVG 抗锯齿在相邻切片边界留下 1px 浅色细缝，压暗到 0.4 时尤其明显（“白缝”） |
| `.pie-tip` z-index=999 | 低于 Element Plus 浮层（2000+），极端情况会被盖住 |

### 21.2 修复

**① 浮窗（两张环图共用 `placePieTip`）**
- `position: fixed` + `Teleport to="body"`：脱离 `.pie-card / .allocation-card`，任何祖先的 `overflow/transform` 都不可能裁切；
- 默认光标右下偏移 14px，右侧不够则翻到左侧，上下同理，四周最小 8px；
- **新增兜底尺寸**：`const w = tipW > 0 ? tipW : 140`（高度同理 26），元素未测量时也不再算出越界坐标；
- 首帧用估算尺寸落位、`requestAnimationFrame` 里按真实尺寸校正（避免闪光跳位）；
- `z-index: 999 → 9999`、`pointer-events: none`、`max-width: 240px` + `white-space: pre-line` + `overflow-wrap: anywhere`（「其他」多行明细自动换行）。

**② 切片（`path`）**
- 保持 `is-active`（`opacity:1` + `brightness(1.06)`）/ `is-dimmed`（`opacity:0.4`），**无任何 transform/位置变化**；
- 每个切片加 `:stroke="item.color" stroke-width="0.6" stroke-linejoin="round"`：用同色描边覆盖抗锯齿缝隙，彻底消除白缝；
- `<svg shape-rendering="geometricPrecision">`，避免低 DPI 下路径取整产生锯齿/偏移。

### 21.3 验收（无头 Chrome，1680×1057 与 1280×800 各跑一遍）

| 断言 | 1680×1057 | 1280×800 |
|---|---|---|
| 覆盖切片（板块 10 + 个股 11） | 21 个 | 21 个 |
| 浮窗越界（任一边距 <8px） | **0 个** | **0 个** |
| 最小四周边距 | 150px | 68px |
| 悬停切片 bbox 位移 | **0 个**（dx/dy/dw 全 0） | **0 个** |
| 浮窗文本与悬停切片一致 | 21/21 | 21/21 |
| 重点切片 | 今世缘 `margins [1358,217,481,546]`；其他（4 个板块）`[1314,207,293,662]` | 今世缘 `[1040,135,224,546]`；其他 `[995,126,164,534]` |
| 5 倍放大目视 | 绿色切片鲜艳、其余 0.4 变淡；相邻边界连续**无白缝、无压盖** | — |

`Positions.vue` md5 仍为 `25dde2f9678c820e3ffe53cf58b15557`（未改动）；`npm run build` 通过。

## 22. 环图悬停「外半径微凸 + 灰片高对比」（2026-11-27）

### 22.1 实现

**① 悬停切片外半径 +5px（零重叠 / 零白缝）**

```js
const PIE_OUTER_R = 82;        // 常态外半径
const PIE_INNER_R = 48;        // 内半径恒定
const SLICE_POP_OUT = 5;       // 悬停外扩量

function sliceOuterRadius(item, type) {
  return PIE_OUTER_R + (isSliceActive(item, type) ? SLICE_POP_OUT : 0);
}
// 模板：:d="describeDonutArc(item.startAngle, item.endAngle, sliceOuterRadius(item, 'sector'), PIE_INNER_R)"
```

- **只改外半径**：圆心、内半径 48、起止角度完全不变 → 两条侧边仍落在同一条射线上，
  与邻片边界严格共线，既不重叠也不产生缝隙；
- 路径由 `d` 重算，不用 transform/scale（避免 bbox 中心缩放导致的错位与压盖）。

**② 灰色「其他」切片悬停配色**

```js
const OTHER_SLICE_COLOR = '#cbd5e1';        // 常态浅灰
const OTHER_SLICE_HOVER_COLOR = '#64748b';  // 悬停深石板灰

function sliceFill(item, type) {
  if (item.isOther && isSliceActive(item, type)) return OTHER_SLICE_HOVER_COLOR;
  return item.color;   // 悬停时 :fill 与 :stroke 同步，避免描边残留浅灰
}
```

- 删除 `.is-active { filter: brightness(1.06) }`（灰片提亮后接近白底，选中感反而更弱）；
- `.is-dimmed { opacity: 0.4 → 0.35 }`；`transition` 只保留 `opacity`；
- `.is-active { opacity: 1 }`：彩色片靠「原色 + 外凸 + 邻片压暗」表达选中。

**③ viewBox 余量核算**

`viewBox 0 0 220 220` + `<g translate(110,110)>`：常态外缘 82 → 余量 28 单位；
悬停外缘 87 → 余量 **23 单位**；190px 渲染下 = **19.9px**（要求 ≥8px）。
上下左右四边对称，凸出的 5px 不会被 SVG 画布裁平。

### 22.2 验收（无头 Chrome 1680×1057，21 个切片逐个悬停）

| 断言 | 结果 |
|---|---|
| 悬停切片 `opacity` | 全部 = **1** |
| 同图其余切片最大 `opacity` | **0.35**（无例外） |
| 凸出后切片包围盒距 SVG 四边最小值 | **19.9px**（≥8 ✅，无裁切） |
| 外半径实测增量 | bbox 宽/高增量 ≤ 5 单位（如「中药」+5/+5.6、「今世缘」+4.83/+3.96）；跨度 >90° 的切片因 bbox 同时受切点与端点约束，最大 7.1 单位，仍在画布内 |
| 灰色「其他（4 个板块）」悬停填充 | `rgb(100,116,139)` = **#64748b**，与邻片 0.35 淡化对比明显 |
| 彩色切片悬停填充 | 保持原色（如「今世缘」`rgb(34,197,94)`），无 brightness 提亮 |
| 5 倍放大目视 | 凸出边缘完整、侧边与邻片严丝合缝，**无白缝、无压盖** |

`Positions.vue` md5 `25dde2f9678c820e3ffe53cf58b15557`（未改动）；`npm run build` 通过。

## 23. 持仓改版正式上线 + 预览入口清理（2026-11-27）

### 23.1 替换与清理

| 操作 | 结果 |
|---|---|
| `PositionsPreview.vue` 覆盖 `Positions.vue` | 2279 行全量替换，两文件 md5 一致（`0eb959d65d03103d7c5326d60e7b2bcf`） |
| 删除 `PositionsPreview.vue` | 已移除，`components/` 下仅 `Positions.vue` |
| `App.vue` 还原 5 处临时代码 | import `PositionsPreview`、菜单项「持仓改版预览」、`menuTitleMap.positionsPreview`、模板分支、`onMounted` pathname 判断 + `watch` 里的 `history.replaceState`（同时移除只为该菜单引入的 `View` 图标） |
| `git diff stock-web/src/App.vue` | **空**（App.vue 与提交版本完全一致，无任何残留） |
| 全项目残留扫描 | `grep -E "PositionsPreview\|positions-preview\|positionsPreview" stock-web/`（排除 node_modules/dist）→ **0 命中** |

> §20 记录的临时路由 `/positions-preview` 与左侧菜单入口已随本次清理下线；改版效果全部并入正式「持仓股票」页。

### 23.2 验收（3017 临时端口 + 无头 Chrome，访问 `/`）

| 断言 | 结果 |
|---|---|
| 左侧菜单末尾 | `观察列表 / 分析报告 / 已清仓`（无「持仓改版预览」） |
| 分类表表头 | 所属板块 / 股票名称 / **持仓市值** / 仓位占比（%） |
| 主表 510300 | 成本价 `4.486`、现价 `3.959`（ETF 3 位）、市值 `15836.00`（2 位）、盈亏 `-2108.00`（绿） |
| 环心 | 总市值 / `18.41万` / `25 只` |
| 个股环图 | 11 块，末块 `其他（剩余 15 只） 31.89%` |
| 汇总行 | 持仓量 `-`；成本 `206281.19` / 市值 `184099.40` / 盈亏 `-22181.79` / `100.00%` |
| 控制台 | 无 error / 无未捕获异常 |
| `npm run build` | 通过（vue-tsc + vite，1.82s） |

改动文件：`stock-web/src/components/Positions.vue`（覆盖）、`PROGRESS.md`；`App.vue` 已回到原状。未执行 `git commit`。

## 24. 移除「修改时间」列的「已核」徽标（2026-11-28）

### 24.1 背景

「已核」不是后端字段，而是前端 `isToday(row.updatedAt)` 的纯界面判断（`new Date(iso)` 与浏览器本地「今天」比年月日），
粒度是自然日 —— 任何一次 PATCH / 新增改单刷新 `updated_at` 后当天都会亮起，午夜自动熄灭。
用户验收后确认不需要该提示，改回纯时间展示。

### 24.2 改动（`stock-web/src/components/Positions.vue`）

| 删除项 | 原位置 | 说明 |
|---|---|---|
| `<span v-if="isToday(scope.row.updatedAt)" class="updated-at-badge">已核</span>` | 模板 ~L1492 | 只删徽标；`updated-at-clock` 内联为一行，日期/时间仍分两行展示 |
| `function isToday(iso)` | ~L592-598 | 全文件唯一调用点已移除，函数一并删除（无死代码） |
| `.updated-at-badge { … }` | ~L2121-2130 | 样式块删除 |

**保持不变**：列定义 `prop="updatedAt" label="修改时间" sortable :sort-method="sortByUpdatedAt"`、
`formatUpdatedAt / formatUpdatedDate / formatUpdatedClock`、`.updated-at-cell / .updated-at-time / .updated-at-clock` 排版。

全文件 `isToday` / `updated-at-badge` / `已核` 引用数 = **0**。

### 24.3 验收（3017 临时端口 + 无头 Chrome）

| 断言 | 结果 |
|---|---|
| 页面 `.updated-at-badge` 节点数 | **0** |
| 510300 单元格文本 | `2026-11-28 01:25`（日期 + 时间仍在，无徽标） |
| 512690 单元格文本 | `2026-11-19 15:25` |
| 列排序 | 表头排序箭头仍在，点击后按时间升序重排（首行 002607 `2026-01-01 00:00`） |
| 行数 / 控制台异常 | 25 行 / 无 |
| `npm run build` | 通过（vue-tsc + vite，2.01s） |

未触及后端接口与数据库（`updated_at` 字段与写入逻辑完全不变，只是不再在前端展示徽标）。

## 25. 持仓副行「纯买价还原 + 三账分家」（隔离预览，2026-11-29）

### 25.1 只读摸底

| 项 | 结论 |
|---|---|
| 摊薄成本 | `positions.cost_price`（NUMERIC(14,4)）× `shares` = 摊薄成本额 |
| 已落袋 | `positions.realized_profit`（做T/卖出已实现）、`positions.dividend_amount`（累计分红） |
| 总盈亏 | `positions.profit_amount` = `market_value - 摊薄成本额` |
| 既有流水表 | `trade_history`（已清仓归档）、`grid_trade_records`（网格），**均不复用** → 新建 `position_cost_trades` |
| 四场景样本 | 场景1 ×21、场景2 `601888 中国中免`(分红340)、场景3 `512690`(-162.82)/`510300`(-182.27)、场景4 `600329 达仁堂`(卖出2526.51+分红1821) |

### 25.2 数据库

`migrate_cost_trades.py`（幂等）新建：

```sql
CREATE TABLE position_cost_trades (
  id BIGSERIAL PRIMARY KEY,
  code VARCHAR(16) NOT NULL,          -- ix_position_cost_trades_code
  trade_date DATE NOT NULL,
  direction VARCHAR(4) NOT NULL,      -- BUY / SELL
  price NUMERIC(14,4) NOT NULL,
  quantity INTEGER NOT NULL,
  fee NUMERIC(18,2) NOT NULL DEFAULT 0,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
-- 复合索引 (code, trade_date, id)
```

不记分红流水（分红仍用 `positions.dividend_amount`），**不修改 positions 表结构**。

### 25.3 核算口径（`app/services/pure_cost.py`）

| 场景 | 条件 | 纯买成本 | source |
|---|---|---|---|
| 1 | 卖出=0 且 分红=0 | 摊薄成本额 | formula（`showSubRow=false`） |
| 2 | 卖出=0 且 分红>0 | 摊薄成本额 + 分红 | formula |
| 3 | 卖出≠0 且 分红=0 | 摊薄成本额 + 卖出盈亏 | formula |
| 4 | 两者都有 + 有流水 | 移动平均价 × 当前股数 | trades |
| 4 | 两者都有 + 无流水 | 摊薄成本额 + 卖出盈亏（**除息兜底**） | pending（`isFallback=true`） |

移动平均：按 `(trade_date, id)` 升序，BUY 时 `avg = (avg*qty + price*q + fee) / (qty+q)`；SELL 只减股数不改均价，归零则重置。
另返回 `tradeBalanceQty` / `qtyMismatch` 供前端提示。

三账（非兜底态恒等式，实测 24/24 行通过）：

```
holdingPnl  = marketValue - pureCostAmount
holdingPnlPct = holdingPnl / pureCostAmount * 100
sellPnl     = totalPnl - dividendAmount - holdingPnl
=> dividendAmount + sellPnl + holdingPnl === totalPnl
```

兜底态不重复扣分红：`sellPnl = realizedPnl`，前端标「待补流水 / 暂未拆分」。

### 25.4 接口（全部新增，旧接口零改动）

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/portfolio/{code}/cost-trades` | 流水列表（日期升序）+ 实时 `pureCost` |
| POST | `/api/portfolio/{code}/cost-trades` | 新增单条 |
| PATCH | `/api/portfolio/{code}/cost-trades/{id}` | 编辑单条 |
| DELETE | `/api/portfolio/{code}/cost-trades/{id}` | 删除单条 |
| POST | `/api/portfolio/{code}/cost-trades/import` | 交割单批量导入；`?dry_run=true` 只解析预览 |

`GET /api/portfolio` 每行**新增只读 `pureCost` 对象**（`PositionOut.pure_cost`），原有 20 个字段一个未动；
旧 `Positions.vue` 不读该字段，行为与展示 100% 不变（实测 `pureTags=0`、副行仍是「↳ 实际持仓还原」）。

交割单解析（`app/services/cost_trade_import.py`）：自动识别表头（日期/业务名称/成交价/数量/手续费）、CSV/TSV/多空格分隔；
只留 BUY/SELL，分红、红利税、利息、转账等行计入 `skipped`。

### 25.5 前端（隔离预览，`Positions.vue` 零改动）

- 新文件 `PositionsCostPreview.vue`（复制原页）+ `CostTradesDrawer.vue`（流水抽屉，仅预览页引用）；
- `App.vue` 加临时路由 `/positions-cost-preview` + 左栏末尾「持仓纯买价预览」，**5 处改动均带 `[PURE-COST-PREVIEW]` 标记**，删标记行即可回滚；
- 副行改为：行业列 `↳ 纯买价还原` + 来源标签（公式推导灰蓝 / 流水核算绿 / 待补流水橙，后两者可点开抽屉）、
  成本价 `纯买 XX.XXX`（tooltip：不含分红和做T盈亏的纯买价基准 / 兜底态提示除息口径）、成本金额 `纯本 X,XXX.XX`、
  盈亏额两行（灰字分红/卖出非零项 + 粗体红绿「现卖价差」）、盈亏% `价差 ±XX.XX%`；
- 抽屉：顶部纯买均价 / 流水结余股数 / 当前持仓（不一致橙色告警）、单条增删改、交割单粘贴解析预览导入、保存后自动刷新主表；
- 列宽为容纳文案微调（行业 86 / 成本价 76 / 成本金额 96 / 盈亏额 150 / 盈亏% 74），仅预览页。

### 25.6 验收（1720×1300 无头 Chrome）

| 断言 | 结果 |
|---|---|
| `Positions.vue` MD5 | `c44ce02630b9dcdd9b064bd89d4c6e5b`（改动前后一致） |
| 正式页 `/` | 25 行 / 4 条副行，仍为「↳ 实际持仓还原 / 已落袋…当前获利」，`.pure-tag` 数量 **0** |
| 预览页场景1 | `000423` 等 21 只**无副行** |
| 预览页场景2 | `601888`：纯买 59.206 / 纯本 23,682.40 / 分红 340.00 / 现卖价差 -3,870.40 / 价差 -16.34% / 公式推导 |
| 预览页场景3 | `512690`：纯买 0.486 / 纯本 9,865.38 / 卖出 -162.82 / -10.08%；`510300`：卖出 -182.27 / -7.22% |
| 预览页场景4 | `600329`：待补流水（橙色可点）/ 纯买 27.653 / 纯本 5,530.51 / 暂未拆分 / +2,007.49 / +36.30% |
| 抽屉导入 | 粘贴 4 行交割单 → 解析 2 条、忽略 1 行（红利）→ 导入后面板变「流水核算 / 纯买 32.005 / 纯本 6,401.00 / 分红 1,821.00 \| 卖出 +1,576.00 / 现卖价差 +1,137.00」 |
| 三账恒等 | 非兜底 24 行全部 `分红+卖出+价差 == 总盈亏`（误差 0） |
| 删除流水 | 回退 pending，结余 0 与持仓 200 差 -200 → 橙色告警正确 |
| 测试数据清理 | `position_cost_trades` **0 行**、`positions` **25 行**（未变） |
| `npm run build` | 通过 |

回滚：删 `PositionsCostPreview.vue` / `CostTradesDrawer.vue` + `App.vue` 5 处 `[PURE-COST-PREVIEW]` 标记段；
后端表与接口为纯增量，可保留（不影响旧页）。

## 26. 纯买价预览：布局/交互打磨 + 交割单费用解析增强（2026-11-30）

### 26.1 副行（`PositionsCostPreview.vue`）

| 项 | 改动 |
|---|---|
| 数字格式 | 新增 `formatAmount2/formatSignedAmount2`（纯 `toFixed(2)`），**去掉千分位**，与主行 `formatMoney2Cell` 完全一致（`5530.51` / `+2007.49`） |
| 盈亏% 对齐 | 复核 `getComputedStyle` → `text-align: right`、主副行右边界同为 1348px；列宽 74 → **88px** 消除内容溢出造成的视觉左偏 |
| 盈亏额防换行 | `min-width` 150 → **160px**；`.subrow-line` 已 `white-space: nowrap`，实测 `分红 1821.00 \| 卖出 +1577.70` 单行不折 |
| 兜底态前缀 | `source==='pending'`（= `isFallback`）时显示 **`除息` / `除息本`**，tooltip 同步改为「除息口径成本额…」；`formula`/`trades` 仍为 `纯买` / `纯本` |

### 26.2 抽屉（`CostTradesDrawer.vue`）

| 项 | 改动 |
|---|---|
| 输入截断 | 宽度 600 → **640px**；价格/股数/手续费三个 `el-input-number` 全部 `:controls="false"` + `placeholder`，宽度 104/104/90，实测 `1234.567`、`123456`、`12345.67` 均 `scrollWidth === clientWidth`（无截断） |
| 按钮文案 | 未解析时显示 **「确认导入」**（禁用），`preview.length > 0` 才显示 `导入 N 条`，消除「导入 条」空文案 |
| 汇总标签 | 兜底态显示 **「除息兜底均价」**，有流水时显示「纯买均价」 |
| 清空流水 | 明细表上方新增「清空流水」（`v-if="trades.length"`），确认后逐条调既有 DELETE 接口（**未新增后端接口**），完成后自动刷新并回退兜底态 |

### 26.3 交割单解析（`app/services/cost_trade_import.py`）

- 费用列从「单列手续费」升级为**多列求和**：`手续费 / 佣金 / 印花税 / 过户费 / 其他费 / 交易费用 / 规费 / 费用` 命中即累加；
- 「佣金」与「净佣金」同时存在时只取佣金，避免重复计入；
- 实测：`佣金5.00 + 印花税0 + 过户费0.40 → fee 5.40`；`佣金5.00 + 印花税2.80 + 过户费0.40 → 8.20`；单列「手续费 5.00」回归正常；佣金+净佣金 → 仍为 5.00。

### 26.4 验收（1720×1300 无头 Chrome）

| 断言 | 结果 |
|---|---|
| `Positions.vue` MD5 | `c44ce02630b9dcdd9b064bd89d4c6e5b`（未变） |
| 副行（兜底） | `↳ 纯买价还原 / 待补流水`、`除息 27.653`、`除息本 5530.51`、`暂未拆分 + 现卖价差 +2007.49`、`价差 +36.30%`（right）、无私毫千分位 |
| 副行（有流水） | `纯买 32.014`、`纯本 6402.70`、`分红 1821.00 \| 卖出 +1577.70` 单行不折、`价差 +17.73%` |
| 抽屉 | 宽 640；3 个输入框步进按钮数 **0**、无截断；标签「除息兜底均价 ↔ 纯买均价」随状态切换 |
| 导入按钮 | 未解析 `确认导入(禁用)` → 解析后 `导入 2 条` |
| 清空流水 | 有流水时可见，确认后 2 → 0 条、按钮消失、标签回「除息兜底均价」 |
| 测试数据 | `position_cost_trades` 0 行、`positions` 25 行（未变） |
| `npm run build` | 通过（1.58s） |

## 27. 纯买价正式转正 + 预览痕迹清理（2026-11-30）

### 27.1 转正与清理

| 操作 | 结果 |
|---|---|
| `PositionsCostPreview.vue` 覆盖 `Positions.vue` | 全量替换（含「买卖流水抽屉」引用），并顺手清掉两处「预览专用」过时注释 |
| 删除 `PositionsCostPreview.vue` | 已移除，`components/` 下仅 `Positions.vue` |
| 保留 `CostTradesDrawer.vue` | 正式页 `<CostTradesDrawer v-model="costDrawer.visible" …>` 正常引用 |
| 保留后端 | `position_cost_trades` 表、`pure_cost.py`、`cost_trade_import.py`、5 个流水接口、`GET /api/portfolio` 的 `pureCost` 全部保留，**未改表结构与已上线接口** |
| `App.vue` 清理 | 移除 `[PURE-COST-PREVIEW]` 全部 5 处 + `PriceTag` 图标 + 组件 import + `/positions-cost-preview` 的 pathname 判断与 `history.replaceState` |
| `git diff stock-web/src/App.vue` | **0 行**（与 HEAD 完全一致） |
| 全项目残留扫描 | `PositionsCostPreview｜positions-cost-preview｜positionsCostPreview｜PURE-COST-PREVIEW` → **0 命中**（stock-web + stock-service，排除 node_modules/dist） |

### 27.2 冒烟（3017 临时端口 + 无头 Chrome，访问 `/`）

| 断言 | 结果 |
|---|---|
| 左栏末尾 | 观察列表 / 分析报告 / 已清仓（**无「持仓纯买价预览」**） |
| 主表 / 副行数量 | 25 行 / **4 条副行**（场景 1 无副行） |
| 达仁堂 600329 | `↳ 纯买价还原 / 待补流水`、`除息 27.653`、`除息本 5530.51`、`暂未拆分 / 现卖价差 +2007.49` |
| 酒ETF 512690 | `公式推导`、`纯买 0.486`、`纯本 9865.38`、`卖出 -162.82 / 现卖价差 -994.28` |
| 沪深300ETF 510300 | `公式推导`、`纯买 4.486`、`纯本 15700.73`、`卖出 -182.27 / -1133.73` |
| 中国中免 601888 | `公式推导`、`纯买 59.206`、`分红 340.00 / -3870.40` |
| 东阿阿胶 000423 | 无副行（场景 1） |
| 点击「待补流水」 | 抽屉打开：`买卖流水 · 达仁堂`、宽 **640px**、标签「除息兜底均价」 |
| 控制台 | 无 error / 无未捕获异常 |
| `npm run build` | 通过（1.18s） |
| 数据 | `position_cost_trades` 0 行、`positions` 25 行（未变） |

改动文件：`stock-web/src/components/Positions.vue`（覆盖）、`PROGRESS.md`；新增 `CostTradesDrawer.vue` 与后端 3 个新文件、4 个后端文件改动均保留。`App.vue` 已回到原状。

## 28. 持仓弹窗文案与交互对齐纯买价口径（2026-11-30）

### 28.1 改动（仅 `Positions.vue`，未动后端接口与数据库）

| 项 | 改动 |
|---|---|
| 过期说明 | `.actual-hint` 改为：「填同花顺的「实现盈亏 / 分红收益」（默认 0）。仅一项非 0 时自动按公式推导纯买价；两项均非 0 时需在主表「买卖流水」中补录核算（未录前按除息口径兜底）。」 |
| 场景 4 提醒 | 新增计算属性 `editScenario4 = realizedProfit !== 0 && dividendAmount > 0`，命中时在弹窗内显示橙色 `.scenario4-warn`：「当前为场景 4（既卖出又分红），若修改了持仓数量或成本，保存后请记得在「买卖流水」中同步补录交易。」 |
| 分红试算 | 核查 `applyDividendCost()`：**只回填 `costPrice`，不动 `dividendAmount`**（除息试算与分红台账是两套口径）。按新模型若两者同时生效会二次低估纯买价 → 保留按钮但在其下加 `.dividend-note`：「试算只改「成本价」，不会自动累加「分红收益」；若成本价已直接抄录同花顺除权后数值，请勿重复试算。」 |
| 字段文案 | 标签「做T实现盈亏」→「**卖出/做T盈亏**」（仅展示层，字段仍是 `realizedProfit`） |
| 数字框 | 成本价 / 持仓数量 / 卖出·做T盈亏 / 分红收益 四个 `el-input-number` 统一 `:controls="false"`（去掉步进按钮，移除 `controls-position`）；「新增股票」弹窗的成本价/持仓数量同步处理，保持两处风格一致 |

### 28.2 验收（3017 临时端口 + 无头 Chrome）

| 断言 | 600329（场景 4） | 000423（场景 1） |
|---|---|---|
| 标签文案 | 卖出/做T盈亏 ✅ | 卖出/做T盈亏 ✅ |
| 新说明文案 | 完整显示 ✅ | 完整显示 ✅ |
| 橙色场景 4 提醒 | **显示** ✅ | 不显示 ✅ |
| 分红试算口径小字 | 显示 ✅ | 显示 ✅ |
| 四个数字框步进按钮数 | 0 / 0 / 0 / 0 ✅ | 同左 |
| 弹窗宽度 / 控制台 | 420px / 无报错 | 420px / 无报错 |

`npm run build` 通过（1.36s）；未执行 `git commit`。

## 29. 弹窗口径闭环 + 副行流水告警 + 全仓纯买水位（2026-11-30）

> 仅改 `stock-web/src/components/Positions.vue`，后端与数据库零改动。

### 29.1 修改/新增持仓弹窗

| 项 | 改动 |
|---|---|
| 标签 | 「做T实现盈亏」→「**卖出/做T盈亏**」（字段仍 `realizedProfit`） |
| 数字框 | 成本价 / 持仓数量 / 卖出·做T盈亏 / 分红收益 四个 `el-input-number` 全部 `:controls="false"`（新增弹窗同步） |
| 说明文案 | 改为「填同花顺的「实现盈亏 / 分红收益」（默认 0）。仅一项非 0 时自动按公式推导纯买价；两项均非 0 时需通过「买卖流水」核算（未录前按除息口径兜底）。」 |
| 场景 4 联动 | 橙色紧凑条：`当前为场景 4（既卖出又分红），改动股数或成本后请同步补录买卖流水` + 右侧 `管理买卖流水 →`（点击关闭弹窗并打开该股抽屉）；保存时若场景 4 且股数变化，成功后追加 `ElMessage.warning('持仓数量已变更，请到「买卖流水」补录最新交易，否则纯买价仍按旧流水核算')` |
| 移除除权试算 | 删除「🎁 按最新分红除权试算」按钮、`doDividendPreview/applyDividendCost`、`dividendLoading/Preview/Error` 及 `.dividend-*` 全部样式（避免与同花顺已除权成本二次扣减）；全文件残留引用 = 0 |

### 29.2 副行「流水股数不一致」告警

`buildActualSubRowCells` 中新增（仅 `source==='trades' && qtyMismatch`）：

```js
diff = tradeBalanceQty - row.quantity
diff < 0 → 流水少记 |diff| 股 ；diff > 0 → 流水多记 diff 股
title: 流水结余 N 股 ≠ 当前持仓 M 股，点击补录最新买卖记录
```

橙色徽章置于「流水核算」标签下一行（行业列 86 → 96px），点击打开 `CostTradesDrawer`。

### 29.3 表底「全仓纯买真实水位」

主表正下方新增 `.pure-watermark`（同宽 1468px、浅灰蓝、圆角贴底）：

- `totalPureCost`：有副行取 `pureCost.pureCostAmount`，否则取主行 `totalCost`
- `totalHoldingPnl = totalMarketValue - totalPureCost`，百分比同理
- **pendingCount = 0**：`累计分红` + `历史卖出`，其中 `sumSellPnl = totalMainPnl - sumDividend - totalHoldingPnl`（反推消尾差）
- **pendingCount > 0**：`已落袋合计 = totalMainPnl - totalHoldingPnl` + 橙色 `含 N 只待补流水（按除息兜底）`（tooltip：补录完成后自动精确拆分分红与卖出）

### 29.4 验收（1720×1300 无头 Chrome）

| 断言 | 结果 |
|---|---|
| 弹窗 | 4 个数字框步进按钮 **0/0/0/0**；标签「卖出/做T盈亏」；新说明文案；除权试算按钮 **已消失** |
| 场景 4 提醒 | 显示紧凑橙条 + `管理买卖流水 →`；点击后弹窗关闭、抽屉打开（`买卖流水 · 达仁堂`） |
| 保存提醒 | 拦截 PATCH 模拟股数 200→201：`修改成功` + **warning「持仓数量已变更…」**；真实库中数量仍 200（未写库） |
| 汇总条（真实态） | `真实纯买总本 207546.83 / 当前总市值 184567.20 / 全仓现卖价差 -22979.63 (-11.07%) / 累计分红 2161.00 / 历史卖出 +1325.64`；2161.00 + 1325.64 - 22979.63 = **-19492.99** = 主表 footer 总盈亏 ✅ |
| 汇总条（兜底态） | 用 CDP 拦截 `/api/portfolio` 注入 pending 只读副本（未写库）：显示 `已落袋合计 +2521.42` + `含 1 只待补流水（按除息兜底）`，解除拦截后自动恢复真实数据 |
| 不一致徽章 | 临时插入 SELL 100（结余 100 vs 持仓 200）→ 行业列 `↳ 纯买价还原 / 流水核算 / 流水少记 100 股`，title 正确，点击打开抽屉；**随后按 id 精确删除该测试流水**，库中恢复 6 条真实流水（结余 200 = 持仓 200，mismatch=false） |
| `npm run build` | 通过（1.49s） |

> 注：达仁堂当前已有 6 条真实买卖流水（2024-08-15 ~ 2026-11-12，结余 200 股 = 持仓），故汇总条走「累计分红 / 历史卖出」分支；兜底分支通过只读拦截验证。

## 30. 职责拆分：修改持仓 ⇄ 真实收益核算（隔离预览，2026-11-30）

### 30.1 后端最小兼容调整（`app/services/pure_cost.py`）

判定优先级改为**流水优先**：

```python
if trade_list:                        # 有 position_cost_trades 记录 → 最高优先级
    avg, trade_balance = moving_average(trade_list)
    source, pure_amount, show_sub_row = "trades", avg * qty, True
elif scenario == 1: …                 # 无流水才回落到原四分类
```

- 只要流水 > 0，无论 `realized_profit` / `dividend_amount` 是否为 0，一律 `source='trades'`、`showSubRow=True`；
- `sellPnl = totalPnl - dividendAmount - holdingPnl` 闭环三账（非兜底态）；
- 流水清空（0 条）→ 自动回退四分类（实测 000423：加流水变 trades/8000，清空后回 formula/8907.20）。

`PATCH /api/portfolio/{code}` 核查结论：`model_dump(exclude_unset=True)` + 逐字段 `if data.get(field) is not None`，
**只传 `dividendAmount` 或 `realizedProfit` 时其它字段原样保留**；显式传 0 才清零，传 `'-'`/空视为未修改。

### 30.2 前端隔离预览（原 `Positions.vue` / `CostTradesDrawer.vue` 零改动）

| 文件 | 说明 |
|---|---|
| `PositionsAccountingPreview.vue` | 由 `Positions.vue` 复制改造 |
| `RealProfitDrawer.vue` | 由 `CostTradesDrawer.vue` 复制升级 |
| `App.vue` | 临时路由 `/positions-accounting-preview` + 左栏「持仓核算预览」，**5 处统一 `[ACCOUNTING-PREVIEW]` 标记** |

**预览页改造**

- 操作列三按钮 `修改 / 核算 / 删除`（`min-width` 78→112，实测同一 y 值单行不折，单元格 135px）；
  「核算」`title="真实收益核算（分红 / 买卖流水）"`，与副行来源/告警徽章共用 `openCostDrawer(row)`；
- 弹窗瘦身：只保留 股票代码/名称、板块、成本价、持仓数量、平均pe、eps、eps(3年)；
  删除「卖出/做T盈亏」「分红收益」两项 + 四分类说明 + 场景 4 橙条 + `editScenario4`/`openCostTradesFromDialog`；
  PATCH 请求体不再携带这两个字段（避免弹窗隐藏后被 0 覆盖）；
- 保存提醒：`row.pureCost.source === 'trades'` 且持仓数量变化 → `ElMessage.warning('持仓数量已变更，请点「核算」补录最新买卖流水…')`。

**RealProfitDrawer 升级**

- 标题 `真实收益核算 · {name}`；
- 顶部卡片保留 纯买均价/流水结余/当前持仓，下方新增三账条 `累计分红 / 历史卖出 / 现卖价差(±%)`，兜底态加橙标；
- 中间「同花顺汇总口径」两个无步进数字框：
  * 累计分红收益：常驻可编辑，`blur`/`Enter` 且值变化才 `PATCH`，成功后 2 秒淡出绿色「已保存」，并 `reload()` + `emit('updated')` 刷新抽屉与主表；
  * 卖出/做T盈亏：`trades.length === 0` 可编辑（灰字提示「无流水时填同花顺实现盈亏，按公式推导纯买价」）；
    有流水时 `disabled` 且直接显示 `pureCost.sellPnl`（灰字「已由下方 N 条买卖流水自动核算，无需手填」）；
- 流水增删改、清空、交割单批量导入逻辑原样保留。

### 30.3 验收（1720×1300 无头 Chrome）

| 断言 | 结果 |
|---|---|
| `Positions.vue` MD5 | `74643906d72478f121969a05a99b06b7`（全程未变） |
| `CostTradesDrawer.vue` MD5 | `21881265941a9402df8006a0d2c4619d`（全程未变） |
| `/positions-accounting-preview` | 标题「持仓核算预览」，菜单末尾出现，URL 同步 |
| 操作列 | `修改/核算/删除` 三个按钮同一行（y 均为 735），单元格 135px 无挤压 |
| 修改弹窗 | 仅 8 个字段，无分红/做T/说明/橙条；数字框无步进按钮 |
| 达仁堂核算抽屉 | 标题 `真实收益核算 · 达仁堂`；三账 `累计分红 1821.00 / 历史卖出 +1670.73 / 现卖价差 +1042.27 (+16.05%)`；分红框可编辑 1821.00，卖出框 **disabled** 显示 1670.73；提示「已由下方 6 条买卖流水自动核算，无需手填」 |
| 中国中免抽屉 | 无流水：两框均可编辑（340.00 / 0.00），提示「无流水时填同花顺实现盈亏，按公式推导纯买价」 |
| 自动保存 | CDP 拦截 PATCH 模拟改分红 340→500：PATCH **1 次**、200ms 出现 `已保存`、1s 仍显示、2s 后消失；真实库未被修改（仍 340.00） |
| 数据完整性 | `position_cost_trades` 6 行（全部 600329 真实流水），`positions` 25 行；无测试脏数据 |
| `npm run build` | 通过（1.42s） |

> 回滚：删 `PositionsAccountingPreview.vue` / `RealProfitDrawer.vue` + `App.vue` 5 处 `[ACCOUNTING-PREVIEW]` 段；
> 后端 `pure_cost.py` 的「流水优先」为向后兼容增强（无流水时行为与之前完全一致）。

## 31. 职责拆分正式转正 + 抽屉状态文案修正（2026-11-30）

> 本轮完整链路：**修改持仓 ⇄ 真实收益核算** 职责拆分 → 后端流水优先 → 抽屉自动保存 → 文案修正 → 正式覆盖。

### 31.1 后端「流水优先」（承接 §30，本轮未再改动）

`app/services/pure_cost.py`：`if trade_list:` 置于四分类之前 —— 只要有流水就 `source='trades'`、`showSubRow=True`，
`pureCostPrice/Amount` 走移动平均，`sellPnl = totalPnl - dividend - holdingPnl` 闭环；流水清空自动回落四分类。
`PATCH /api/portfolio/{code}` 支持只传 `dividendAmount` / `realizedProfit` 的局部更新（`exclude_unset` + 逐字段判空）。

### 31.2 抽屉顶部状态文案修正（`RealProfitDrawer.vue`）

原先「无流水 ⇒ 除息兜底」一刀切，导致酒ETF（场景 3）/ 中国中免（场景 2）文案失真。改为四态：

| 条件 | 均价标签 | 状态文案 | 样式 |
|---|---|---|---|
| `source === 'trades'` 且股数一致 | 纯买均价 | 流水与持仓股数一致，按移动平均核算 | 绿 `.ct-ok` |
| `source === 'trades'` 且 `qtyMismatch` | 纯买均价 | 流水结余与当前持仓不一致（差 N 股），请核对是否漏录 | 橙 `.ct-warn` |
| `source === 'pending'` | **除息兜底均价** | 尚未录入流水，当前为「除息口径」兜底 | 灰 |
| `source === 'formula'` 且 `scenario !== 1` | 纯买均价 | 当前按同花顺汇总公式精准推导，无需录入流水 | 灰 |
| `scenario === 1`（纯持仓） | 纯买均价 | 当前为纯持仓，暂无分红或卖出记录 | 灰 |

实现：`priceLabel` + `statusInfo`（computed），模板按 `statusInfo.kind` 渲染 `ct-ok / ct-warn / ct-muted`。

### 31.3 正式转正与清理

| 操作 | 结果 |
|---|---|
| `PositionsAccountingPreview.vue` 覆盖 `Positions.vue` | 全量替换（md5 `09243838bb0919d879b86e817ea784a7`），无「预览专用」残留注释 |
| 删除临时文件 | `PositionsAccountingPreview.vue`、`CostTradesDrawer.vue`（已被 `RealProfitDrawer.vue` 取代） |
| `App.vue` 清理 | 5 处 `[ACCOUNTING-PREVIEW]` + `Money` 图标 + 组件 import + pathname 判断 + history 同步全部移除 |
| `git diff stock-web/src/App.vue` | **0 行** |
| 残留扫描 | `PositionsAccountingPreview｜positions-accounting-preview｜ACCOUNTING-PREVIEW｜CostTradesDrawer` → **0 命中** |

### 31.4 冒烟验收（1720×1300 无头 Chrome，正式页 `/`）

| 断言 | 结果 |
|---|---|
| 左栏 | 观察列表 / 分析报告 / 已清仓（无「持仓核算预览」） |
| 操作列 | `修改 / 核算 / 删除` 同一行（y 全部 352，单行不折） |
| 修改弹窗 | 仅 8 个字段（代码/名称/板块/成本价/持仓数量/平均pe/eps/eps3年），无分红/做T/说明/橙条 |
| 达仁堂（6 条流水） | `真实收益核算 · 达仁堂`；纯买均价 32.479；**流水与持仓股数一致，按移动平均核算**；分红 1821.00 可编辑，卖出 **1670.73 只读** |
| 酒ETF（场景 3） | 纯买均价；**当前按同花顺汇总公式精准推导，无需录入流水**；两框均可编辑（0.00 / -162.82） |
| 中国中免（场景 2） | 同上公式推导文案；分红 340.00、卖出 0.00 均可编辑 |
| 东阿阿胶（场景 1） | 纯买均价；**当前为纯持仓，暂无分红或卖出记录** |
| pending 兜底态（前端状态注入，未写库） | **除息兜底均价** + 「尚未录入流水，当前为『除息口径』兜底」+ 三账条橙标 |
| 数据完整性 | `positions` 25 行；`position_cost_trades` 6 行且全部为 600329 真实流水；无脏数据 |
| 控制台 | 0 报错 |
| `npm run build` | 通过（1.33s） |

**最终文件集**：`Positions.vue`（改）、`RealProfitDrawer.vue`（新增）、后端 4 改 3 新增、`PROGRESS.md`、`.workbuddy/memory`；`App.vue` 已回到原状。

## 32. 修复：改持仓后副行消失（PATCH 未回传 pureCost）（2026-12-01）

### 32.1 根因定位（三处逐一排查）

| 排查项 | 结论 |
|---|---|
| 库字段是否被误清零 | **否**。510300 当前 `realized_profit = -328.54`、`dividend_amount = 0`、`shares=3000`、`cost_price=4.5960`，数据完好 |
| 前端 payload 是否带已落袋字段 | **否**。`confirmEdit` 只提交 `sector / costPrice / quantity / avgPe / eps / eps3y`，不含 `realizedProfit`、`dividendAmount` |
| PATCH 是否返回 pureCost | **是这里的问题**。`patch_position` 只 `return _position_to_out(position, total)`，**未组装 `pure_cost`** |

**失效链路**：前端 `tableData[idx] = saved` 用响应体整行替换 → `saved.pureCost === undefined`
→ `hasActualAdjustment(row)` 为 false → `syncActualSubRows` 主动 `current.remove()` 删掉副行；
表底水位条也随之少算该行（回落成主行 `totalCost`）。

### 32.2 修复

**后端** `app/api/v1/endpoints/portfolio.py::patch_position`

```python
out = _position_to_out(position, total)
trades = await _cost_trades_of(db, pure)      # 该股流水（按 trade_date, id 升序）
out.pure_cost = build_pure_cost(position, trades)   # 与 GET /api/portfolio 完全同构
return out
```

`exclude_unset` 逐字段判空逻辑未改动：只传 `avgPe` 时 `realized_profit/dividend_amount` 原样保留（实测 -162.82 / 0 不变）。

**前端** `Positions.vue::confirmEdit`

```js
tableData.value[idx] = saved;
if (!saved?.pureCost) await loadTableDataFromFile();   // 兜底：老接口/异常场景重拉列表
refreshDerivedFields(false);
scheduleActualSubRows();                               // 立即重建副行（表底水位为 computed，随 tableData 自动刷新）
```

### 32.3 回归验收（无头 Chrome，真实「修改 → 保存」不刷新页面）

| 时点 | 副行 | 纯买 / 纯本 / 价差 | 表底水位 |
|---|---|---|---|
| 修改前 | 4 条副行 | `纯买 4.487 / 纯本 13459.46 / -973.46` | `真实纯买总本 201804.16 / 价差 -23343.96` |
| 成本价 4.596 → 4.600 保存后 | **仍 4 条**（未消失） | `纯买 4.490 / 纯本 13471.46 / -985.46`（按新成本重算） | `201816.16 / -23355.96`（+12.00 = 0.004×3000） |
| 还原 4.600 → 4.596 保存后 | 仍 4 条 | 回到 `4.487 / 13459.46 / -973.46` | 回到 `201804.16 / -23343.96` |

- 两次保存期间 **未刷新页面**，副行全程连续显示；
- 库内 `realized_profit` 全程 `-328.54`、`dividend_amount` 全程 `0`（毫发无损）；
- 测试后 `shares=3000 / cost_price=4.5960` 已还原，验证时被刷新的 `updated_at` 也已按原值
  （`2026-12-01 02:40:09.731688 +08`）回写；
- 控制台 0 报错；`npm run build` 通过（1.51s）。

> 注：同轮验证 `PATCH` 时临时改过 512690 的 `avgPe`（`"-"` → `-1` → `"-"`），已还原为 `extra.avg_pe = null`，
> 其 `updated_at` 也回写到原值 `2026-11-19 15:25:42.086400 +08`。

## 33. 空仓（持仓 0）固定沉底保留（2026-12-01）

### 33.1 后端兜底（`app/services/pure_cost.py`）

```python
if qty <= 0:
    pure_amount = 0.0
    show_sub_row = False   # 空仓不生成纯买价副行，也避免除零
```

### 33.2 前端两级排序（`Positions.vue`）

- 新增 `sortState` + `displayData`（computed）：`quantity > 0` 为组 0、`<= 0` 为组 1，
  **组 1 永远排在最后**；组内按当前列 `ascending / descending` 排序，无排序时保持原顺序。
- `sortValueOf()` 统一取值：`updatedAt` 转时间戳、`code/name/sector` 走 `localeCompare('zh-CN')`、其余按数值（自动剥离 `%`）。
- 表格 `:data="displayData"` + `@sort-change="handleSortChange"`；9 个可排序列全部改为 `sortable="custom"`
  （成本价/持仓量/现价/成本金额/市值/盈亏额/盈亏%/仓位%/修改时间），移除旧 `:sort-method`。
- `tableData` 仍是唯一数据源（保存/统计口径不变），`displayData` 仅用于渲染；`scheduleActualSubRows()` 在保存/新增/排序后均会触发，
  副行按「代码回查」机制贴合父行。

### 33.3 空仓视觉与展示规则

| 项 | 实现 |
|---|---|
| 行样式 | `tableRowClassName` 对 `quantity <= 0` 加 `.is-empty-position`（浅灰底 + `.cell{opacity:.65}`，hover 提亮到 1）；空仓行不再叠加 `risk-row` 黄底 |
| 分区线 | `firstEmptyIndex` 定位第一条空仓行，仅它加 `.is-first-empty-position`（`border-top: 2px dashed #dcdfe6`） |
| 名称 | 名称右侧追加 `.empty-position-tag`「空仓」小标签（10px 灰底圆角，不挤压列宽） |
| 数值列 | `isEmptyRow()` 统一短路：成本价/成本金额/市值/盈亏额/盈亏%/仓位% → `--`（无红绿）；持仓量 0、现价、5日主力、修改时间、操作正常展示 |

### 33.4 副行与汇总防污染

- `hasActualAdjustment = quantity > 0 && pureCost.showSubRow` → 空仓绝不渲染副行；
- `getSummaries` 先 `filter(quantity > 0)` 再合计（成本/市值/盈亏/盈亏%）；
- 表底 `pureCostSummary` 对 `quantity <= 0` 直接 `return`（不计入 `totalPureCost / totalMarketValue / pendingCount / 已落袋`）。

### 33.5 清仓账目重置（`confirmEdit`）

`原持仓 > 0 && 新持仓 === 0` 且（分红≠0 或 卖出≠0 或 `pureCost.source === 'trades'`）时弹
`ElMessageBox.confirm`（标题「清仓账目重置」，按钮「同步清空」/「仅改股数为 0」）：

- **同步清空**：PATCH 额外带 `dividendAmount: 0, realizedProfit: 0`，成功后逐条 `DELETE` 该股 `cost-trades`，再重拉列表；
- **仅改股数为 0**：payload 仅含原字段，流水与已落袋原样保留；
- 两者皆 0 且无流水 → 静默保存；清仓场景不再重复弹「请补录流水」warning。

### 33.6 验收（1720×1300 无头 Chrome）

| 断言 | 结果 |
|---|---|
| 空仓行 | `000538`、`000651` 位于末尾；`.is-empty-position` 灰显；仅首条带虚线（`2px dashed rgb(220,223,230)`）；「空仓」标签；成本/成本额/市值/盈亏/盈亏%/仓位 全部 `--`；持仓量 0、现价 40.00/54.00、5日主力正常 |
| 排序 | 点击 盈亏% / 仓位% / 修改时间 各升+降共 6 次：空仓组始终在末尾（修改时间升序时组内互换 000651→000538，仍在底）；4 条副行始终贴附 600329/512690/510300/601888 |
| 汇总 | 主表汇总 `193783.29 / 172434.20 / -21349.09 / -11.02%`；水位条 `197123.66 / 172434.20 / -24689.46`，且 `2161.00 + 1179.37 - 24689.46 = -21349.09` 与主表总盈亏一致 |
| 污染隔离 | CDP 仅改前端状态：给空仓行注入 `totalCost 1000 / marketValue 500 / profitAmount -500 / dividend 300` → 汇总与水位 **数值不变**；刷新后自动还原 |
| 清仓分支 A（同步清空） | 弹窗标题/文案/按钮正确；PATCH body `{…,"quantity":0,"dividendAmount":0,"realizedProfit":0}`；DELETE **6 次**（清空流水）；提示「已同步清空…」 |
| 清仓分支 B（仅改股数为 0） | PATCH body **不含** `dividendAmount/realizedProfit`；DELETE **0 次**；仅「修改成功」 |
| 数据完整性 | `positions` 25 行；`position_cost_trades` 6 行（600329）；控制台 0 报错 |
| `npm run build` | 通过（1.67s） |

### 33.7 ⚠️ 事故与还原记录（务必知悉）

首次执行清仓分支验证时，脚本**漏调 `Fetch.enable`**，导致「同步清空」分支的真实请求打到了数据库：

- 影响：`600329` 被写成 `shares=0`、`realized_profit=0`、`dividend_amount=0`，且 6 条 `position_cost_trades` 被删除（`positions` 行数仍 25，未丢行）。
- 还原：按事故前精确值回写 `shares=200 / market_value=7540.00 / profit_amount=4536.00 / profit_ratio=151.0000 /
  realized_profit=2526.51 / dividend_amount=1821.00 / updated_at=2026-11-19 01:39:42.360715+08`，
  并以原 id（13–18）重建 6 条流水、重置序列，最后用 `recalc_position_ratios()` 重算全表仓位占比。
- 复核：`pureCost` 恢复为 `source=trades / 结余 200 / 均价 32.4786 / 卖出 1670.73`，三账 `1821+1670.73+1042.27=4536.00` 与总盈亏一致；
  页面副行恢复 4 条并正确贴附。
- 后续所有 CDP 验证均在**确认拦截生效**后执行，未再写库。

## 34. 副行排版收紧 + 流水倒序展示（2026-12-02）

> 纯前端两处调整，后端 / 数据库零改动；本轮全部为只读验证。

### 34.1 盈亏额列收窄 + 副行合并借宽（`Positions.vue`）

| 项 | 改动 |
|---|---|
| 列宽 | 「盈亏额」由 `min-width="160"` → **`width="120"`**；`min-width` 会被 el-table 按比例撑开（实测 147px），固定 `width` 才锁在 120px，多余宽度让给 flex 列 |
| 副行合并 | 「市值」空单元格与「盈亏额」合并为 **`colspan="2"`** 单格：上行「分红/卖出」向左借用市值列空间不折行，下行「现卖价差」右对齐落在主行总盈亏正下方 |
| 列数校验 | 副行 td 数 **14**，`Σcolspan = 15` = 主表列数 15，右侧盈亏%/仓位%/5日主力/修改时间/操作 的 `td.left` 与表头 `th.left` **逐一相等**（598/840/…/1564） |
| 内边距 | 副行 `td` padding `1px 0` → **`7px 12px`**（与 Element Plus `.cell` 的 12px 对齐），`line-height` 1.25 → **1.4** |
| 两行行距 | 新增 `.subrow-line + .subrow-line { margin-top: 3px }` |
| 对齐 | `.actual-sub-row td.c-right` 补 `white-space: nowrap`；数值格（成本价/成本金额/市值+盈亏额/盈亏%）统一右对齐 |

### 34.2 流水倒序展示（`RealProfitDrawer.vue`）

```js
const sortedTrades = computed(() => [...trades.value].sort((a, b) => {
  const da = String(a?.tradeDate ?? ''), db = String(b?.tradeDate ?? '');
  return da !== db ? (da < db ? 1 : -1) : (Number(b?.id) || 0) - (Number(a?.id) || 0);
}));
// <el-table :data="sortedTrades">
```

- 仅影响展示数组，`reload()` 拿到的 `trades` 与后端 `pure_cost.py` 的正序移动平均完全解耦；
- 「编辑」「删除」均以 `row` 对象 / `row.id` 定位（`editRow(row)` 写 `editingId = row.id`、`removeRow(row)` 用 `row.id` 拼 DELETE），不依赖展示下标。

### 34.3 验收（1720×1300 无头 Chrome，只读）

| 断言 | 结果 |
|---|---|
| 盈亏额列宽 | **120px**（表 1468px，`scrollWidth == clientWidth`，无横向溢出） |
| 相邻列 | 市值 102px、成本金额 122px，视觉协调 |
| 副行结构 | td 14 / colspan 合计 15；合并格 `text-align:right`、`padding:7px 12px`；右边界 1184 = 盈亏额表头右边界 |
| 右侧列对齐 | 成本价/成本金额/盈亏%/仓位%/5日主力/修改时间/操作 的 td 与 th 左边界完全一致 |
| 行高 / 行距 | 主行+副行 55px 内两行文字，`line-height 16.8px` + 3px 间距，不贴边 |
| 抽屉流水 | `2026-11-12 → 2026-06-08 → 2026-05-28 → 2025-04-07 → 2024-09-03 → 2024-08-15`（日期倒序，同日 id 倒序） |
| 抽屉三账 | `累计分红 1821.00 / 历史卖出 +1670.73 / 现卖价差 +1044.27 (+16.08%)` 与调整前一致 |
| 编辑回填 | 点首行「编辑」正确回填 `2026-11-12 / 100 股 / 2.36 手续费`（按 row 绑定，非下标） |
| 数据完整性 | `positions` 25 行、`position_cost_trades` 6 行（600329），`realized 2526.51 / dividend 1821.00` 未变 |
| `npm run build` | 通过（1.54s） |

> 本轮未执行任何写库操作（含 CDP 拦截测试也未开启写分支）。
