# 服务间契约（Agent 内部 HTTP API）

> 状态：阶段 5。API Service 通过 `AgentClient`（`api_service/clients/agent_client/client.py`）调用 Agent Service；
> Agent 运行在独立进程并只连接 `invest_agent`，API 只连接 `invest_api`，两侧不共享 ORM / Session / 表。
> 所有请求必须携带 `X-Internal-Token`，并用 `X-Tenant-Id` / `X-User-Id` 透传租户与用户；
> 请求体里的 `tenant_id`/`user_id` 必须与请求头一致，否则 403。

## 鉴权与错误码

| HTTP | code | 场景 |
|---|---|---|
| 401 | `UNAUTHORIZED` | 缺少或错误的 `X-Internal-Token` |
| 400 | `BAD_SCOPE` | 缺少或非法的租户/用户头 |
| 400 | `BAD_CURSOR` | 历史导出游标不属于该会话 |
| 403 | `SCOPE_MISMATCH` | 请求头与请求体的租户/用户不一致 |
| 400 | `IDEMPOTENCY_MISMATCH` | `Idempotency-Key` 与 `request_id` 不一致 |
| 409 | `CONVERSATION_BUSY` | 同会话已有活跃 run（`chat_runs_one_active`） |
| 409 | `RUN_CREATION_NOT_ALLOWED` | 当前消息状态不允许按指定原因新建 run |
| 404 | `NOT_FOUND` | run/message 不存在或不属于当前租户 |

## 一、端点

### 创建 Chat / Research Run

`POST /internal/v1/chat-runs`
`POST /internal/v1/research-runs`

请求头：`Idempotency-Key: <request_id>`（必须与请求体的 `request_id` 相同）。

```json
{
  "tenant_id": "uuid",
  "user_id": "uuid",
  "conversation_id": "uuid",
  "message_id": "uuid",
  "request_id": "uuid",
  "creation_reason": "new_turn|regenerate|user_retry",
  "question": "string",
  "turn": 3,
  "client_request_id": "string|null"
}
```

- `run_id` 由 Agent Service 在入队时生成，只存在于 Agent DB；API 和前端不生成、保存或传递它。
- 同一 `request_id` 再次提交返回既有 run（`idempotent=true`），不会重复入队。
- `creation_reason=new_turn` 仅用于尚无 run 的新消息（新问题、编辑追加、继续对话）；
  `user_retry` 仅用于失败/取消后的用户主动重试；`regenerate` 仅用于完整回答后的重新生成。
- Worker 自动重试只复用原 run 并增加 `attempt`；执行异常只写失败终态；SSE 重连只回放，均不调用创建接口。
- 一条 `message_id` 可以对应多个 run；API 只按消息查询最新一次尝试。
- 不传历史消息：正常聊天由 Agent 从自己的记忆恢复；历史只在记忆初始化/重建时
  经 API 内部历史导出接口按需获取（阶段 2 增量 B 已实现）。
- `turn` 与 `question` 一并写入 `chat_runs`，Worker 起跑时不再回查 `messages`。

返回：

```json
{"message_id":"uuid","status":"queued","idempotent":false}
```

### 按消息查最新 Run

`GET /internal/v1/runs/by-message/{message_id}` —— 返回最新一次尝试；不存在时 404。
API 会话列表用它判断 pending 消息是否还有对应任务。

### 失效会话记忆（已下架）

2026-12-01 起该接口连同会话删除功能一并移除：`POST /internal/v1/conversations/{conversation_id}/memory/invalidate`
不再存在，`AgentClient.invalidate_memory`、`MemoryInvalidateRequest/Response`、
`conversation_memories.memory_epoch` 围栏和 `conversations.deleted_at` 均已删除。
摘要重建期的派生条目失效仍保留在 Agent 内部（`invalidate_summary_items`），不对外暴露。

以下为下架前的契约，仅作历史记录：

API Service 在软删除会话并提交后调用，将对应 `conversation_memories` 标记为 DIRTY；
记忆不存在或不可解析时直接返回成功（下一次使用本来就会重建）。

```json
{"reason": "conversation_deleted"}
```

返回：

```json
{"invalidated": true}
```

- 行存在时在 `FOR UPDATE` 下写回 DIRTY 并递增 `agent_state_version`，使在途 Worker 的乐观保存失败，避免旧 ACTIVE 状态覆盖失效标记。
- 通知失败不阻塞删除；下一次使用该会话时 `AgentScopeRunner.stream()` 会因非 ACTIVE 状态触发重建。
### 批量查询证据

`GET /internal/v1/evidence?message_ids=<uuid,uuid,...>`

- `message_ids` 为逗号分隔的 UUID；非法 UUID 返回 `400 BAD_MESSAGE_ID`。
- 只返回当前租户/用户可见的证据，按 `(message_id, seq)` 组织。
- 供 API 渲染历史消息引用，不暴露 Agent 执行明细。

```json
{"items":[{"id":"uuid","message_id":"uuid","seq":1,"tool":"ifind_news",
           "server":"ifind","args":{},"fetched_at":"2026-01-01T12:00:00Z",
           "payload":{},"facts":[],"channel":"ifind","source_title":"...","source_url":"..."}]}
```

### 查询最终结果

`GET /internal/v1/runs/by-message/{message_id}/result`

```json
{"run_id":"uuid","request_id":"uuid","status":"done|degraded|failed|error|cancelled",
 "answer":"完整正文（含引用标记）",
 "message_id":"uuid","run_type":"chat|research",
 "usage":{"tool_calls":6,"llm_calls":4,"prompt_tokens":1200,
           "completion_tokens":800,"elapsed_ms":42000},
 "meta":{},"turn":3,"artifact_id":null,"error":null,
 "result_ready":true}
```

