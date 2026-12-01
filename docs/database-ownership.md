# 数据库归属与隔离

## 一、表归属清单

### API DB：`invest_api`

- 连接账号：`invest_api`（只能连 `invest_api`）
- Engine / Session：`api_service/infrastructure/database/session.py::api_engine` / `ApiSessionLocal`
- ORM Base：`api_service/infrastructure/database/models.py::ApiBase`
- 迁移：`infra/sql/api/001…011`（011 移除已废弃的 `conversations.deleted_at`）

| 表 | 说明 | RLS |
|---|---|---|
| `tenants` | 租户 | FORCE |
| `users` | 用户 | FORCE |
| `sessions` | 登录会话令牌（按 token_hash 策略） | FORCE |
| `conversations` | 会话（含列表摘要列 `last_message_preview` / `message_count`；`agent_state*` 仅保留历史回填） | FORCE |
| `messages` | 用户/助手消息（最终回答正文、status、`request_id`、`updated_at`） | FORCE |
| `feedback` | 用户反馈 | FORCE |
| `usage_daily` | 每日用量（提问/工具/LLM/token，token 与延迟为 bigint） | FORCE |

另有两个跨租户扫描函数：`pending_reconcile_messages(p_limit)` 与
`pending_orphan_messages(p_limit, p_threshold_seconds)`。两者均为 `SECURITY DEFINER`，归
`invest_auth`（NOLOGIN + BYPASSRLS）所有，只授予 `invest_api` 执行权；后者使用
`FOR UPDATE SKIP LOCKED` 扫描长时间停留且已确认投递的 running 消息。它们是 API 库内部实现，不跨库调用。

用户侧任务展示所需的最小关联（message_id、artifact_id、message status）保存在
`messages.meta` / `messages.status`；`run_id` 只保存在 Agent DB，公开输出会过滤历史残留。

Agent 需要历史消息时，不直连 API DB，而是通过 `GET /internal/v1/conversations/{id}/history`
导出接口按需分页获取；只在记忆初始化/损坏重建时调用。

### Agent DB：`invest_agent`

- 连接账号：`invest_agent`（只能连 `invest_agent`）
- Engine / Session：`agent_service/infrastructure/database/session.py::agent_engine` / `AgentSessionLocal`
- ORM Base：`agent_service/infrastructure/database/models.py::AgentBase`
- 迁移：`infra/sql/agent/001…015`（010 为 `run_events` 通知触发器，011 为按消息查最新 run 的索引，012 为结构化记忆条目表，013 为阶段摘要 L1，014 为记忆条目 `importance`，015 为主题阶段摘要 L2）

| 表 | 说明 | 实现 | RLS |
|---|---|---|---|
| `chat_runs` | Run + 队列（lease/attempt/worker_id/run_type/request_id/`question`/`turn`） | 原生 SQL（`run_queue.py`） | 无（查询必须显式带 `tenant_id`） |
| `session_events` | 执行事件（delta/snapshot/tool/evidence/verify/usage/done/error，含 `expires_at`）；插入提交时触发器 `pg_notify('run_events', run_id)` | 原生 SQL | FORCE |
| `conversation_memories` | 会话记忆 / AgentState（`agent_state`、版本、`last_processed_message_id`） | 原生 SQL（`agent_state_store.py`） | FORCE |
| `conversation_summary_segments` | L1 阶段摘要（`segment_index`、轮次范围、`summary_version`、来源消息/run） | 原生 SQL（`summary_segments.py`） | FORCE |
| `conversation_memory_items` | 结构化长期记忆条目（hypothesis/conclusion/scope/open_question/decision，含状态、来源锚点与 `dedupe_key`） | 原生 SQL（`memory_items.py`） | FORCE |
| `conversation_topic_summaries` | L2 主题阶段摘要（`topic_index`、L1 范围、来源版本、`needs_rebuild`） | 原生 SQL（`topic_summaries.py`） | FORCE |
| `run_results` | 终态最终结果（answer / usage / meta / turn / artifact_id） | 原生 SQL（`persist.py`） | FORCE |
| `evidence` | 证据 | ORM / 原生写入 | FORCE |
| `tool_calls` | 工具调用审计 | ORM | FORCE |
| `llm_calls` | LLM 调用审计 | ORM | FORCE |

Agent DB 的 10 张业务表**没有任何外键**：`conversation_id` / `message_id` 只是业务关联 ID，
完整性由写入方保证。Research Plan / Report / Artifact 目前存于 evidence/state，尚未单独建表。

### 混放问题的解决状态（阶段 5）

- ✅ ORM 已拆分：API 表归 `api_service/infrastructure/database/models.py::ApiBase`，审计表归
  `agent_service/infrastructure/database/models.py::AgentBase`，两者互不 import，也不共享 Engine / Session。
- ✅ 跨库外键已移除：`tool_calls` / `llm_calls` / `evidence` 只保留 `tenant_id/user_id/message_id`
  冗余列；测试断言 Agent 迁移中 `foreign key` 出现次数为 0。
- ✅ 队列/事件仍由原生 SQL 维护（不在 ORM Base 内），但已整体归入 Agent DB。
- ✅ 记忆写入 `conversation_memories`；`conversations.agent_state*` 仅为迁移兼容列，Agent 不再读写。
- ✅ 结果写入 `run_results`，由 API 按 `message_id` 查询最新尝试并幂等回填；`run_id` 只留在 Agent DB。
- ✅ 目录已拆到 `services/api-service` 与 `services/agent-service`；旧的共享 `app/` 包已删除，
  由 `tests/test_architecture_boundaries.py` 守护边界。

