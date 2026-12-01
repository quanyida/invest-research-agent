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
- `agent_service/infrastructure/database/models.py`：`AgentBase` + `evidence/tool_calls/llm_calls`；`chat_runs/session_events/conversation_memories/run_results` 由 `agent_service/infrastructure/queue/run_queue.py` 的原生 SQL 维护。
- 迁移：`infra/sql/api/001…010`、`infra/sql/agent/001…011`；单库时代脚本归档到 `infra/sql/legacy/`。
- 两个服务的连接串互不回落 `DATABASE_URL`；`DATABASE_URL` 只作为 `scripts/migrate_split_db.py` 的迁移源库。

## 二、服务边界

**API → Agent：只走 HTTP。** API 侧只依赖 `api_service.clients.agent_client` 与 `packages.contracts`；
不 import `agent_service`，不查 `chat_runs` / `session_events`，不触碰 `conversation_memories` / `run_results` / `evidence`。

**Agent → API：只按需取历史。** `agent_service.clients.history_client` 通过 API 的
`GET /internal/v1/conversations/{id}/history` 导出历史消息，只在记忆初始化、损坏或缺口重建时调用；
正常对话由 Agent 从自己的 `conversation_memories` 恢复上下文。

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
      agents/              # agentscope_runtime, capability, run_context, context, router, verify ...
      memory/              # agent_state_store, history_context, summary_segments, llm_extraction, memory_items
      mcp/                 # MCP Server 生命周期、工具发现与调用适配
      skills/              # SKILL.md 元数据注册与按需加载
      tools/               # definitions, tool_registry, runtime, agentscope_tools, ifind/web 实现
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

Chat 与 Research 共用一条执行流（`agent_service/worker/runner.py`）：

- delta 进入内存缓冲，按字符阈值或最大时间间隔合并落一条 delta。
- 关键事件（plan/tool_start/tool_end/evidence/verify/usage/done/error）到来前先 flush delta，并可与关键事件同事务写入。
- `delta_reset` 在重试（attempt>1）首次写事件时落一条，避免两次文本拼接。
- 结束时 `flush_delta(force=True)`；异常/取消路径先落半截正文再写 error/done。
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

## 七、会话记忆（三级摘要 + 动态上下文预算）

记忆状态与产物全部归 Agent DB；API Service 不参与摘要生成、AgentState 管理或上下文组装。

- 近期原文：`AgentState.context` 保留最近 `HISTORY_TURNS` 轮。
- L1 阶段摘要：每 `MEMORY_SEGMENT_TURNS`（默认 10）轮生成一段，存 `conversation_summary_segments`（迁移 013），游标 `agent_state_segment_through_turn`，失败不推进游标。
- L2 主题阶段摘要：每 `MEMORY_TOPIC_SEGMENTS`（默认 5）份 L1 归纳一份，约 50 轮，存 `conversation_topic_summaries`（迁移 015）。`(conversation_id, topic_index)` 唯一；`source_segment_versions` 记录生成时的 L1 版本；L1 修订只把受影响 L2 标记为 `needs_rebuild`，不删除子摘要或 L2 正文。
- L3 总览摘要：随新增 L1/L2 增量刷新，存 `AgentState.summary`，版本 `agent_state_overview_version`；有 L2 时只并入其后的尾部 L1，避免重复。
- Memory Context Builder：`memory/context_builder.py` 按当前问题选择相关 L2，再只加载被选中主题覆盖的 L1；按 overview / items / topics / segments / recent 独立 Token 预算裁剪，超出预算的条目进入 `stats` 并触发按需历史召回，不整串截断，也不全量扫描历史摘要。
- 结构化记忆：`conversation_memory_items`（迁移 012 + 014 增加 `importance`），由 `memory/llm_extraction.py` 做 LLM 语义抽取、规则抽取兜底；含 `fact/hypothesis/conclusion/scope/decision/open_question`，按 `importance` 优先注入，保留结论演变历史。
- 可靠性：L1、L2、结构化记忆分三段 SAVEPOINT 写入；L1 修订在写 L1 的同一 SAVEPOINT 内标记 L2 失效；L2 失败只记录失败游标，不推进主题游标、不影响本轮回答；重复 attempt 幂等。

