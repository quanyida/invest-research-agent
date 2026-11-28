# 投研 Agent 架构总览

> 本文是微服务解耦改造的现状分析与目标架构说明。
> 现状（阶段 3 完成）：两个进程、一个共享 app 包、一个共享 PostgreSQL 库；API 只通过
> 内部 HTTP 调 Agent，Agent 也不再写 API 侧的 messages / conversations / usage_daily。
> 目标：API Service 与 Agent Service 在代码、数据库、通信三层面彻底解耦。

## 一、现状（改造前）

### 1.1 进程

| 进程 | 入口 | 端口 | 实际职责 |
|---|---|---|---|
| API Service | `app/api_main.py` | 8000 | 认证、会话/消息、用量、聊天入口；通过 `AgentClient` 调内网 API 并代理 SSE |
| Agent Service | `app/agent_service_main.py` | 8001 | 内部 HTTP API + `RunWorker`：消费 `chat_runs`、写 `session_events`、提供事件流 |

两进程共用 `app/` 包、`app/db.py`（同一个 SQLAlchemy Engine / Session）、`app/models.py`，以及同一个数据库
（阶段 3 的过渡状态）。API 不再 import Agent 执行模块，也不再直接查 `chat_runs` / `session_events`； 不再写 `messages` / `conversations` / `usage_daily`，最终结果落 `run_results` 由 API 回填。

### 1.2 真实的双向耦合（关键问题）

**API → Agent 代码耦合（阶段 1 已解除）：**

- API 侧只依赖 `app.clients.agent_client`（HTTP）与 `packages.contracts`（DTO / SSE 帧）。
- `app/api/chat.py`、`app/api/conversations.py` 不再 import `app.agent.*`，也不再直接查 `chat_runs` / `session_events`。

**Agent → API 数据耦合（阶段 2/3 处理）：**

- `app/agent/persist.py` 只保留 `Evidence / LlmCall / ToolCall` 审计 ORM 依赖（拆库时迁 Agent DB），不再 import `Message` / `Conversation`。
- `app/agent/history_client.py` 通过 API 内部历史导出接口按需取历史；`history_context.py` 已无 API DB 依赖。
- `app/agent/run_worker.py` 的 `load_chat_run` 不再读 `messages`，本轮问题/轮次来自 `chat_runs.question/turn`；失败/取消也不再改 `messages.status`。

**仍共享的表（阶段 2/3 拆）：**

- `messages`、`conversations`：API 业务表，但 Agent 的 `persist.py` / `run_worker.py` 仍读或写。
- `chat_runs`、`session_events`：只在 Agent Service 内访问；API 通过 HTTP 拿结果和事件。

### 1.3 现状违背目标的点

1. ✅ 阶段 1 已解除：API 不再 import Agent 业务模块，全部走 `AgentClient`。
2. ✅ 阶段 3 已解除：Agent 不再写 `messages` / `conversations` / `usage_daily`，最终回答写 `run_results`。
3. 两进程共用一个数据库，无库级/账号级隔离（阶段 4）。阶段 3 的跨租户对账仍直接调用共享库函数 `pending_reconcile_messages()`，拆库时必须替换。
4. `chat_runs`/`session_events` 没有 ORM，是 `run_queue.py` 里的原生 SQL（25+ 处），跨层散落（随目录重构处理）。
5. `models.py` 把 API 表（users/conversations/messages/feedback/usage_daily）与 Agent/审计表（evidence/tool_calls/llm_calls）混在一个 Base（阶段 4）。
6. ✅ 阶段 1 已补齐：`AgentClient` + `/internal/v1/*` 契约已落地。

## 二、目标架构

### 2.1 进程划分（三个运行进程，两个业务微服务）

| 进程 | 服务 | 对外 | 使用数据库 |
|---|---|---|---|
| API Service | api-service | 公网 `/api/v1/*`、`/ui/*` | 仅 API DB |
| Agent API | agent-service | 内网 `/internal/*` + SSE | 仅 Agent DB |
| Agent Worker | agent-service | 无 | 仅 Agent DB |

Agent API 与 Agent Worker 属同一 Agent Service，分进程部署，共享 Agent DB。

### 2.2 职责边界

**API Service 负责**：认证、租户/用户权限、Conversation/Message、普通聊天与深度研究入口、历史查询、用户侧任务状态、最终回答持久化、按 run_id 结果对账回填、报告访问入口、SSE 代理。**不执行** Agent Loop/LLM/Prompt/Planner/Tool/Research/队列/Worker，不碰 Agent DB。

