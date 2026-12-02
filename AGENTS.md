# moneyCode 协作开发规范（AGENTS.md）

> 适用范围：Windows（Antigravity）与 Mac（WorkBuddy）双端协同开发。代码通过 Git 同步，数据通过飞牛 NAS 中转同步。

## 1. 语言与协作流程（硬性要求）

- **全中文交流**：所有回复、计划说明及新增代码注释均使用中文。
- **先方案后动手**：任何代码修改前，必须先给出改动方案、涉及文件清单和风险点，经用户确认后再执行编辑。
- **不擅自提交**：改动完成后禁止主动执行 `git commit` 或 `git push`，交由用户验收后自行决定。
- **跨端换行符**：遵循 `.gitattributes`（`* text=auto eol=lf`），在 Windows 端新增或编辑文件一律保持 LF 换行，避免产生整文件换行符 diff 或破坏 Mac Shell 脚本。
- **上下文恢复**：开始复杂任务前，先只读查阅根目录 `PROGRESS.md`（完整架构、表结构、路由与变更史）。双端共享的架构演进与新口径统一以受 Git 追踪的 `PROGRESS.md` 为准；`.workbuddy/memory/` 因已被 `.gitignore` 忽略，仅作本机历史参考，不作为双端同步通道。`stock-web/README.md` 与 `stock-web/docs/API.md` 为早期纯前端阶段旧文档，仅作上游字段参考。

## 2. 严禁触碰的红线

1. **严禁触碰敏感配置**：不得读取、修改、打印或提交 `stock-service/.env`（配置模板仅参考 `stock-service/.env.example`）。
2. **严禁危险数据操作**：未经用户明确逐次授权，严禁执行 `db_sync.py push-to-nas`、`db_sync.py pull-from-nas`，严禁执行清表、删库、覆盖生产持仓或未经拦截的前端写库验收操作。
3. **严禁破坏 Mac 端脚本**：不得修改或删除 `dev.sh`、`stock-service/pg_local.sh`、`.vscode/scripts/*.sh`，不得破坏 `.vscode/tasks.json` 中的 Mac 默认配置。
4. **严禁改动 `.workbuddy/`**：不得修改、删除或向 Git 提交 `.workbuddy/`（仅允许只读参考其中规范与历史记录）。
5. **严禁删除免费数据源通道**：`stock-service/app/adapters/` 采用「同花顺主通道 + 东财/腾讯/AKShare 免费热备」双引擎，必须保留自动降级与 `free_only` 可用性。
6. **不干扰运行中的开发端口**：验收或调试时不要擅自杀掉用户正在使用的 `3000` / `8000` 服务。

## 3. 项目结构与运行环境

| 目录 | 技术栈 | 说明 |
|---|---|---|
| `stock-web/` | Vue 3 + Element Plus + Vite + TypeScript | 前端 SPA（端口 `3000`，代理 `/api` 到 `127.0.0.1:8000`） |
| `stock-service/` | Python 3.13 + FastAPI + SQLAlchemy Async + asyncpg | 后端 API 与数据采集服务（端口 `8000`） |
| 本地数据库 | PostgreSQL 17（`127.0.0.1:5432/portfolio_db`） | Windows 为系统后台服务；Mac 由 `pg_local.sh` 管理 |

### 常用命令（以下默认从仓库根目录执行；Windows PowerShell 5.1 使用 `;` 分隔，不使用 `&&`）

- **前端（强制使用 `pnpm`，严禁使用 `npm install` 或生成 `package-lock.json`）**：
  - 安装依赖：`cd stock-web; pnpm install`
  - 启动开发：`cd stock-web; pnpm dev`
  - 类型检查：`cd stock-web; pnpm type-check`
  - 构建校验：`cd stock-web; pnpm build`
- **后端（Windows 虚拟环境在 `stock-service\.venv\Scripts\`；Mac 端后端虚拟环境路径为 `stock-service/.venv/bin/`）**：
  - 启动服务（Windows，仅用户要求时）：`cd stock-service; .\.venv\Scripts\uvicorn.exe app.main:app --host 0.0.0.0 --port 8000 --reload --reload-dir app`
  - 数据库状态对比（Windows，只读）：`cd stock-service; .\.venv\Scripts\python.exe db_sync.py status`

## 4. 架构与编码约定

### 后端（`stock-service/`）
- **路由双挂载**：业务路由统一注册在 `app/api/v1/router.py`，同时挂载 `/api/v1` 与 `/api`。
- **字段与异常**：Schema 继承 `app/schemas/common.py::CamelModel`（对外 `camelCase`、内部 `snake_case`）；异常统一输出 `{"message": "..."}`。
- **模型与迁移**：全部 ORM 模型必须导入至 `app/models/__init__.py`（当前 17 张表，保证 `Base.metadata` 与 `db_sync.py` 自动对齐）；新增表或字段必须提供幂等 `migrate_*.py`（`IF NOT EXISTS`）。
- **异步与防封**：AKShare 等同步阻塞调用一律使用 `asyncio.to_thread`；后台长任务复用单例 `JobState`（重入返回 `409`）；批量 upsert 须分批规避 asyncpg `32767` 参数上限；全市场资金流排行走东财 `/api/qt/ulist.np/get` 批量 + 本地排序，禁止调用 `/api/qt/clist/get` 或 `ak.stock_individual_fund_flow_rank`。

### 前端（`stock-web/`）
- **状态与路由**：无 `vue-router`、无 Pinia，页面切换集中在 `src/App.vue`（`activeMenu` + `provide/inject`）；无浏览器本地存储持久化，所有业务数据走 `/api/*`。
- **组件写法**：统一使用 Vue 3 `<script setup>`（勿混用 Options API）；图表优先沿用轻量原生 SVG。
- **高风险改版惯例**：涉及核心持仓/核算页的大幅 UI 或交互改版时，可优先采用独立预览组件隔离验证，验收确认转正后再覆盖并彻底清理临时入口。

## 5. 核心业务铁律（修改前必读）

- **持仓更新接口区分**：`POST /api/portfolio` 为全量覆盖（会删除未提交代码，带 400 熔断）；单股更新必须走 `PATCH /api/portfolio/{code}`，且返回值必须保持携带完整 `pureCost`。
- **`positions.updated_at` 隔离**：仅用户主动新增/修改持仓时刷新；后台刷现价、收盘更新等严禁触碰。
- **`position_ratio` 唯一口径**：由 `app/services/position_metrics.py::recalc_position_ratios()` 统一重算，`ON CONFLICT DO UPDATE` 中严禁写入该列。
- **精度与空仓口径**：ETF（`51/15/56/58`）现价保留 3~4 位小数（后端输出 4 位、前端刷价 3 位）；空仓（`quantity <= 0`）固定沉底，且不计入副行、主表汇总行与全仓纯买水位条。
- **持仓副行结构**：`Positions.vue` 纯买价副行采用 DOM 托管渲染（不可改为 `el-table` `type="expand"`）；增删主表列时必须同步检查副行 `td`/`colspan` 与表头列数对齐。
- **东财分红口径**：`PRETAX_BONUS_RMB` / `IT_RATIO` 单位为「每 10 股」，换算每股须除以 10。
