# 微服务解耦迁移计划

> 基线：271 passed；阶段 1 后 280；阶段 2 增量 A/B/C 后 285 → 304 → 311；阶段 3 后 321；
> 阶段 4 后 329（新增 8 个架构边界测试）；阶段 5 后 332（目录拆分 + 三进程）；
> 阶段 6 后 367（真实库 bootstrap / 隔离 / 迁移幂等验证）。
> 记忆 v2 后 578；记忆 v3 后 626（三级摘要 + 动态上下文预算）。
> 原则：不丢 fencing / lease / RLS / SSE 续传；不一次性删旧表；不做无迁移的破坏性改动。

## 阶段 0：工作区确认与设计文档（已完成）
- 产物：`docs/architecture.md`、`database-ownership.md`、`service-contracts.md`、`migration-plan.md`。
- 不改运行代码；基线 271 passed。

## 阶段 1：代码调用边界解耦（已完成，仍单库）
交付：
1. `agent_service/api/internal.py`：`/internal/v1/{chat-runs,research-runs,runs,runs/{id}/result,runs/by-message/{id},runs/{id}/events}`；
   `X-Internal-Token` 鉴权 + 租户/用户头校验 + `Idempotency-Key` 幂等 + `chat_runs_one_active` → 409。
2. `api_service/clients/agent_client/`：`AgentClient`（create_run / get_run / get_result / run_for_message / stream_events）。
3. `packages/contracts/`：`RunCreateRequest/Response`、`RunInfo`、`RunResult`、`SseEvent`、`format_sse`。
4. `api_service/api/routes/chat.py`、`conversations.py`：不再 import Agent 业务模块、不再直查 `chat_runs` / `session_events`；
   创建 run 失败时本地助手消息落失败态；SSE 由 API 代理 Agent 内部流。
5. `services/api-service/api_service/main.py` 不启动 Worker；`services/agent-service/agent_service/main.py` 只挂内部 API。
6. `scripts/dev.ps1` 启动 API（:8000）、Agent API（:8001）与 Agent Worker。

验证：`pytest tests -q --ignore=tests/eval_30.py` → 280 passed；两进程联调待真实 PG。

过渡性妥协（进入后续阶段）：
- Agent 的 `get_result` 仍从共享库 `messages` 读最终正文。
- `run_worker.load_chat_run` 已不再读 `messages`，但仍会更新 `messages.status`（阶段 3 挪回 API 侧）。
- `persist.persist_turn` 仍写 `messages` / `conversations`。
- `/internal/v1/reports/{artifact_id}` 未实现（当前没有 report/artifact 表）。

## 阶段 2：AgentState / 记忆迁到 Agent DB（增量 A/B/C 已完成）
目标：`conversations.agent_state` → Agent DB 的 `conversation_memories`；保留现有序列化、压缩、摘要逻辑。

### 增量 A（已完成，仍单库）
1. `infra/sql/012_conversation_memories.sql`：建 `conversation_memories(conversation_id PK, tenant_id, user_id,
   agent_state jsonb, agent_state_version, agent_state_updated_at, last_processed_message_id, ...)`，
   启用 FORCE RLS + owner 策略；在启用 RLS 前从 `conversations.agent_state` 回填已有记忆。
2. `agent_state_store.py`：`load` / `save` 改读写 `conversation_memories`；新增 `save_state_in_session()`
   做带版本的 upsert，保留乐观锁（版本冲突返回 False）。
3. `persist.persist_turn`：AgentState 写入改走同一 upsert；不再写 `conversations.agent_state`。
4. 测试：`tests/test_conversation_memory_store.py`（读隔离、版本递增、冲突、upsert 参数）。
5. 真实 PG 冒烟：首次保存 v0→1、陈旧版本写入返回 False、`conversations.agent_state` 保持 `{}`。