**Agent Service 负责**：Run/队列/Worker 调度、Chat/Research Agent、Planner、Tools、LLM Gateway、Context Builder、Evidence、Report、`session_events` 写入与回放、内部 SSE、`run_results` 最终结果与报告查询。**不管**登录/权限/用户侧 Conversation 与 Message，不碰 API DB。

### 2.3 依赖方向（单向）

```
API Routes -> API Application/UseCase -> API Domain
                                     -> API Infrastructure(API DB, repositories)
                                     -> AgentClient(HTTP) -> Agent Service

Agent API Routes -> Agent Application -> Agent Domain
                                     -> Agent Infrastructure(Agent DB, queue, events, llm, storage)
Agent Worker -> Agent Application
Agent SSE Gateway -> Agent event read service
```

- Domain 不依赖 FastAPI / SQLAlchemy Session / HTTP Client。
- 两服务之间**只**通过 `packages/contracts` 的 DTO + HTTP 通信。
- 禁止跨服务相对导入、禁止共享 ORM Model / Repository / Session。

### 2.4 目标目录（结合本项目实际裁剪）

```
services/
  api-service/
    app/
      api/            # routes + dependencies
      application/    # use_cases + services
      domain/         # conversation / message / user
      infrastructure/ # db(session, models, repositories) / security
      clients/agent/  # client.py, schemas.py, sse_client.py
      core/           # config, logging, security
      main.py
    migrations/ tests/ Dockerfile pyproject.toml
  agent-service/
    app/
      api/            # internal routes: chat_runs, research_runs, runs, events, reports
      application/    # dispatchers(chat/research), use_cases, services
      domain/         # runs / events / research / artifacts
      agents/         # chat / research / planner / context
      tools/          # search / finance / ...
      infrastructure/ # db(session, models, repositories) / queue / events / llm / external / storage
      worker/         # main, runner, heartbeat, recovery
      sse/            # gateway, subscriber, replay
      core/           # config, logging, internal_auth
    migrations/ tests/ Dockerfile Dockerfile.worker pyproject.toml
packages/contracts/   # 纯 DTO / 枚举 / 错误码，无 DB
deploy/ docker-compose.yml env/
docs/ scripts/
```

> 迁移未完成前，现有 `app/` 保持可运行；分阶段把模块迁入 `services/*`，每阶段跑全量测试。

## 三、Agent 执行内核（保持不变，仅换归属）

Chat 与 Research 共用一条执行流（`app/agent/run_worker.py::_execute_inner`）：

- delta 进入内存缓冲，按 200 字符或 1.0s 落一条合并 delta（`_DELTA_FLUSH_CHARS`、`_DELTA_FLUSH_INTERVAL_SECONDS`）。
- 关键事件（plan/tool_start/tool_end/evidence/verify/usage/done/error）到来前先 flush delta，并可与关键事件同事务写入。
- `delta_reset` 在重试（attempt>1）首次写事件时落一条，避免两次文本拼接。
- 结束时 `flush_delta(force=True)`；异常/取消路径先落半截正文再写 error/done。
- Worker 通过 heartbeat 续租 + fencing 防止旧 Worker 污染新持有者（`test_worker_heartbeat_fence.py`）。

解耦不重写以上语义，只把它归入 Agent Service，并把「写 API 表」改为「写 Agent DB + 由 API 回拉」。

## 四、当前阶段与后续

- [x] 阶段 0：源码分析、表归属、服务契约、迁移计划（本文档组）。
- [x] 阶段 1：内部 Agent HTTP API + AgentClient + SSE 代理（仍单库），移除 API→Agent import 与 API 直读 Agent 表。
- [x] 阶段 2：AgentState / 记忆迁到 Agent DB（`conversation_memories`），历史消息按需导出。（增量 A：表 + store + persist + 回填 + 乐观锁；增量 B：Worker 读 run_context、历史导出接口 + HistoryClient 按需重建、记忆处理游标；增量 C：重建失败不覆盖旧状态、pending 重试、并发版本规则与 fence 回滚测试）
- [x] 阶段 3：Agent 不再写 API 表；`run_results` + API 按 run_id 幂等回填 + 启动定时对账（仍单库）。
- [ ] 阶段 4：物理拆库（API DB / Agent DB）、独立账号与权限、独立迁移。
- [ ] 阶段 5：目录重构进 `services/*`、独立依赖与配置、Docker 三进程。
- [ ] 阶段 6：数据迁移与历史数据校验、边界测试、集成验收。

详见 `docs/migration-plan.md`。
