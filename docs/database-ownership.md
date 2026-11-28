# 数据库归属与隔离

## 一、表归属清单

### API DB（API Service 唯一事实来源）

| 表 | 说明 |
|---|---|
| `tenants` | 租户 |
| `users` | 用户 |
| `sessions` | 登录会话令牌 |
| `conversations` | 会话 |
| `messages` | 用户/助手消息（含最终回答正文、status） |
| `feedback` | 用户反馈 |
| `usage_daily` | 每日用量（提问/工具/LLM/token） |

用户侧任务展示所需的最小关联（run_id、artifact_id、message status）保存在 `messages.meta` / `messages.status`，不复制 Agent 执行明细。

Agent 需要历史消息时，不直连 API DB，而是通过 `GET /internal/v1/conversations/{id}/history` 导出接口按需分页获取；只在记忆初始化/损坏重建时调用。

### Agent DB（Agent Service 唯一事实来源）

| 表 | 说明 | 现状 |
|---|---|---|
| `chat_runs` | Run + 队列（lease/attempt/worker_id/run_type/claim_at）+ 本轮 `question/turn` | 原生 SQL（`run_queue.py`，`013_run_context.sql`） |
| `session_events` | 执行事件（delta/snapshot/tool/evidence/verify/usage/done/error） | 原生 SQL |
| `conversation_memories` | 会话记忆 / AgentState（`agent_state`、版本、`last_processed_message_id`） | 阶段 2 新增（`012_conversation_memories.sql`） |
| `evidence` | 证据 | ORM |
| `tool_calls` | 工具调用审计 | ORM |
| `llm_calls` | LLM 调用审计 | ORM |
| `run_results` | 终态最终结果（answer / usage / meta / turn / artifact_id）+ 租户级 RLS | 阶段 3 新增（`014_run_results.sql`） |
| Research Plan / Report / Artifact | 研究与产物 | 现有实现存于 evidence/state，后续建表 |

### 当前混放与冲突

- ORM 层：`app/models.py` 同一个 `Base` 同时定义 API 表与 Agent/审计表（`evidence`/`tool_calls`/`llm_calls`）。
- 外键跨库：`tool_calls`/`llm_calls`/`evidence` 现有 `FK -> messages(tenant_id,id)`。物理拆库后这些 FK 必须去掉，改为应用层冗余 `tenant_id/user_id/message_id` 且不建 DB 外键。
- 队列/事件：`chat_runs`、`session_events` 由原生 SQL 定义，未纳入 ORM Base。
- 记忆：阶段 2 起 AgentState 写入 `conversation_memories`；`conversations.agent_state` 仅保留回填的历史数据，不再由 Agent 写入。
- 结果：阶段 3 起 `run_worker` / `persist_turn` 不再写 `messages` / `conversations` / `usage_daily`；最终回答落 `run_results`，由 API 按 `run_id` 幂等回填。

### 记忆写入一致性规则（阶段 2 增量 C）

1. 重建成功前状态只在内存中；写库仍走 `agent_state_version` 条件 upsert，成功才替换正式记忆。
2. 历史导出或摘要失败时：有旧记忆（version>0）则本轮不写、保留旧 `agent_state`；无旧记忆则写入
   `agent_state_rebuild_pending`，下一轮强制重试。
3. 同一 `conversation_id` 并发执行时按版本乐观提交：先提交者生效，冲突方返回 `agent_state_conflict`，
   其轮次由 `detect_gap` 在后续轮次触发重建。第一版不引入会话级分布式锁。
4. 任务终态、证据与记忆写入在同一事务；旧 attempt 被 fencing 拒绝时整体回滚，包括记忆更新。

### 结果交付与回填（阶段 3）

1. Agent 只写 Agent DB：`persist_turn` 在 `chat_runs` fence 成功后，同一事务 upsert `run_results`；
   `status` 保留消息级 `done` / `degraded`，而 `chat_runs.status` 只有 `done` / `failed` / `cancelled`。
2. API 通过 `GET /internal/v1/runs/{run_id}/result` 取结果；`result_ready=false` 表示 run 已终态
   但结果行未落库，API 不得据此完成消息。
3. 回填只推进 `queued` / `running` 的消息；重复回填返回 False，`usage_daily` 只在消息真正推进时累加一次。
4. 失败态（`failed` / `error` / `cancelled`）走统一 `apply_failed_status`，并保留 `run_id` / `run_type`，
   SSE 回放仍可从历史事件恢复。
5. API 启动后每 `RESULT_RECONCILE_INTERVAL_SECONDS`（默认 30s）扫描仍停在 `queued` / `running` 的消息补偿；
   Agent 不可用时跳过，不误删用户消息。


## 二、目标隔离要求

1. API Service 连接串只允许访问 API DB。
2. Agent API / Agent Worker 只允许访问 Agent DB。
3. 不共享 Engine / Session / ORM Model / Repository。
4. 禁止跨库查询、跨库外键、跨库视图。
5. 两个数据库使用独立账号，权限经实测验证。
6. 第一版可同一 PostgreSQL 实例，但必须是两个逻辑数据库。

## 三、拆库后必须处理的 FK

| 原 FK | 拆库后处理 |
|---|---|
| `tool_calls(tenant_id,message_id) -> messages` | 去掉 DB 外键，保留列值；完整性由写入方保证 |
| `llm_calls(tenant_id,message_id) -> messages` | 同上 |
| `evidence(tenant_id,message_id) -> messages` | 同上 |
| `feedback.message_id -> messages` | 留在 API DB，无需改 |
| `chat_runs`/`session_events` 对 messages | 现状弱关联；拆库后 Agent DB 内不建对 API 表的外键 |

## 四、权限验证方法

- 用 `invest_api` / `invest_agent` 两个账号分别连接两库，断言：API 账号访问 `session_events` 被拒；Agent 账号访问 `messages` 被拒。
- 校验脚本放 `scripts/`，输出为验收证据。
