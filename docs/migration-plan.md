# 微服务解耦迁移计划

> 基线：271 passed；阶段 1 完成后 280 passed；阶段 2 增量 A 后 285 passed。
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
- `run_worker.load_chat_run` 仍直接读 `messages`。
- `persist.persist_turn` 仍写 `messages` / `conversations`。
- `/internal/v1/reports/{artifact_id}` 未实现（当前没有 report/artifact 表）。

## 阶段 2：AgentState / 记忆迁到 Agent DB（进行中）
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

### 增量 B（待做）
1. 移除 `run_worker.load_chat_run`、`history_context.load_history_turns` 对 `messages` 的直接查询。
2. 新增 API 历史导出接口（内网鉴权、分页、`message_id` 游标），只在记忆初始化/重建时调用。
3. 记忆重建幂等：临时状态成功后原子替换；同一 conversation 串行或按 turn/消息序号校验。
4. 用 `last_processed_message_id` 记录已处理游标，避免重复写入同一轮。

## 阶段 3：Agent 不再写 API 表
1. `persist.py` 只写 Agent DB（run result、evidence、tool/llm 审计、AgentState）。
2. API 新增结果对账 Worker：按 `run_id` 拉 `result` 并幂等回填 `messages`。
3. 保留「Agent 完成、API 暂时不可用」不丢结果的路径；重复回填幂等。
4. 孤儿消息处理：Agent 不可用时跳过，不误杀执行中的任务（阶段 1 已按此实现）。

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
- 本仓库无 apply_patch，改动经脚本 / WriteAllText 写入，需注意编码。