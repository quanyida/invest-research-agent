# 微服务解耦迁移计划

> 基线：271 passed；阶段 1 完成后 280 passed；阶段 2 增量 A 后 285 passed；增量 B 后 304 passed；增量 C 后 311 passed；阶段 3 后 321 passed。
> 原则：不丢 fencing / lease / RLS / SSE 续传；不一次性删旧表；不做无迁移的破坏性改动。

## 阶段 0：工作区确认与设计文档（已完成）
- 产物：`docs/architecture.md`、`database-ownership.md`、`service-contracts.md`、`migration-plan.md`。
- 不改运行代码；基线 271 passed。

## 阶段 1：代码调用边界解耦（已完成，仍单库）
交付：
1. `app/agent/internal_api.py`：`/internal/v1/{chat-runs,research-runs,runs,runs/{id}/result,runs/by-message/{id},runs/{id}/events}`；
   `X-Internal-Token` 鉴权 + 租户/用户头校验 + `Idempotency-Key` 幂等 + `chat_runs_one_active` → 409。
2. `app/clients/agent_client/`：`AgentClient`（create_run / get_run / get_result / run_for_message / stream_events）。
3. `packages/contracts/`：`RunCreateRequest/Response`、`RunInfo`、`RunResult`、`SseEvent`、`format_sse`。
4. `app/api/chat.py`、`conversations.py`：不再 import `app.agent.*`、不再直查 `chat_runs` / `session_events`；
   创建 run 失败时本地助手消息落失败态；SSE 由 API 代理 Agent 内部流。
5. `app/api_main.py` 不再启动 Worker；`app/agent_service_main.py` 挂内部 API + Worker。
6. `scripts/dev.ps1` 同时启动 API（:8000）与 Agent（:8001）。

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
2. `history_context.load_history_turns` 删除直查 `Message`；新增 `app/api/internal_history.py`
   （`GET /internal/v1/conversations/{id}/history`，内网鉴权、`message_id` 游标、`limit<=500`）
   和 Agent 侧 `app/agent/history_client.py`，只在记忆初始化/重建时拉取。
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
4. `app/api/result_reconciliation.py`：按 run_id 幂等回填；只推进 queued/running；
   成功/降级/失败统一处理 meta、turn、usage 计数；网络调用在事务外，写回时 `FOR UPDATE`。
5. API 启动 `_reconcile_loop()`，默认每 30s（`RESULT_RECONCILE_INTERVAL_SECONDS`）补偿
   `pending_reconcile_messages()` 扫出的孤儿 pending 消息；Agent 不可用时跳过。
6. 孤儿消息处理：`conversations._mark_orphan_messages` 先尝试回填，确认无 run 才标 orphan。
7. 测试：`test_run_results.py`、`test_result_reconciliation.py`；全量 321 passed。

阶段 3 遗留（阶段 4 必须处理）：
- 仍单库：`pending_reconcile_messages()` 是共享库内函数，不是 Agent 内部 HTTP；拆库后必须改为
  内部 API，或由 API DB 自身维护待对账索引。
- 本机无 PostgreSQL，`014` 迁移与函数 owner 转交未做真实冒烟。

## 阶段 4：物理拆库 + 独立账号
1. `infra/sql` 拆成 API / Agent 两套迁移。
2. 去掉跨库外键（tool_calls / llm_calls / evidence → messages）。
3. `invest_api` / `invest_agent` 两个账号，实测互访被拒。
4. `API_DATABASE_URL` / `AGENT_DATABASE_URL` 分离；独立 Engine / Session / Base / Repository。

## 阶段 5：目录与依赖重构
1. 迁入 `services/api-service`、`services/agent-service`。
2. 各自 `pyproject.toml`、`config.py`、`Dockerfile`、`Dockerfile.worker`。
3. `packages/contracts` 只留 DTO / 枚举 / SSE。
4. `deploy/docker-compose.yml` 三进程（API、Agent API、Agent Worker）。

## 阶段 6：数据迁移与验收
1. 历史 conversations/messages 留 API DB；chat_runs/session_events/evidence 迁 Agent DB。
2. 数据完整性校验（行数、抽样、关联、AgentState 反序列化）。
3. 边界测试：禁止跨服务 import / 共享 model / 共享 session。
4. 集成：聊天、研究、断线重连、重启恢复、幂等、权限隔离、同会话并发顺序。

## 回滚策略
- 每阶段独立 commit；物理拆库前保留旧库快照。
- 迁移脚本支持 dry-run 与校验，失败不删源表。

## 已知风险
- 跨库无共享事务：靠幂等 + 对账补偿，非强一致。
- 去 FK 后完整性靠应用层，需测试兜底。
- 目录迁移会大范围改 import，需分批并以测试守护。
- 阶段 3 的对账扫描直接调用共享库函数，阶段 4 拆库时必须替换。
- `run_queue.sweep()` 仍随 50ms 轮询每轮执行，高频轮询下的开销待后续单独评估。
- 本仓库无 apply_patch，改动经脚本 / WriteAllText 写入，需注意编码。