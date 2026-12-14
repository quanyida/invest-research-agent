# 投研 Agent

面向 C 端用户的垂直投研 Agent：用户在会话中提出 A 股 / 港股 / 美股、新闻、公告、宏观、
指数、选股等问题，系统从 Nacos 3.3 注册中心发现 Skill 与 MCP 工具并执行，按固定四段式输出回答。

四段式依次为：**结论 / 依据 / 关键数据 / 待确认**。

## 系统架构

```mermaid
flowchart TB
  U["浏览器 · static 前端 /ui/"] -->|"HTTP + SSE"| API["API Service :8000<br/>认证 · 会话 · 消息 · Run 创建<br/>SSE 代理与回放 · 结果对账"]
  API -->|"内部 HTTP · AGENT_INTERNAL_TOKEN"| AAPI["Agent API :8001<br/>内部 Run 接口 · SSE Gateway"]
  AAPI <-->|"PG 队列 / 事件表"| WK["Agent Worker<br/>Chat × 8 · Research × 2"]
  WK --> FP["Fast Path<br/>规则路由 · 单跳取数 · 直答"]
  WK --> AS["AgentScope ReAct<br/>多步规划 · Tool Calling"]
  AAPI --> NACOS["Nacos 3.3.1<br/>Skill ZIP + MCP 注册"]
  WK --> NACOS
  NACOS -.->|"TTL 轮询物化"| CACHE[".cache/nacos 快照"]
  FP --> MCP["MCP 能力<br/>iFinD · web-search"]
  AS --> MCP
  FP --> LLM["LLM 网关<br/>主备模型 · 重试 · 超时预算"]
  AS --> LLM
  FP --> MEM["memory-service :8765<br/>画像 / 长期记忆检索（可选）"]
  AS --> MEM
  API --> PGA[("PG invest_api")]
  AAPI --> PGB[("PG invest_agent")]
  WK --> PGB
  MEM --> PGV[("PG + pgvector")]
  API --> R[("Redis，可选")]
  AAPI --> R
```

- **一条主链**：浏览器 → API Service → Agent API → Worker，回到 SSE 推给浏览器。
- **两条执行路径**：Worker 内按路由分派，概念题 / 寒暄走 Fast Path（单次 LLM），需要取数或多步推理走 AgentScope ReAct；Fast Path 判断不确定时升级到 ReAct，并复用已取证据。
- **能力外置**：Skill 与 MCP 全部注册在外部 Nacos，Agent 只按快照装配，新增数据源不改代码、不重启。
- **三个库物理隔离**：`invest_api` 与 `invest_agent` 账号互不可见；记忆服务用独立 PG + pgvector。
- **记忆可选**：`MEMORY_SERVICE_URL` 为空时整条记忆链路跳过，主链路不受影响。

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

## 部署文档

### 1. 部署单元

| 组件 | 启动入口 | 端口 | 数据 | 说明 |
|---|---|---|---|---|
| API Service | `api_service.main`（uvicorn） | **8000** | `invest_api` | 对外唯一入口，同时托管 `/ui/` 静态前端 |
| Agent API | `agent_service.main`（uvicorn） | **8001** | `invest_agent` | 仅内网，必须带 `AGENT_INTERNAL_TOKEN` |
| Agent Worker | `agent_service.worker_main` | 无 | `invest_agent` | 消费 PG 队列；Chat / Research 两个并发池 |
| memory-service（可选） | `services/memory-service/run.py` | **8765** | 独立 PG + pgvector | 画像与长期记忆检索；未配置则不调用 |
| PostgreSQL | 根 `docker-compose.yml` 的 `postgres` | 55432 | 两库 + 记忆库 | 单实例多库，账号隔离 |
| Redis（可选） | 根 `docker-compose.yml` 的 `redis` | 6379 | — | 连不上自动回退进程内缓存 |
| Nacos 3.3.1 | **外部部署，不随项目启动** | 8848 | — | 能力注册中心（Skill ZIP + MCP） |
| web-search MCP（可选） | `services/web-search-mcp/server.py` | 8770 | — | 需注册到 Nacos 后才被 Agent 发现 |

