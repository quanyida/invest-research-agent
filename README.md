# 投研 Agent

面向 C 端用户的垂直投研 Agent：用户在会话中提出 A 股 / 港股 / 美股、新闻、公告、宏观、
指数、选股等问题，系统从 Nacos 3.3 注册中心发现 Skill 与 MCP 工具并执行，按固定四段式输出回答。

四段式依次为：**结论 / 依据 / 关键数据 / 待确认**。

## 主要能力

- 多租户注册登录、Cookie 会话、会话列表与历史消息
- AgentScope ReAct Agent，单会话串行提问，避免并发覆盖
- 三级会话记忆：阶段摘要 + 主题阶段摘要 + 总览摘要，按当前问题筛选并受 Token 预算约束；配合 LLM 结构化记忆（事实 / 假设 / 结论演变），失败不阻塞回答
- 工具返回原文直传：不抽 fact、不二次计算业务数字
- 统一 Tool Runtime：所有工具都经 MCP 执行，共用权限校验、JSON Schema 参数校验、单工具超时、失败兜底和审计
- Nacos 3.3 能力控制面：Skill 与 MCP 统一注册，Agent 按缓存 TTL 热同步；新增 Skill / Tool / MCP 不改 Agent 代码
- Skill 按需加载：Nacos ZIP 安全物化到本地缓存，按问题注入短目录，正文由模型通过 `skill_viewer` 读取
- 五段上下文：System / Memory / Conversation / Skill / Tool 分离；工具 Schema 走 LLM 原生 Tool Calling，支持单轮多工具与多轮连续调用
- 引用编号校验、无效引用移除与降级标记
- 工具调用与模型调用全量审计落库
- PostgreSQL 行级安全（RLS）租户隔离；Redis 可选，不可用时回退进程内缓存
- SSE 流式回放，支持断线续看

## 环境要求

- **Python 3.12**
- **Docker Desktop**（推荐，用于 PostgreSQL 16 + Redis 7）
- 或者：自备 PostgreSQL 15+，并知道一个可建角色/建库的管理员账号

## 快速开始（Windows）

前置：Docker Desktop 已启动，Python 3.12 已加入 PATH。

```powershell
git clone <repo-url>
cd invest-research-agent
.\scripts\dev.ps1
```

`dev.ps1` 会依次完成：启动 PostgreSQL / Redis、创建 `.venv`、安装依赖、初始化数据库，然后同时启动三个进程：Agent API（`:8001`）、Agent Worker 与 API Service（`:8000`）。

打开 <http://127.0.0.1:8000/ui/>，在 `dev` 环境可以直接注册账号。

需要生成真实回答时，编辑 `.env` 填入 `LLM_API_KEY`。能力目录由 Nacos 3.3.1 提供：Nacos 未启动时 Agent 会使用上一次快照；没有快照时不提供 Skill，也不会回退仓库 `skills/`。没有 Nacos 或模型密钥也能启动并打开页面，只是没有对应的 Skill / MCP 工具。

### 手动启动（等价步骤）

三个进程可以分别启动（Agent API 与 Agent Worker 同属 Agent Service）：

```powershell
# 终端 1：Agent API（内部 HTTP + SSE Gateway）
.\.venv\Scripts\python.exe -m uvicorn agent_service.main:app --app-dir services/agent-service --host 127.0.0.1 --port 8001

# 终端 2：Agent Worker（后台执行 Chat / Research）
Push-Location services/agent-service; ..\..\.venv\Scripts\python.exe -m agent_service.worker_main; Pop-Location

# 终端 3：API Service（对外）
.\.venv\Scripts\python.exe -m uvicorn api_service.main:app --app-dir services/api-service --host 127.0.0.1 --port 8000
```

首次初始化数据库仍按顺序执行：

```powershell
docker compose up -d
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env
.\.venv\Scripts\python.exe scripts\bootstrap_db.py
```

macOS / Linux：

```bash
docker compose up -d
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
python scripts/bootstrap_db.py

# 终端 1
uvicorn agent_service.main:app --app-dir services/agent-service --host 127.0.0.1 --port 8001
# 终端 2
(cd services/agent-service && python -m agent_service.worker_main)
# 终端 3
uvicorn api_service.main:app --app-dir services/api-service --host 127.0.0.1 --port 8000
```

## 数据库初始化做了什么

`scripts/bootstrap_db.py` 是幂等的，可以反复执行：

1. 用管理员连接创建 `invest_auth`（NOLOGIN + BYPASSRLS，`auth_*` 与
   `pending_reconcile_messages` 的所有者），以及两个可登录应用角色
   `invest_api`、`invest_agent`（密码取自各自连接串）；
2. 创建两个逻辑库：`invest_api`（所有者 `invest_api`）和 `invest_agent`
   （所有者 `invest_agent`），编码 UTF8；
3. 分别按文件名顺序执行 `infra/sql/api/001…009` 与 `infra/sql/agent/001…011`，
   两个库各有独立的 `schema_migrations`；
