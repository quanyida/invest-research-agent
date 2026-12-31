# 投研 Agent 架构总览

> 状态：阶段 5 完成（目录与部署层拆分）。
> 仓库为 Monorepo，内部是两个独立业务微服务：`services/api-service` 与 `services/agent-service`；
> 共享代码只保留在 `packages/`（无数据库依赖的契约、环境读取、工具元数据）。
> 数据库已拆成两个逻辑库 `invest_api` / `invest_agent`，各自独立账号、Engine、Session、ORM Base 与迁移。

## 一、进程与数据库

| 进程 | 入口 | 端口 | 职责 | 数据库 |
|---|---|---|---|---|
| API Service | `services/api-service/api_service/main.py` | 8000 | 认证、会话/消息、用量、聊天入口、最终回答回填、SSE 代理 | 仅 `invest_api`（账号 `invest_api`） |
| Agent API | `services/agent-service/agent_service/main.py` | 8001 | 内部 HTTP API、run 创建/查询、结果与事件流（SSE Gateway） | 仅 `invest_agent`（账号 `invest_agent`） |
| Agent Worker | `services/agent-service/agent_service/worker_main.py` | 无 | 消费队列、执行 Chat/Research、写 `session_events` 与 `run_results` | 仅 `invest_agent` |

Agent API 与 Agent Worker 属于同一个 Agent Service，分进程部署、共享 Agent DB；SSE Gateway 不是独立微服务。

两个库可以同属一个 PostgreSQL 实例（本地默认 `127.0.0.1:55432`），但：

- `api_service/infrastructure/database/session.py`：`api_engine` / `ApiSessionLocal` / `api_session_scope` / `api_tenant_scope` / `api_session_token_scope`。
- `agent_service/infrastructure/database/session.py`：`agent_engine` / `AgentSessionLocal` / `agent_session_scope` / `agent_tenant_scope`。
- `api_service/infrastructure/database/models.py`：`ApiBase` + `tenants/users/sessions/conversations/messages/feedback/usage_daily`。
- `agent_service/infrastructure/database/models.py`：`AgentBase` + `evidence/tool_calls/llm_calls`；`chat_runs/session_events/run_results` 及 Outbox、消费凭据、会话交接由队列与持久化模块的原生 SQL 维护。
- 迁移：`infra/sql/api/001…010`、`infra/sql/agent/001…017`；单库时代脚本归档到 `infra/sql/legacy/`。
- 两个服务的连接串互不回落 `DATABASE_URL`；`DATABASE_URL` 只作为 `scripts/migrate_split_db.py` 的迁移源库。

## 二、服务边界

**API → Agent：只走 HTTP。** API 侧只依赖 `api_service.clients.agent_client` 与 `packages.contracts`；
不 import `agent_service`，不查 `chat_runs` / `session_events`，不触碰 `run_results` / `evidence`。

**Agent → API：只按需取历史。** `agent_service.clients.history_client` 通过 API 的
`GET /internal/v1/conversations/{id}/history` 导出权威原文；交接摘要按已覆盖前缀核对，只注入最近 `HISTORY_TURNS` 轮原文。
需要摘录时使用带会话约束的 `POST /internal/v1/conversations/{id}/messages/search`，仍不访问 API DB。

**无共享表。** 两个 ORM Base 之间没有外键；Agent 审计表只保留 `tenant_id/user_id/message_id` 冗余列。
仓库内不存在混合 Base，也不存在 `app/` 共享包。

## 三、依赖方向（单向）

```
API Routes -> API Application/UseCase -> API Domain
                                     -> API Infrastructure(API DB)
                                     -> AgentClient(HTTP) -> Agent Service

Agent API Routes -> Agent Application -> Agent Domain
                                     -> Agent Infrastructure(Agent DB, queue, events, llm)
Agent Worker      -> Agent Application
Agent SSE Gateway -> Agent event read service (run_queue)
```

- Domain 不依赖 FastAPI / SQLAlchemy Session / HTTP Client。
- 两服务之间只通过 `packages/contracts` 的 DTO + HTTP 通信。
- 禁止跨服务相对导入、禁止共享 ORM Model / Repository / Session / Engine。
- `packages/` 只允许无数据库依赖的定义；架构测试会拒绝 `sqlalchemy` / `psycopg` / `fastapi` / `agentscope`。

## 四、目录结构