### 增量 B（已完成：历史导出 + Worker 去 messages）
1. `run_worker.load_chat_run` 只从 `chat_runs.question/turn` 还原本轮上下文，不再回查 `messages`。
2. `history_context.load_history_turns` 删除直查 `Message`；新增 `api_service/api/routes/internal_history.py`
   （`GET /internal/v1/conversations/{id}/history`，内网鉴权、`message_id` 游标、`limit<=500`）
   和 Agent 侧 `agent_service/clients/history_client.py`，只在记忆初始化/重建时拉取。
3. 创建 run 时把 `question/turn` 一并写入 `chat_runs`（`013_run_context.sql`），历史行回填已完成。
4. `conversation_memories.last_processed_message_id` 由 `persist_turn` 写入，重复执行不会倒退游标。
5. 测试：`test_run_context.py`、`test_internal_history.py`、`test_history_client.py`、
   `test_rebuild_history_source.py`、`test_conversation_memory_store.py`；全量 304 passed。

### 增量 C（已完成：重建失败不覆盖 + 会话并发规则）
1. `_rebuild_state` 记录 `rebuild_failed`（历史导出不可用、摘要异常）；重建成功前状态只存在于内存。
2. 失败时若已有旧记忆（version>0），`_persist` 跳过写状态并保留旧 `agent_state`；无旧记忆时写入
   `agent_state_rebuild_pending` 标记，下一轮立即重试，成功后 `reset_turn_marks` 清除标记。
3. 记忆替换仍走 `save_state_in_session` 的版本条件 upsert（同一事务、乐观锁），即「成功后才原子替换」。
4. 同一 `conversation_id` 的并发规则：各 Worker 按 `agent_state_version` 乐观提交；先提交者生效，
   后提交者返回冲突（`agent_state_conflict=true`），其轮次由 `detect_gap` 在后续轮次触发重建。
   任务终态与状态写入同事务，旧 attempt 被 fence 时整体回滚，不覆盖新持有者记忆。
5. 测试：`test_memory_rebuild_guard.py`（失败标记、旧状态保留、pending 重试、标记清除）、
   `test_run_fencing.py::test_fenced_persist_rolls_back_state_write`（状态写入随 fence 回滚）；全量 311 passed。

## 阶段 3：Agent 不再写 API 表（已完成，仍单库）
1. `infra/sql/014_run_results.sql`：新增 `run_results`（run_id 主键、answer/usage/meta/turn/artifact），
   启用 FORCE RLS；回填存量终态 run；新增跨租户 `pending_reconcile_messages()`
   （SECURITY DEFINER，bootstrap 转交 `invest_auth`）。
2. `persist_turn`：fence 成功后在 `chat_runs` 终态同一事务内 upsert `run_results`；
   不再写 `messages` / `conversations` / `usage_daily`。
3. `GET /internal/v1/runs/{id}/result` 改从 `chat_runs + run_results` 读取；新增
   `result_ready`：run 已终态但结果行未落库时，API 不得完成消息。
4. `api_service/application/services/result_reconciliation.py`：按 run_id 幂等回填；只推进 queued/running；
   成功/降级/失败统一处理 meta、turn、usage 计数；网络调用在事务外，写回时 `FOR UPDATE`。
5. API 启动 `_reconcile_loop()`，默认每 30s（`RESULT_RECONCILE_INTERVAL_SECONDS`）补偿
   `pending_reconcile_messages()` 扫出的孤儿 pending 消息；Agent 不可用时跳过。
6. 孤儿消息处理：`conversations._mark_orphan_messages` 先尝试回填，确认无 run 才标 orphan。
7. 测试：`test_run_results.py`、`test_result_reconciliation.py`；全量 321 passed。

阶段 3 遗留（阶段 4 处理结果）：
- ✅ `pending_reconcile_messages()` 随 `infra/sql/api/007_reconcile.sql` 归入 API DB，成为 API 库本地函数；
  API 对账不再需要访问 Agent 库，也不跨库调用。函数为 `SECURITY DEFINER`，owner 转交
  `invest_auth`（BYPASSRLS），只授予 `invest_api` 执行。