4. 校验 API 库 RLS 已强制开启、`auth_*` 归 `invest_auth`、应用账号不能切换到该角色；
   校验 Agent 库表清单与 RLS，并确认没有任何跨库外键。

两个库可以放在同一个 PostgreSQL 实例里，但账号、连接串、Engine、Session、ORM Base、迁移完全独立：
`invest_api` 连不上 `invest_agent`，`invest_agent` 也连不上 `invest_api`。

默认连接参数与 `docker-compose.yml` 对齐：

| 项 | 默认值 |
|---|---|
| PostgreSQL 地址 | `127.0.0.1:55432` |
| 管理员 | `invest_admin` / `invest_admin_dev` |
| API 库 | `invest_api`，账号 `invest_api` / `ira_dev_9f3c` |
| Agent 库 | `invest_agent`，账号 `invest_agent` / `ira_dev_9f3c` |

这些密码**只用于本地开发**，部署前必须更换。使用外部 PostgreSQL 时，设置
`API_DATABASE_URL`、`AGENT_DATABASE_URL` 和 `PG_ADMIN_URL`
（或 `PG_ADMIN_USER` / `PG_ADMIN_PASSWORD`）后再运行初始化脚本。

重置本地数据（会删除容器数据卷）：

```powershell
docker compose down -v
```

## 从单库迁移到双库

已经运行过旧版单库（`invest`）时，按以下顺序迁移，源库只读、不会删表：

```powershell
# 1. 预检：只读源库，校验能否反序列化全部 AgentState，不写目标库
.\.venv\Scripts\python.exe scripts\migrate_split_db.py --dry-run

# 2. 正式迁移（可重复执行；插入均为 on conflict do nothing）
.\.venv\Scripts\python.exe scripts\migrate_split_db.py

# 3. 实测账号隔离：跨库连接、跨库查表都应失败
.\.venv\Scripts\python.exe scripts\verify_db_isolation.py
```

迁移脚本读取 `DATABASE_URL` 作为源库；`API_DATABASE_URL` / `AGENT_DATABASE_URL`
作为目标库。完成后两个服务不再读取 `DATABASE_URL`，保留它仅为迁移入口。

## 三服务部署（Docker Compose）

仓库根目录的 `docker-compose.yml` 只启动本地依赖（PostgreSQL / Redis）；完整部署在
`deploy/docker-compose.yml`，包含 `api`、`agent-api`、`agent-worker` 三个常驻服务。

能力注册中心使用外部 **Nacos 3.3.1**，不在本 Compose 内启动。先在 `agent.env` 中配置
`NACOS_SERVER_ADDR`；Docker Desktop 可指向 `host.docker.internal:8848`，Linux 改成 Nacos
服务名或内网地址。Skill / MCP 在 Nacos 控制台注册后，Agent 按 TTL 自动同步，无需重启。

```powershell
Copy-Item deploy\env\api.env.example  deploy\env\api.env
Copy-Item deploy\env\agent.env.example deploy\env\agent.env
# api.env / agent.env 两份文件里的 AGENT_INTERNAL_TOKEN 必须一致

docker compose up -d postgres redis       # 根 compose，仅启动本地依赖
.\.venv\Scripts\python.exe scripts\bootstrap_db.py
docker compose -f deploy\docker-compose.yml up -d --build
```

停止：`docker compose -f deploy/docker-compose.yml down`。

`api.env` / `agent.env` 已被 `.gitignore` 忽略，只提交 `.example`。容器内数据库地址使用
`postgres:5432`、Redis 使用 `redis:6379`，与 `deploy/docker-compose.yml` 的服务名一致。
Nacos 的用户名、密码、AccessToken 只放在 `agent.env` 或密钥管理系统中，不进入 Prompt 和日志。

## 配置

配置从 `.env` 读取，模板见 `.env.example`。最常用的几项：