Agent API 与 Agent Worker 是**同一个包的两个进程**，共用 `invest_agent` 库；不是两个独立服务。

### 2. 前置条件

- Python 3.12
- Docker Desktop（或自备 PostgreSQL 15+ 与一个能建角色/建库的管理员账号）
- 一个 OpenAI 兼容的模型接口（`LLM_BASE_URL` / `LLM_API_KEY` / `LLM_MODEL`）
- 一个可访问的 Nacos 3.3.1（没有也能启动，只是没有 Skill / MCP 能力）
- 可选：memory-service 需要独立 PG + `pgvector` 与 embedding 服务（默认 `Qwen3-Embedding-8B`，服务端 4096 维、库内截断到 1024 维）

### 3. 单机部署（三个进程）

```powershell
# 1) 本地依赖
docker compose up -d postgres redis

# 2) 解释器与依赖
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt

# 3) 配置
Copy-Item .env.example .env
#    至少填 LLM_API_KEY、LLM_BASE_URL、LLM_MODEL，以及 NACOS_SERVER_ADDR

# 4) 建库建角色（幂等，可重复执行）
.\.venv\Scripts\python.exe scripts\bootstrap_db.py

# 5) 启动三个进程（三个终端）
.\.venv\Scripts\python.exe -m uvicorn agent_service.main:app --app-dir services/agent-service --host 127.0.0.1 --port 8001
Push-Location services/agent-service; ..\..\.venv\Scripts\python.exe -m agent_service.worker_main; Pop-Location
.\.venv\Scripts\python.exe -m uvicorn api_service.main:app --app-dir services/api-service --host 127.0.0.1 --port 8000
```

`scripts\dev.ps1` 是以上步骤的自动化版本（起依赖 + 建 venv + 建库 + 起三个进程）。

**启动顺序不敏感，但有依赖**：API 启动时会探 Agent API，Agent API 与 Worker 启动时会连数据库与 Redis。三个都起来后自检才算通过。

### 4. 容器化部署

仓库根目录的 `docker-compose.yml` 只启动本地依赖；完整部署在 `deploy/docker-compose.yml`，包含
`api`、`agent-api`、`agent-worker` 三个常驻服务。

```powershell
Copy-Item deploy\env\api.env.example  deploy\env\api.env
Copy-Item deploy\env\agent.env.example deploy\env\agent.env
# api.env 与 agent.env 的 AGENT_INTERNAL_TOKEN 必须一致

docker compose up -d postgres redis                     # 根 compose，仅本地依赖
.\.venv\Scripts\python.exe scripts\bootstrap_db.py      # 在宿主机执行一次
docker compose -f deploy\docker-compose.yml up -d --build
```

- 容器内数据库地址用 `postgres:5432`、Redis 用 `redis:6379`（与 compose 服务名一致）。
- Nacos 走 `host.docker.internal:8848`（Docker Desktop）；Linux 需 `extra_hosts: host-gateway` 或改成内网地址。
- `agent-worker` 的 `stop_grace_period` 必须大于 `WORKER_SHUTDOWN_GRACE_SECONDS`（默认 20s），否则在途 Run 会被 SIGKILL。
- 停止：`docker compose -f deploy/docker-compose.yml down`；连数据一起清：加 `-v`。

### 5. 环境变量划分