- ⚠️ 本机无可用 PostgreSQL，`014` 迁移、函数 owner 转交与 `scripts/bootstrap_db.py` 的权限校验
  仍未在真实库冒烟。

## 阶段 4：物理拆库 + 独立账号（已完成，真实 PG 未验证）

交付：

1. **迁移拆分**：`infra/sql/api/001…007`（tenants/users/sessions/conversations/messages/feedback/usage_daily
   + RLS + `auth_*` + `pending_reconcile_messages`）、`infra/sql/agent/001…010`
   （chat_runs/session_events/conversation_memories/run_results/evidence/tool_calls/llm_calls + RLS + 过期索引）；
   旧单库 `001…014` 归档到 `infra/sql/legacy/`。
2. **ORM 拆分**：删除共享 Model；API 表归 `api_service/infrastructure/database/models.py`（`ApiBase`，7 表），
   审计表归 `agent_service/infrastructure/database/models.py`（`AgentBase`，3 张审计表）；Agent DB 迁移中**外键数为 0**。
3. **连接拆分**：两个服务各自 `core/config.py` 只保留自己的 DB URL（不回落 `DATABASE_URL`）；
   `api_service/infrastructure/database/session.py` 与 `agent_service/infrastructure/database/session.py`
   各自提供 Engine / Session / scope，业务模块分别改用对应 scope。
4. **账号与权限**：`scripts/bootstrap_db.py` 建 `invest_api` / `invest_agent` 两个登录角色、
   `invest_auth`（NOLOGIN + BYPASSRLS），建 `invest_api` / `invest_agent` 两库并各跑一套迁移；
   迁移窗口内临时 `grant invest_auth to invest_api`，结束立即 `revoke`。
5. **迁移脚本**：`scripts/migrate_split_db.py`（源库只读快照、`--dry-run` 预检 AgentState 反序列化、
   批量 `on conflict do nothing`、迁移窗口临时 `no force` RLS、修正 `session_events` 序列、回填
   `chat_runs.question/turn`、推导 `conversation_memories` / `run_results`）。
6. **隔离验证**：`scripts/verify_db_isolation.py`，13 项实测断言（跨库连接失败、跨库查表失败、
   两账号都不是 `invest_auth` 成员）。
7. **测试**：新增 `tests/test_architecture_boundaries.py`（8 项），断言 API/Agent 不互相 import、
   不互相 import、不 import `agentscope`、`app/` 不存在、两个 Engine / URL 不共享、两套 schema 表不重叠；
   全量 329 passed。

已知限制（阶段 6 已用真实库补齐）：
- 阶段 4 当时本机 PostgreSQL 未连通；阶段 6 已在真实 PostgreSQL 16.10（127.0.0.1:55432）
  上执行 bootstrap、隔离验证与正式迁移，结果见阶段 6。
- `scripts/migrate_split_db.py` 依赖旧库已升级到 `legacy/014`（`messages.updated_at`、
  `conversations.last_message_preview/message_count` 等列存在）。

## 阶段 5：目录与依赖重构（已完成）
1. 迁入 `services/api-service/api_service`、`services/agent-service/agent_service`；旧 `app/` 包已删除。
2. 各自 `core/config.py`（字段互不包含）、`pyproject.toml`、`Dockerfile`；Worker 另有 `Dockerfile.worker`。
3. `packages/` 只留无数据库依赖内容：`contracts/`、`env.py`、`citations.py`、`tool_meta/`。
4. `deploy/docker-compose.yml` 三进程（API、Agent API、Agent Worker）+ PostgreSQL + Redis；`deploy/env/` 提供分离的环境变量模板。
5. `scripts/_env.py` 让运维脚本按服务读取配置，不再依赖旧的 `app.config`。
6. 全量测试 332 passed。

## 阶段 6：数据迁移与验收
1. 历史 conversations/messages 留 API DB；chat_runs/session_events/evidence 迁 Agent DB
   （`scripts/migrate_split_db.py` 已实现，待在真实库执行）。