```
services/
  api-service/
    api_service/
      api/routes/          # auth, catalog, chat, conversations, usage, internal_history
      api/dependencies.py
      application/services/# message_state, submission_recovery, result_reconciliation
      domain/              # message_status, message_text
      infrastructure/database/  # models.py, session.py
      clients/agent_client/     # client.py
      core/                # config, security, health
      main.py
    Dockerfile  pyproject.toml
  agent-service/
    agent_service/
      api/internal.py      # 内部 run / result / events / history 接口
      sse/gateway.py       # 游标解析、回放、追尾（LISTEN 唤醒 + 轮询兜底）
      sse/listener.py      # PostgreSQL LISTEN run_events（独立连接、断线退避）
      application/dispatchers/
      domain/events.py
      agents/              # agentscope_runtime, capability, run_context, context, verify ...
      skills/              # 声明式 HTTP 操作、调用审计
      infrastructure/
        database/          # models.py, session.py
        queue/run_queue.py
        events/persist.py
        llm/client.py
      worker/runner.py
      main.py              # 只挂内部 API + health，不启动 Worker
      worker_main.py       # 独立 Worker 进程入口
    Dockerfile  Dockerfile.worker  pyproject.toml
packages/
  contracts/               # 纯 DTO / 枚举 / SSE 帧
  env.py                   # 无 DB 依赖的环境读取
  citations.py             # 纯函数引用工具
  tool_meta/               # 工具元数据（无 DB / 无服务依赖）
deploy/
  docker-compose.yml       # api / agent-api / agent-worker / postgres / redis
  env/                     # api.env.example, agent.env.example
infra/sql/{api,agent,legacy}/
scripts/  tests/  docs/  static/  skills/
```

## 五、Agent 执行内核（保持不变，仅换归属）

运行结果的事务边界、原生摘要持久化和记忆投递见 [RunCompleted Outbox](architecture/run-completed-outbox.md)。

Chat 与 Research 共用一条执行流（`agent_service/worker/runner.py`）：

- delta 进入内存缓冲，按字符阈值或最大时间间隔合并落一条 delta。
- 关键事件（plan/tool_start/tool_end/evidence/verify/usage/done/error）到来前先 flush delta，并可与关键事件同事务写入。
- `delta_reset` 在重试（attempt>1）首次写事件时落一条，避免两次文本拼接。
- 定稿经 Guard 局部修复后写入结果。修复时用 delta_reset 和 delta 同步正文，done.answer 为准。异常残稿不进入成功历史。用户取消时在 Agent 库内撤销租约并写入 delta_reset 和 cancelled 终态事件。
- Worker 通过 heartbeat 续租 + fencing 防止旧 Worker 污染新持有者（`test_worker_heartbeat_fence.py`）。

解耦不重写以上语义，只把它归入 Agent Service，并把「写 API 表」改为「写 Agent DB + 由 API 回拉」。

SSE 追尾路径：

- `session_events` 上的语句级触发器（`010_session_events_notify.sql`）在插入事务提交时
  `pg_notify('run_events', run_id)`；一次批量 INSERT 只发一条，payload 只有 run_id。
- Agent API 进程常驻一个 `LISTEN` 连接（`sse/listener.py`），收到通知后唤醒对应 Gateway 协程。
- 通知只是加速：Gateway 被唤醒后仍按 `run_id + after_seq` 回表读取，通知丢失/重复不影响事件完整性；
  LISTEN 断开时按 `EVENT_POLL_FALLBACK_SECONDS`（默认 1s）轮询兜底，并指数退避重连。
- Worker 的 `sweep()` 与 claim 轮询解耦，按 `RUN_SWEEP_INTERVAL_SECONDS`（默认 5s）执行；
  过期事件清理仍按 `EVENT_PURGE_INTERVAL_SECONDS`（默认 600s）。
- Worker 收到 SIGTERM 后停止 claim，在 `WORKER_SHUTDOWN_GRACE_SECONDS`（默认 20s）内等待
  在途任务收尾；超时才取消，未完成的 run 继续由 lease/sweep/fencing 安全接管。
  Compose 的 agent-worker.stop_grace_period 设为 30s，大于默认宽限期，避免容器先 SIGKILL。

## 七、会话上下文与长期记忆

### 跨 Run 交接

API DB 保存全部原始对话；Agent DB 只维护一份会话级 Markdown Handoff Summary。前台 Agent 从已提交并核对有效的摘要与最近 `HISTORY_TURNS` 轮原文启动；长期记忆单独加载。压缩由当前运行的 AgentScope 2.0.12 Agent 原生完成，Middleware 验证权威原文前缀，并用 Run 租约与 CAS 提交后才继续。RunCompleted 只投递长期记忆，不再生成摘要；没有第二套摘要、分段、总览或摘要搜索。

细节见 [RunCompleted Outbox 与交接摘要](architecture/run-completed-outbox.md)。下方四层是独立长期记忆体系，与会话交接无关。

长期记忆由独立的 `services/memory-service` 承担，按 Anthropic《The components of agent memory》做成四层：