| 文件 | 作用范围 | 关键项 |
|---|---|---|
| `.env`（根，本地开发） | 三个本地进程共用 | `API_DATABASE_URL`、`AGENT_DATABASE_URL`、`LLM_*`、`NACOS_*`、`REDIS_URL` |
| `deploy/env/api.env` | `api` 容器 | `API_DATABASE_URL`、`AGENT_SERVICE_URL`、`AGENT_INTERNAL_TOKEN`、`APP_SECRET`、`SESSION_TTL_HOURS` |
| `deploy/env/agent.env` | `agent-api` + `agent-worker` 共用 | `AGENT_DATABASE_URL`、`API_SERVICE_URL`、`LLM_*`、`NACOS_*`、`RUN_*`、`CHAT_CONCURRENCY`、`RESEARCH_CONCURRENCY` |
| `services/memory-service/.env` | 记忆服务 | `MEMSVC_DATABASE_URL`、`MEMSVC_EMBEDDING_*` |

`api.env` / `agent.env` / `memory-service/.env` 均被 `.gitignore` 忽略，只提交 `.example`。
完整变量清单见下文「配置」一节。

**Worker 并发与租约**（`agent.env`）：

- `CHAT_CONCURRENCY=8` / `RESEARCH_CONCURRENCY=2`：两个独立并发池，互不挤占。
- `RUN_LEASE_SECONDS=120`、`RUN_MAX_ATTEMPTS=2`：租约到期可被其它 Worker 接管，最多重试两次。
- `EVENT_RETENTION_CHAT_HOURS` / `EVENT_RETENTION_RESEARCH_HOURS`：Run 事件保留时长，默认 24 小时。
- 多副本部署时直接起多个 `agent-worker` 即可，队列靠租约与 fencing 保证不重复执行。

### 6. 启动验证

| 检查 | 方式 | 期望 |
|---|---|---|
| 前端 | 打开 `http://127.0.0.1:8000/ui/` | 页面正常，可注册/登录（`APP_ENV=dev`） |
| API 就绪 | `GET http://127.0.0.1:8000/readyz` | `api_db` 连通 |
| Agent 就绪 | `GET http://127.0.0.1:8001/readyz` | 数据库/Redis 状态；`llm: missing_key` 表示服务可用但没配模型 |
| 能力同步 | Worker 日志出现 `nacos_mcp_applied` / `mcp_connected` | 能力已装配；`nacos_catalog_failed` 应为 0 |
| 端到端 | 页面提一个需要取数的问题 | 有流式输出 + 工具执行记录 + 完成态 |

### 7. 能力注册（Nacos）

能力不在代码里配，全部注册到 Nacos 后由 Agent 按 TTL 拉取：

```powershell
# 注册 MCP Server
.\.venv\Scripts\python.exe scripts\register_ifind_mcp.py
.\.venv\Scripts\python.exe scripts\register_web_search_mcp.py --url http://127.0.0.1:8770/mcp

# 注册 Skill（ZIP，含 SKILL.md）
.\.venv\Scripts\python.exe scripts\register_web_search_skill.py

# 给 iFinD 工具补只读标注等元数据
.\.venv\Scripts\python.exe scripts\annotate_ifind_mcp_readonly.py
```

注册后在 Nacos 控制台可见；Agent 侧无需重启，最迟 `NACOS_CATALOG_TTL_SECONDS`（默认 5s）后生效。
Nacos 不可用时使用 `.cache/nacos` 的上一次快照；没有快照则不提供 Skill，**不会**回退仓库 `skills/`。

Nacos 的用户名、密码、AccessToken 只放 `agent.env` 或密钥管理系统，不进入 Prompt 与日志。

### 8. 可选：记忆服务

```bash
cd services/memory-service
cp .env.example .env          # 填库密码与 embedding key
psql -h 127.0.0.1 -p 55433 -U invest_agent -d invest_agent -f sql/schema.sql   # 首次建表
psql -h 127.0.0.1 -p 55433 -U invest_agent -d invest_agent -f sql/002_memory_management.sql  # 老库补列与索引
python run.py                 # 监听 127.0.0.1:8765
```