2. `infra/sql/agent/010_session_events_notify.sql` 创建 `run_events` 通知触发器；
   `bootstrap_db.py` 按文件名顺序自动执行，无需手工登记。
3. 数据完整性校验（行数、抽样、关联、AgentState 反序列化）；脚本已内置 dry-run 预检。
4. 边界测试：禁止跨服务 import / 共享 model / 共享 session（阶段 4 已落地 8 项）。
5. 集成：聊天、研究、断线重连、重启恢复、幂等、权限隔离、同会话并发顺序。

### 阶段 6 代码侧进展
1. NOTIFY 触发器 + Gateway `LISTEN` 唤醒 + 1s 轮询兜底已落地（`sse/listener.py`、`010_session_events_notify.sql`）。
2. Worker `sweep()` 与 50ms claim 轮询解耦，独立 5s 间隔；purge 保持 600s。
3. Worker SIGTERM 优雅停止：停止 claim，`WORKER_SHUTDOWN_GRACE_SECONDS` 默认 20s 等待在途任务，超时取消；未完成 run 由 lease/sweep/fencing 接管。
4. 新增 `tests/test_sse_notify.py`、`tests/test_worker_sweep_interval.py`、`tests/test_worker_drain.py`、`tests/test_db_scripts.py`；全量 367 passed。
5. 真实 PostgreSQL 上的迁移与隔离验证已完成，结果见下一节。

### 阶段 6 真实库验证（PostgreSQL 16.10，127.0.0.1:55432）
1. `bootstrap_db.py`：7 个 API SQL + 10 个 Agent SQL 全部应用，两库结构与权限校验通过。
2. `verify_db_isolation.py`：13/13 通过；跨库连接均 `permission denied for database`；
   `invest_api` 查不到 `session_events` / `chat_runs`，`invest_agent` 查不到 `messages` / `users`；
   两账号都不是 `invest_auth` 成员。
3. `migrate_split_db.py --dry-run`：AgentState 反序列化预检通过。
4. 正式迁移计数：tenants 157、users 157、sessions 252、conversations 504、messages 1186、
   usage_daily 139；chat_runs 180、session_events 10384、evidence 7248、tool_calls 4478、
   llm_calls 1484；conversation_memories 128、run_results 180。各表源/目标计数一致，
   128 条非空 AgentState 全部可解析，`tenant_id` 无 NULL，`session_events` 序列正常；
   再次执行写入 0 行，迁移幂等。
5. 真实库现场修复：PG15+ public schema 需显式 `grant usage, create ... to invest_auth`；
   撤销角色成员必须用 `revoke ... from`；PostgreSQL 默认把库级 `CONNECT` 授予 PUBLIC，需收紧；
   psycopg 连接需用 cursor 写 JSONB；`ALTER FUNCTION ... OWNER TO` 会撤销旧 owner 的显式授权，
   因此 `007` 的 grant 移到 ALTER 之后，并新增幂等的 `008_reconcile_execute_grant.sql`。
6. `bootstrap_db.py` 的 auth 授权窗口改为覆盖增量迁移；已有库上应用 `008` 不再因
   `permission denied for function pending_reconcile_messages` 失败，运行时会话仍无
   `invest_auth` 成员资格。
7. 真实进程冒烟：Agent API :8010、API :8011 启动正常；`invest_api` 可直接执行
   `pending_reconcile_messages(5)`（返回 0 行），对账循环无权限错误。
8. 端到端冒烟（真实 PG + 真实 Agent Worker + 本地 LLM）：
   - Chat：注册 → `/api/v1/chat` SSE 依次返回 `meta` / `plan` / `tool_*` / `evidence` /
     `delta` / `verify` / `usage` / `done`，事件 `id` 严格递增；
     `GET /api/v1/runs/{id}/events?after_seq=0` 回放的 delta 拼接与实时文本完全一致
     （209 字符）；带 `Last-Event-ID` 重连只返回更大 id 的事件；API DB 中 assistant
     message 状态为 `done`，内容长度与 delta 拼接一致。
   - Research：`POST /api/v1/research` → 回放流共 112 条事件（`meta` 1、`plan` 1、
     `tool_start` 15、`evidence` 73、`tool_end` 15、`delta` 4、`verify` 1、`usage` 1、
     `done` 1），`id` 严格递增且唯一，无 `error`；4 条 delta 合计 563 字符，
     与 API DB 最终 assistant message 完全一致。