### 记忆写入一致性规则（阶段 2 增量 C）

1. 重建成功前状态只在内存中；写库仍走 `agent_state_version` 条件 upsert，成功才替换正式记忆。
2. 历史导出或摘要失败时：有旧记忆（version>0）则本轮不写、保留旧 `agent_state`；无旧记忆则写入
   `agent_state_rebuild_pending`，下一轮强制重试。
3. 同一 `conversation_id` 并发执行时按版本乐观提交：先提交者生效，冲突方返回 `agent_state_conflict`，
   其轮次由 `detect_gap` 在后续轮次触发重建。第一版不引入会话级分布式锁。
4. 任务终态、证据与记忆写入在同一事务；旧 attempt 被 fencing 拒绝时整体回滚，包括记忆更新。
5. 三级摘要 v3：L1 按窗口独立落库；L2 以 `(conversation_id, topic_index)` 唯一约束幂等 upsert；L1 修订与受影响 L2 的 `needs_rebuild` 标记在同一 SAVEPOINT；L2 重建只覆盖正文，不删除子摘要；L2 失败不推进 `agent_state_topic_through_segment`。

### 结果交付与回填（阶段 3）

1. Agent 只写 Agent DB：`persist_turn` 在 `chat_runs` fence 成功后，同一事务 upsert `run_results`；
   `status` 保留消息级 `done` / `degraded`，而 `chat_runs.status` 只有 `done` / `failed` / `cancelled`。
2. API 通过 `GET /internal/v1/runs/by-message/{message_id}/result` 取最新尝试结果；
   `result_ready=false` 表示 run 已终态但结果行未落库，API 不得据此完成消息。
3. 回填前校验 `RunResult.request_id == Message.request_id`，旧 attempt 的迟到结果直接忽略；
   重复回填返回 False，`usage_daily` 只在消息真正推进时累加一次。
4. 失败态（`failed` / `error` / `cancelled`）走统一 `apply_failed_status`，保留 `run_type` 等展示元数据；
   公开 JSON 与 SSE 会过滤历史 `run_id` / `previous_run_id`，SSE 仍可从消息级路由回放。
5. API 启动后每 `RESULT_RECONCILE_INTERVAL_SECONDS`（默认 30s）扫描仍停在 `queued` / `running` 的消息补偿；
   Agent 不可用时跳过，不误删用户消息。


## 二、隔离要求（阶段 4 已落实）

1. API Service 连接串只允许访问 API DB：`API_DATABASE_URL`，账号 `invest_api`。
2. Agent API / Agent Worker 只允许访问 Agent DB：`AGENT_DATABASE_URL`，账号 `invest_agent`。
3. 不共享 Engine / Session / ORM Model / Repository：`api_engine` vs `agent_engine`、
   `ApiBase` vs `AgentBase`，会话工厂各自绑定。
4. 禁止跨库查询、跨库外键、跨库视图：Agent DB 外键数为 0，API DB 只引用自身表。
5. 两个数据库使用独立账号；跨库连接与跨库查表都必须失败。
6. 第一版同一 PostgreSQL 实例（`127.0.0.1:55432`），但 `invest_api` 与 `invest_agent` 是两个逻辑库。
7. 两个连接串**不回落** `DATABASE_URL`；后者仅作为 `migrate_split_db.py` 的源库入口。

## 三、外键处理结果（阶段 4）

| 原 FK | 处理 |
|---|---|
| `tool_calls(tenant_id,message_id) -> messages` | 已删除 DB 外键，保留 `tenant_id/user_id/message_id` 列值 |
| `llm_calls(tenant_id,message_id) -> messages` | 已删除 DB 外键 |
| `evidence(tenant_id,message_id) -> messages` | 已删除 DB 外键 |
| `feedback.message_id -> messages` | 保留在 API DB（同库内引用） |
| `chat_runs` / `session_events` 对 messages | 从未建跨库外键；仅弱关联 ID |

## 四、权限验证与迁移

### 权限验证

```powershell
.\.venv\Scripts\python.exe scripts\verify_db_isolation.py
```

脚本会实测 13 项断言，任一失败即以非 0 退出：

- `invest_api` 连接 `invest_agent` 失败；`invest_agent` 连接 `invest_api` 失败；
- `invest_api` 在 API 库查 `session_events` / `chat_runs` 失败（表不存在）；
- `invest_agent` 在 Agent 库查 `messages` / `users` 失败（表不存在）；
- 两个账号都不是对方库的所有者，也不是 `invest_auth` 的成员（防止 `SET ROLE` 绕过 RLS）。

> 本机当前没有可用的 PostgreSQL（`127.0.0.1:55432` 认证失败），该脚本尚未在真实库执行；
> 上面的隔离结论来自迁移文件、bootstrap 逻辑与架构测试，**未声称已实测通过**。

### 从旧单库迁移

```powershell
.\.venv\Scripts\python.exe scripts\migrate_split_db.py --dry-run
.\.venv\Scripts\python.exe scripts\migrate_split_db.py
```

- 源库默认 `DATABASE_URL`，只读 + `repeatable read` 快照；
- API 表：`tenants/users/sessions/conversations/messages/feedback/usage_daily`；
- Agent 表：`chat_runs/session_events/evidence/tool_calls/llm_calls`，并由旧数据推导
  `conversation_memories` / `run_results`；
- 插入全部 `on conflict do nothing`，可重复执行；迁移窗口内临时 `no force` RLS，结束恢复 `force`；
- 迁移后修正 `session_events.id` 序列，并按 `messages` 回填 `chat_runs.question/turn`。