必须在 Agent 侧配 `MEMORY_SERVICE_URL=http://127.0.0.1:8765` 才会被调用；不配则整条记忆链路跳过，
主链路不受影响。**不要用 `uvicorn memsvc.main:app` 直接启动**：Windows 上 psycopg 异步模式需要
`SelectorEventLoop`，`run.py` 已先设好策略。

写入不是"问答原文落库"：Agent 侧先做规则过滤（有没有第一人称/偏好/长期指令），
再由 LLM 抽成结构化条目（kind + 维度 + 实体 + 方向），最后交给记忆服务做去重与冲突判定。
快路与慢路都走这一套；抽取在回答之后后台执行，不占用户等待时间。

没有数据库时，可以用仓库里的桩验证 Agent 侧链路：

```bash
python services/memory-service/scripts/local_stub.py 8765   # 内存版，写日志到同目录 local_stub.log
```

### 9. 运维要点

- **日志**：API / Agent API / Worker 均为结构化日志；Chat 每 Run 一条 `chat_metrics`（engine / route / status / elapsed_ms / ttft_ms / llm_calls / tool_calls / total_tokens），不含问题原文。
- **重启**：`settings` 是进程级缓存（`lru_cache`），改代码或改 `.env` 必须重启对应进程，热加载不生效。
- **优雅停机**：Worker 收到 SIGTERM 后停止领取新 Run，等在途任务收尾（`WORKER_SHUTDOWN_GRACE_SECONDS`）。
- **积压排查**：看 `chat_runs` 里 `status=running` 且 `lease_expires_at` 已过期的行，通常意味着 Worker 异常退出。
- **事件清理**：`EVENT_PURGE_INTERVAL_SECONDS` 定期按保留时长清理过期事件。

### 10. 常见故障

| 现象 | 原因 | 处理 |
|---|---|---|
| `/readyz` 返回 `llm: missing_key` | 没填 `LLM_API_KEY` | 填好重启；服务本身可用 |
| 回答停在「正在分析」 | Worker 没起，或队列没被消费 | 确认 `worker_main` 进程在跑，看 Worker 日志 |
| 模型调用返回 429 `quota exceeded` | 模型账户配额耗尽 | 换 key 或换模型；不是代码问题 |
| 页面能开但没有工具执行 | Nacos 未连上且无快照 | 检查 `NACOS_SERVER_ADDR`、`.cache/nacos` |
| `nacos_catalog_failed` 持续出现 | Nacos 不可达或认证失败 | 检查地址、命名空间、Token |
| 端口 55432 被占用 | 本机已有 PostgreSQL | 改 `docker-compose.yml` 端口映射，同步改两个连接串后重跑 `bootstrap_db.py` |

## 配置

配置从 `.env` 读取，模板见 `.env.example`。最常用的几项：

- `API_DATABASE_URL` / `AGENT_DATABASE_URL`：两个服务各自的 PostgreSQL 连接串（互不回落）
- `LLM_BASE_URL` / `LLM_API_KEY` / `LLM_MODEL`：OpenAI 兼容接口。`LLM_BASE_URL` 只填到版本根（如 `https://api.siliconflow.cn/v1`），代码自己拼 `/chat/completions`
- `LLM_ENABLE_THINKING`：混合推理模型（Qwen3 等）的思考开关。留空按厂商默认；填 `false` 关闭，避免先吐大段 reasoning 再出正文
- `LLM_CONTEXT_SIZE`：模型上下文窗口，用于压缩阈值（`0.7 × context_size` 触发），必须按模型真实窗口填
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
| `services/memory-service/` | 记忆服务：四层记忆（L2 条目 / L3 知识页 / L4 动态注入），PG + pgvector + `Qwen3-Embedding-8B`；可选部署 |
| `services/web-search-mcp/` | 自带 web-search MCP Server，需注册到 Nacos 后被 Agent 发现 |
| `deploy/` | 容器化部署：`docker-compose.yml` 与 `env/*.example` |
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