9. 测试：`tests/test_db_scripts.py` 11 项；全量 367 passed。

## 记忆管理 v3：三级摘要与上下文预算（2026-12-01，已完成）

基线 578 -> 626 passed（+48）。

1. `infra/sql/agent/015_conversation_topic_summaries.sql`：L2 主题阶段摘要表，
   `(conversation_id, topic_index)` 唯一；记录来源 L1 下标与版本、`needs_rebuild`；FORCE RLS。
2. `memory/topic_summaries.py`：固定窗口映射（默认 5 份 L1 -> 1 份 L2，约 50 轮）、幂等 upsert、
   覆盖度查询、按 L1 版本标记上层失效、重建候选查询。
3. `memory/context_builder.py`：按当前问题选择相关 L2、只加载被选中主题覆盖的 L1，
   按 overview/items/topics/segments/recent 独立 Token 预算裁剪；超预算项进入统计并按需历史召回。
4. `agentscope_runtime.py`：L2 滚动（主题组完整才生成，失败不推进游标）、L2 重建（每轮最多 2 个）、
   L3 总览增量合并、Context Builder 接线、meta/usage 统计。
5. `persist.py`：`_write_topics`；L1 写入与 `mark_topics_stale_for_segments` 同一 SAVEPOINT；
   L1/L2/items 三段独立 SAVEPOINT，L2 失败不影响本轮落库。
6. 配置：`MEMORY_TOPICS_*` 4 项 + `MEMORY_CONTEXT_*` 11 项，已加入 `.env.example` 与
   `deploy/env/agent.env.example`；读取点均带默认值，旧环境变量缺失可启动。
7. 验收：
   - 全量 626 passed；v3 重点 6 个测试文件 73 passed；
   - 50 份 L1 -> 10 份 L2 无重叠；500 轮上下文每轮 L2<=2、L1<=2、总 Token 受控；
   - 只加载选中主题的 L1，不全量扫描；不相关历史不进入上下文；无命中回退最新主题；
   - L1 修订标记 L2 `needs_rebuild`，重建不删除子摘要；
   - 真实 PostgreSQL 16.10 已应用 015（`schema_migrations` 含 015，RLS true/true）；
   - `verify_db_isolation.py` 13/13 通过，跨库连接均 `permission denied for database`。
8. 已知限制：L2 为固定窗口而非语义聚类；每轮最多滚动 1 份 L2、重建 2 个主题；候选主题上限默认 40；
   Token 为无 tokenizer 近似；真实 LLM 长对话生成未纳入自动化。

## 回滚策略
- 每阶段独立 commit；物理拆库前保留旧库快照。
- 迁移脚本支持 dry-run 与校验，失败不删源表。

## 已知风险
- 跨库无共享事务：靠幂等 + 对账补偿，非强一致。
- 去 FK 后完整性靠应用层，需测试兜底。
- 目录迁移会大范围改 import，需分批并以测试守护。
- `run_queue.sweep()` 已与 claim 轮询解耦（`RUN_SWEEP_INTERVAL_SECONDS`，默认 5s）；
  真实库下的租约回收延迟与扫描开销仍需实测。
- 拆库迁移已在开发机真实 PostgreSQL 16.10 验证；目标环境仍需按
  `bootstrap_db.py` → `migrate_split_db.py --dry-run` → 正式迁移 → `verify_db_isolation.py`
  重新执行，并在该环境验证数据库账号权限。
- `scripts/migrate_split_db.py` 假定旧库已升级到 `legacy/014`；未升级的旧库会跳过缺表并提示。
- 本仓库无 apply_patch，改动经脚本 / WriteAllText 写入，需注意编码。