- 结果来自 Agent DB 的 `chat_runs + run_results`，按 `message_id` 选取最新 run，不再读 API 侧 `messages`。
- API 写回前校验结果中的 `request_id` 与消息当前 `request_id` 一致，旧 attempt 的迟到结果不能覆盖新重试。
- `result_ready=false`：run 已到终态但 `run_results` 尚未写入；此时 `answer` 为空，
  API 只能把 `queued` 推进到 `running`，不能把消息标成完成。
- `status=degraded` 表示有可用回答但执行降级；`chat_runs.status` 只有
  `done|failed|cancelled`，消息级 `degraded` 由 `run_results.status` 保留。

### 订阅事件（SSE）

`GET /internal/v1/runs/by-message/{message_id}/events?after_seq=0`

- 只订阅该消息最新一次 run；不会把同一消息多个 run 的 delta/done 混在一起。
- `text/event-stream`；首帧 `meta`，随后按 `session_events.id` 升序输出。
- 每帧带 `id:` 作为游标；支持 `Last-Event-ID` 与 `after_seq`（取较大值）。
- 历史 `chat` run 且游标为 0 时，只回放最后一条 `snapshot` 及其后事件；新 run 没有
  snapshot，从 0 开始按 delta 回放。
- 终态 `done`/`error` 后关流；`EVENT_TAIL_TIMEOUT_SECONDS` 到点也会关流，
  由前端带 `Last-Event-ID` 重连续看。
- 追尾等待优先由 PostgreSQL `LISTEN run_events` 唤醒（事件插入提交时触发器只通知
  `run_id`）；通知缺失或 LISTEN 断开时按 `EVENT_POLL_FALLBACK_SECONDS`（默认 1s）
  回表轮询，事件完整性不依赖通知。

### 研究报告

`GET /internal/v1/reports/{artifact_id}` —— **尚未实现**。当前代码库没有 report/artifact
表，阶段 2/后续建表后再补契约，不提前伪造接口。

## 二、API Service 内部接口（Agent -> API）

### 导出已完成历史

`GET /internal/v1/conversations/{conversation_id}/history`

Agent 只在记忆初始化、损坏或缺口重建时调用；正常对话不经过这里。

请求头：

- `X-Internal-Token: <AGENT_INTERNAL_TOKEN>`
- `X-Tenant-Id: <tenant_id>`
- `X-User-Id: <user_id>`

查询参数：

| 参数 | 说明 |
|---|---|
| `after_message_id` | 可选，上一页最后一条消息 ID；按 `(created_at, role, id)` 稳定游标继续 |
| `exclude_request_id` | 可选，排除当前轮请求，避免把正在执行的 turn 当历史 |
| `limit` | 默认 200，范围 1..500 |

只返回 `role in ('user','assistant')` 且 `status in ('done','degraded')` 的消息，按
`created_at, role(user 在前), id` 升序。游标不属于该会话时返回 `400 BAD_CURSOR`。

```json
{
  "items": [
    {"message_id":"uuid","role":"user","content":"Q1","status":"done",
     "turn":null,"created_at":"2026-01-01T12:00:00Z"},
    {"message_id":"uuid","role":"assistant","content":"A1","status":"done",
     "turn":1,"created_at":"2026-01-01T12:00:01Z"}
  ],
  "next_after_message_id": "uuid|null",
  "has_more": false
}
```

## 三、幂等与对账

- 创建 run：`request_id` 唯一 + `Idempotency-Key`；HTTP 超时后可用同一键重试。
- 结果查询：按 `message_id` 可重复读取最新尝试；Agent 完成而 API 暂不可用时结果不丢。
- 最终回答：Agent 只写 `run_results`；API 按 `message_id` 查询，并校验 `request_id` 后幂等回填 `messages`，
  重复回填返回 False，`usage_daily` 只在消息真正推进时累加一次。
- 失败态：`failed` / `error` / `cancelled` 走统一失败 payload，保留 `run_type` 等展示元数据；
  公开输出过滤历史 Run ID，用户可从消息级 SSE 回放已生成的部分。
- 对账补偿：API 启动 `_reconcile_loop()`，默认每 30s 调用 **API DB 本地函数**
  `pending_reconcile_messages()`（`infra/sql/api/007_reconcile.sql`）扫描未终态消息，再通过
  `pending_orphan_messages()`（`infra/sql/api/010_orphan_reconcile.sql`）检查超时 running 消息。
  两个函数 owner 均为 `invest_auth`，仅授予 `invest_api`；Agent 不可用或 Run 仍存在时跳过，
  只有 Agent 确认 Run 不存在才标记 `CHAT_ORPHANED`。GET 与 SSE 读路径不触发对账。
- 状态写入：助手 Message 的 `status` / `submission_status` 统一经
  `application/services/message_state.py` 应用，`domain/message_status.py` 只做纯状态转换；
  所有异步写回都校验 `request_id`，旧 attempt 的迟到事件不能覆盖新 attempt。

## 四、边界规则

- API Service 不 import Agent 业务模块；Agent Service 不 import API 业务模块。
- 只共享 `packages/contracts`（DTO / SSE 帧），其中不含 DB / ORM / 业务逻辑。
- 任一服务重启不破坏另一服务数据：结果按 `message_id` 可回拉，SSE 断开不影响后台执行。