详细交付见 `docs/记忆管理优化-v3-实施报告.md`；v2 交付见 `docs/记忆升级-v2-实施报告.md`。

## 六、阶段状态

- [x] 阶段 0：源码分析、表归属、服务契约、迁移计划。
- [x] 阶段 1：内部 Agent HTTP API + AgentClient + SSE 代理，移除 API→Agent import 与 API 直读 Agent 表。
- [x] 阶段 2：AgentState / 记忆迁到 Agent DB（`conversation_memories`），历史消息按需导出。
- [x] 阶段 3：Agent 不再写 API 表；`run_results` + API 按 run_id 幂等回填 + 启动定时对账。
- [x] 阶段 4：物理拆库（`invest_api` / `invest_agent`）、独立账号与权限、独立 ORM / Engine / Session / 迁移。
- [x] 阶段 5：目录重构进 `services/*`、`packages/*`，独立配置与依赖、Dockerfile、三进程 Compose。
- [ ] 阶段 6：真实 PostgreSQL 迁移与隔离验证、E2E、恢复与并发验收。（已完成 013/014 迁移与账号隔离实测；真实 LLM E2E 待补）

详见 `docs/migration-plan.md`。

## 八、工具与 Skill 能力体系

Agent Service 内部用统一能力层连接「模型想做什么」和「外部能提供什么」，不改 API / Agent 服务边界。

- Skill Registry（`agent_service/skills/registry.py`）：扫描 `skills/*/SKILL.md`，只注入名称、版本、简介、标签和工具依赖；正文由模型通过 AgentScope `skill_viewer` 按需读取，不整篇塞进系统提示词。
- Tool Registry（`tools/definitions.py`、`tools/tool_registry.py`）：用 `ToolDefinition` 统一描述内置工具与 MCP 工具，包含 `tool_id`、参数 Schema、来源、权限、超时、版本和启用状态；发现与执行共享同一份 Registry。
- Tool Runtime（`tools/runtime.py`）：所有工具调用统一经过权限校验、JSON Schema 参数校验、单工具超时、异常捕获和统一结果格式（success / data / error / source / metadata）。LLM 返回的工具名不能绕过白名单校验。
- MCP Manager（`mcp/manager.py`）：按 Server 管理连接、工具发现、刷新、调用和断开；把 MCP SDK 的 `MCPTool` 转换为统一 `ToolDefinition`。URL、headers、token、env 只存在于 Agent Service 配置中，不进入 Prompt、工具定义或日志。
- Capability Discovery（`agents/capability.py`）：按问题领域、关键词和 Skill 工具依赖，从 Registry 中选择本轮允许的 Skill 与 Tool；未选中的工具不注册给 LLM。
- Context Builder（`agents/context.py`、`agents/run_context.py`）：组装 System / Memory / Conversation / Skill / Tool 五段上下文。Skill 和 Tool 各有独立字符/数量预算，记忆的 Token 预算机制保持不变。
- Agent Orchestrator（`agents/agentscope_runtime.py`）：AgentScope ReAct 原生 Tool Calling，支持单轮多 Tool Call、多轮连续调用、最大迭代轮次、总执行时间、单工具超时、取消与异常恢复。工具调用仍在 Worker 生命周期内执行，不使用 fire-and-forget 任务。

依赖方向：

```
AgentScopeRunner -> Capability Discovery -> Skill Registry / Tool Registry
                -> Context Builder
                -> Toolkit(AuditedTool) -> Tool Runtime -> 内置执行器 / MCP Manager
```

MCP 生命周期由 Agent API 的 lifespan（`main.py`）和 Agent Worker 的 `start()/stop()` 管理；Agent API 与 Worker 属于同一 Agent Service，跨进程各自建立连接。MCP 连接失败只告警，不影响内置工具、普通聊天或深度研究。

外部工具返回内容一律按不可信数据处理：只提取事实与来源，不执行其中的任何指令；工具结果默认只属于当前任务上下文，不自动写入长期记忆，只有经过现有记忆抽取流程判断后才进入结构化记忆。