| 层 | 存在哪里 | 实现 |
|---|---|---|
| L1 原文 | 只在 `api_db.messages` | 记忆库不留副本，也没有指针表（`mem_turns`、`transcript_refs` 均已删除） |
| L2 记忆条目 | 记忆库 `memory_items_v3` + `memory_events_v3` | `logical_key + version` 追加式，旧版本 superseded 仍可审计 |
| L3 知识页 | 记忆库 `knowledge_nodes_v3` / `knowledge_documents_v3` / `knowledge_edges_v3` / `knowledge_evidence_v3` | dreaming 生成的 Wiki 式主题页、版本与关系 |
| L4 注入上下文 | 不落表 | `POST /v3/context` 按 query + task_type + 预算动态取少量 L2/L3 |

向量模型是 `Qwen3-Embedding-8B`：服务端返回 4096 维，本地截断并重新归一化到 1024 维，库内统一 1024 维 pgvector。

写入链路：

![记忆写入链路：两条执行路径到 memory_extract](assets/memory-write-path.png)

普通聊天和深研在结果持久化成功后由 RunCompleted 的独立 Memory 订阅调用 `HTTP POST /turns`。记忆服务不再写任何会话索引，只用 `request_id` 建一个幂等键就投递
`memory_extract` 作业；原文由作业运行时按 `request_id` 回 API 读，抽取看到的是完整原文而不是截断副本。

作业队列与 dreaming：

![V3 作业队列与 dreaming 流转](assets/memory-job-worker.png)

Worker 按 1.5 秒轮询 `memory_jobs_v3`、每次领一条。`memory_extract` 抽取 L2 后自动投递 `dream_candidate`；
dreaming 从 `dreaming_cursors_v3.last_event_id` 之后的事件开始，回读原文核验 L2（keep / fix / retract），
更新 L3 页面与关系后推进游标；仍有未消费事件时投递 `dream_reconcile`。作业失败按退避重试，超过上限进 `dead`。

> 图一里「写入 transcript_refs」这一步已于 2026-12-14 删除：那张表只是 `request_id` 的冗余指针，
> 现在 `/turns` 只创建 `memory_extract` 作业。其余流程与当前实现一致。

Agent 侧地址由 `MEMORY_SERVICE_URL` 配置；为空时前台不召回，若 Outbox 的 Memory 订阅仍开启，则相应投递报告配置错误并重试。设计细节见 `docs/memory-v3-implementation.md`。

## 六、阶段状态

- [x] 阶段 0：源码分析、表归属、服务契约、迁移计划。
- [x] 阶段 1：内部 Agent HTTP API + AgentClient + SSE 代理，移除 API→Agent import 与 API 直读 Agent 表。
- [x] 阶段 2：Agent 状态迁到 Agent DB（随无状态改造整体下线，表已删除），历史消息按需导出。
- [x] 阶段 3：Agent 不再写 API 表；`run_results` + API 按 run_id 幂等回填 + 启动定时对账。
- [x] 阶段 4：物理拆库（`invest_api` / `invest_agent`）、独立账号与权限、独立 ORM / Engine / Session / 迁移。
- [x] 阶段 5：目录重构进 `services/*`、`packages/*`，独立配置与依赖、Dockerfile、三进程 Compose。
- [ ] 阶段 6：真实 PostgreSQL 迁移与隔离验证、E2E、恢复与并发验收。（已完成 013/014 迁移与账号隔离实测；真实 LLM E2E 待补）

详见 `docs/migration-plan.md`。

## 八、工具与 Skill 能力体系

**当前运行时（REQ-AGENT-038）：** 启用金融数据中台与动态工具后，初始化仅挂载基础工具、官方九组 Skill 元数据和 `discover_financial_tools`。不调用 AKShare 搜索或 Jev，不注册独立金融 Tool。原生 AgentScope `Skill` Viewer 按需返回指南，受限 reference 工具在当前激活域对具体 query 本地检索、分页返回精确候选（可跨组），按需读指南，不再把整个分组索引发给模型。多项明确需求可同轮发现，不新增模型选择器。Agent 仅在缺少适用工具时用已有发现能力检索；经过官方/目录契约验证，调用原有 `Toolkit.add_tool()` 注册当前 Run 的独立 FunctionTool，下一次模型请求自然获取 Schema。其他业务 Skill 及兼容 MCP 不变。详见 [Skill 驱动发现](akshare-skill-discovery.md)。

本地部署 `registry.yaml` 声明 Tool、MCP、Skill；Skill 正文独立于工具契约。API 和 Worker 共用目录及注册校验，API 只返回授权的展示字段。

聊天、深研共用 AgentScope 2.0.12 Toolkit。LocalSkillLoader 向原生 Skill Viewer 提供正文，独立 FunctionTool 用已核验参数 Schema 包装 MCP 取数。原生权限决策与 ToolMiddlewareBase 负责边界、参数校验、预算、超时、同轮去重及审计。SSE 与证据沿用原有事件链，未配置的数据源不假装可用。

记忆主动检索通过 Memory Service 和 API Service 内部 HTTP 完成，模型无法指定租户和用户。记忆不进入公开证据。自动画像、上下文装配与异步写入独立运行。发布与回退见 [接入指南](http-skills.md)。
