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
  "run_id": "uuid",
  "question": "string",
  "turn": 3,
  "client_request_id": "string|null"
}
```

- `run_id` 由 API 预先生成，Agent 以它作为 run 主键。
- 同一 `request_id` 再次提交返回既有 run（`idempotent=true`），不会重复入队。
- 不传历史消息：正常聊天由 Agent 从自己的记忆恢复；历史只在记忆初始化/重建时
  经 API 内部历史导出接口按需获取（阶段 2 增量 B 已实现）。
- `turn` 与 `question` 一并写入 `chat_runs`，Worker 起跑时不再回查 `messages`。

返回：

```json
{"run_id":"uuid","message_id":"uuid","status":"queued","idempotent":false}
```

### 查询 Run 状态

`GET /internal/v1/runs/{run_id}`

```json
{"run_id":"uuid","tenant_id":"uuid","user_id":"uuid","conversation_id":"uuid",
 "message_id":"uuid","run_type":"chat|research",
 "status":"queued|running|done|failed|cancelled",
 "attempt":1,"error_code":null,"error_message":null}
```

### 按消息查 Run

`GET /internal/v1/runs/by-message/{message_id}` —— 返回同上；不存在时 404。
API 会话列表用它判断 pending 消息是否还有对应任务。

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

`GET /internal/v1/runs/{run_id}/result`

```json
{"run_id":"uuid","status":"done|degraded|failed|error|cancelled",
 "answer":"完整正文（含引用标记）",
 "message_id":"uuid","run_type":"chat|research",
 "usage":{"tool_calls":6,"llm_calls":4,"prompt_tokens":1200,
           "completion_tokens":800,"elapsed_ms":42000},
 "meta":{},"turn":3,"artifact_id":null,"error":null,
 "result_ready":true}
```

- 结果来自 Agent DB 的 `chat_runs + run_results`，不再读 API 侧 `messages`。
- `result_ready=false`：run 已到终态但 `run_results` 尚未写入；此时 `answer` 为空，
  API 只能把 `queued` 推进到 `running`，不能把消息标成完成。
- `status=degraded` 表示有可用回答但执行降级；`chat_runs.status` 只有
  `done|failed|cancelled`，消息级 `degraded` 由 `run_results.status` 保留。

### 订阅事件（SSE）

`GET /internal/v1/runs/{run_id}/events?after_seq=0`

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
- 结果查询：按 `run_id` 可重复读取；Agent 完成而 API 暂不可用时结果不丢。
- 最终回答：Agent 只写 `run_results`；API 按 `run_id` 幂等回填 `messages`，重复回填返回 False，
  `usage_daily` 只在消息真正推进时累加一次。
- 失败态：`failed` / `error` / `cancelled` 走统一失败 payload，保留 `run_id` / `run_type`，
  用户可从历史 SSE 回放已生成的部分。
- 对账补偿：API 启动 `_reconcile_loop()`，默认每 30s 调用 **API DB 本地函数**
  `pending_reconcile_messages()`（`infra/sql/api/007_reconcile.sql`，owner `invest_auth`，
  仅授予 `invest_api`）扫出仍停在 `queued` / `running` 的消息；Agent 不可用时跳过，不误删用户消息。
  拆库后该函数仍留在 API 库，Agent 不参与跨租户扫描，也不再跨库调用。

## 四、边界规则

- API Service 不 import Agent 业务模块；Agent Service 不 import API 业务模块。
- 只共享 `packages/contracts`（DTO / SSE 帧），其中不含 DB / ORM / 业务逻辑。
- 任一服务重启不破坏另一服务数据：结果按 `run_id` 可回拉，SSE 断开不影响后台执行。