- `API_DATABASE_URL` / `AGENT_DATABASE_URL`：两个服务各自的 PostgreSQL 连接串（互不回落）
- `LLM_BASE_URL` / `LLM_API_KEY` / `LLM_MODEL`：OpenAI 兼容接口
- `NACOS_ENABLED` / `NACOS_SERVER_ADDR` / `NACOS_CONTEXT_PATH`：Nacos 3.3 能力控制面；默认 `true` / `127.0.0.1:8848` / `/nacos`
- `NACOS_NAMESPACE` / `NACOS_USERNAME` / `NACOS_PASSWORD` / `NACOS_ACCESS_TOKEN`：命名空间与认证；Token 优先于用户名密码
- `NACOS_CATALOG_TTL_SECONDS` / `NACOS_DETAIL_TTL_SECONDS`：目录与 MCP 详情缓存，默认 `5` / `300` 秒
- `NACOS_TIMEOUT_SECONDS` / `NACOS_DETAIL_TIMEOUT_SECONDS` / `NACOS_SKILL_MAX_BYTES`：目录超时、详情/ZIP 超时与 ZIP 大小上限
- `NACOS_CACHE_DIR`：本地快照与 Skill 物化目录；留空使用 `.cache/nacos`
- `TOOL_TIMEOUT_SECONDS` / `MCP_CONNECT_TIMEOUT_SECONDS`：单工具超时与 MCP Server 连接超时，默认 `30` / `10` 秒
- `TOOL_MAX_CALLS_PER_TURN` / `TOOL_MAX_CALLS_PER_RUN`：工具调用次数上限，默认 `0` 表示不限
- `TOOL_CONTEXT_MAX_ITEMS`：Tool Context 最多列出的工具数，默认 `24`
- `SKILL_CONTEXT_ENABLED` / `SKILL_CONTEXT_MAX_CHARS` / `SKILL_CONTEXT_MAX_ITEMS`：Skill 目录注入开关与预算，默认 `true` / `1200` / `3`
- `REDIS_URL`：不填或连不上时自动回退进程内缓存
- `DATABASE_URL`：单库时代的遗留变量，只被 `scripts/migrate_split_db.py` 读取，两个服务都不使用

Nacos 只负责“有什么能力”，MCP Server 负责“怎么执行”。新增数据源只需在 Nacos 注册 MCP Server
（或在已有 MCP Server 里增加 tool）；新增投研方法只需上传包含 `SKILL.md` 的 ZIP。Agent 服务不再
保存具体数据源的地址、token 或工具白名单，新增能力不需要改代码、不需要重启。

凭证放在 Nacos MCP 配置或 MCP Server 自己的密钥管理里，不会进入 Prompt、工具定义或日志；
外部工具返回内容按不可信数据处理。

## 测试

```powershell
.\.venv\Scripts\python.exe -m pytest tests -q
```

请限定 `tests` 目录，避免误收集第三方源码。开发机已在真实 PostgreSQL 16.10 上完成
双库 bootstrap、13 项账号/表隔离验证、历史数据迁移幂等校验，以及 Chat / Research
端到端与 SSE `Last-Event-ID` 回放冒烟。

## 目录结构

| 目录 | 内容 |
|---|---|
| `services/api-service/` | API Service：用户认证、会话、消息、最终回答、AgentClient、SSE 代理 |
| `services/agent-service/` | Agent Service：内部 API、Worker、Chat/Research、AgentState、事件与报告 |
| `packages/` | 无数据库依赖的共享契约、环境读取、Nacos 客户端与来源元数据 |
| `tests/` | pytest 测试 |
| `static/` | 网页端静态资源 |
| `infra/sql/` | `api/`（API 库）与 `agent/`（Agent 库）两套迁移；`legacy/` 是单库时代归档 |
| `docs/` | 设计文档、版本方案与交接文档 |
| `scripts/` | 初始化、启动与运维脚本 |
| `skills/` | Skill 发布源；运行时只读 Nacos 快照，不扫描此目录 |
| `samples/` | 示例数据 |

## 安全约定

- `.env`、API Key、MCP 凭据、Nacos 密码、数据库密码一律不入库。
- Nacos 的账号、密码与 AccessToken 只放在 Agent Service 配置或密钥管理系统中；生产必须使用强随机值，并限制命名空间读权限。
- 业务表启用 RLS，新代码必须通过 `api_service.infrastructure.database.session` 的
  `api_tenant_scope()` 或 `agent_service.infrastructure.database.session` 的
  `agent_tenant_scope()` 访问；两个 Engine / Session 不得混用。
- `chat_runs` 不启用 RLS，查询必须显式带 `tenant_id`。
- 不要修改数据库认证配置（`pg_hba.conf`）来绕过权限；初始化脚本已处理角色和授权。

完整设计、数据模型、事务边界与运维说明见 `docs/交接文档.md`。

## 常见问题

**端口 55432 已被占用。** 本机已有 PostgreSQL 时，改 `docker-compose.yml` 的端口映射，
同时把 `.env` 的 `API_DATABASE_URL`、`AGENT_DATABASE_URL` 改成同一端口，再运行
`scripts/bootstrap_db.py`。

**没有 Docker。** 安装 PostgreSQL 15+，用管理员账号创建角色和库后，设置
`API_DATABASE_URL`、`AGENT_DATABASE_URL` 与 `PG_ADMIN_URL`，再运行 `scripts/bootstrap_db.py`。

**`/readyz` 返回 `llm: missing_key`。** 服务本身可用；填 `LLM_API_KEY` 后重启即可问答。

**Windows 中文路径下自建 PostgreSQL 报编码错误。** 这是 PostgreSQL `initdb` 的已知限制。
使用 Docker 不受影响；必须本机自建时，先用 `-E SQL_ASCII --locale=C` 初始化集群，
再用 `template0` 创建 UTF8 数据库（`scripts/bootstrap_db.py` 已按此方式建库）。
