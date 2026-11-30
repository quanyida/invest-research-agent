# 投研 Agent：重试机制、请求幂等与跨服务状态一致性改造

> 历史需求文档：其中由 API/前端生成和传递 `run_id` 的描述已被后续消息级关联方案取代。
> 当前契约以 `docs/service-contracts.md` 为准：API/前端只使用 `message_id`，`run_id` 仅由 Agent Service 管理。

## 一、开发任务

请基于当前项目源码，对前端重试、API 请求幂等、Agent 任务创建、Worker 执行重试、SSE 恢复、结果回填等链路进行全面梳理和改造。

本次改造的核心目标：

1. 修复前端失败后点击「重新提问」会新增一条用户消息，而不是在原位置重试的问题。
2. 完善 API 层 client_request_id 幂等机制，重复提交应该能够返回原请求，而不是直接返回 409。
3. 修复 API 调用 Agent 超时后，可能将实际上已经创建或正在执行的 Run 错误标记为 failed 的问题。
4. 完善 API Service 和 Agent Service 之间的任务创建确认、状态恢复和异常补偿机制。
5. 完善 Reconciler，使其能够恢复投递结果未知的任务。
6. 保留现有 Worker 的 Lease、Heartbeat、Fencing、Attempt 等可靠性机制。
7. 不引入不必要的分布式事务和新的消息中间件。

**重要：这是对现有架构的增量改造，不是重新设计一套 Agent 系统。**

---

## 二、必须遵守的架构约束

当前项目采用 API Service + Agent Service + Agent Worker 的架构。

数据库职责：

- API DB：用户、会话、消息、用量等业务数据。
- Agent DB：chat_runs、session_events、run_results、conversation_memories、evidence 等 Agent 数据。

必须遵守：

1. API Service 不允许直接访问 Agent DB。
2. Agent Service 不允许直接访问 API DB。
3. 两个服务通过现有内部 HTTP API 通信。
4. Worker 继续通过现有 PostgreSQL 持久化队列执行任务。
5. SSE 继续使用现有事件持久化、回放和 Last-Event-ID 机制。
6. 保留现有数据库租户隔离、RLS 和权限控制。
7. 不要为了本次改造引入分布式事务。
8. 第一阶段暂不引入 Outbox、RabbitMQ、Kafka 或 Redis Streams。
9. 不要推翻现有 Reconciler、Worker Runner、SSE Gateway 的实现，应在现有基础上改造。
10. 不要随意修改 Agent Loop、AgentScope、工具调用和研究业务逻辑。

如果你发现现有架构与上述要求存在冲突，先分析并说明原因，再选择最小改造方案。

---

## 三、第一步：完整审计现有实现

在修改代码之前，先阅读并梳理以下文件及其关联实现。

### 前端

- static/assets/app.js
- static/assets/app.css
- static/index.html

重点检查：

- sendQuestion()
- renderRetryAction()
- lastUserQuestionFor()
- streamChat()
- resume()
- applyAgentEvent()
- pollUntilSettled()
- renderHistory()
- loadConversations()
- openConversation()
- 消息状态与 message_id、run_id 的映射关系。

当前已经确认：

renderRetryAction() 点击按钮后调用：

sendQuestion(question)

sendQuestion() 会创建新的 user message 和 assistant message，并生成新的 client_request_id。

这导致失败消息没有原地恢复。

本次必须修复这个行为。

### API Service

重点阅读：

- api_service/api/routes/chat.py
- api_service/application/services/result_reconciliation.py
- api_service/clients/agent_client/client.py
- api_service/infrastructure/database/models.py
- api_service/domain/message_status.py
- API DB 对应的 SQL Migration。

重点检查：

- ChatBody
- _prepare_turn()
- _start_turn()
- _mark_failed()
- _update_run_id()
- chat()
- research()
- Run 查询接口
- SSE 事件接口
- reconcile_message()
- reconcile_pending_results()
- pending_reconcile_messages()

### Agent Service

重点阅读：

- agent_service/api/internal.py
- agent_service/infrastructure/queue/run_queue.py
- agent_service/worker/runner.py
- agent_service/sse/gateway.py
- Agent DB 对应的 SQL Migration。

重点检查：

- _create_run()
- run_for_request()
- run_for_message()
- enqueue()
- claim()
- Lease
- Heartbeat
- Fencing
- Attempt
- Run 状态转换
- RunResult 持久化
- SSE 事件回放。

同时检查 packages/contracts 中的接口请求和响应模型。

### 测试

重点阅读已有测试：

- test_result_reconciliation.py
- test_run_fencing.py
- test_worker_heartbeat_fence.py
- test_worker_drain.py
- test_session_events_batching.py
- test_sse_notify.py
- test_architecture_boundaries.py

不要重复实现已有能力。

先输出一份简短的现状审计结果，然后开始改造，不需要等待人工确认。

---

## 四、统一任务身份模型

必须明确区分以下 ID：

| ID | 职责 |
|---|---|
| client_request_id | 前端一次用户提交的幂等标识 |
| request_id | API 向 Agent 投递任务的幂等标识 |
| run_id | Agent 实际执行任务的标识 |
| message_id | API 侧 assistant message 的标识 |
| attempt | Worker 对同一个 Run 的执行尝试次数 |

必须建立稳定映射：

client_request_id
    ↓
user_message_id
    ↓
assistant_message_id
    ↓
request_id
    ↓
run_id

要求：

1. 相同 client_request_id 不能创建新的 user message。
2. 相同 client_request_id 不能创建新的 assistant message。
3. 相同 request_id 不能在 Agent DB 创建重复 Run。
4. 网络重试必须沿用原 request_id。
5. 用户主动重新执行失败任务时，可以创建新的 Run 和 request_id，但复用原来的 user message 和 assistant message。
6. Worker 内部自动重试继续使用原 run_id，通过 attempt 区分执行次数。

检查当前数据库唯一索引是否真正覆盖租户、用户和请求范围。

必要时增加数据库约束，但不要破坏现有历史数据。

---

## 五、改造 API 层幂等机制

当前 _prepare_turn() 中，相同 client_request_id 会直接返回：

409 DUPLICATE_REQUEST

这个逻辑需要修改。

### 目标行为

当 API 收到相同 client_request_id：

1. 查询原始 user message。
2. 查询关联 assistant message。
3. 获取原 request_id、run_id。
4. 返回原 conversation_id、message_id、run_id 和当前状态。
5. 不再创建任何新消息。
6. 不再重复执行每日提问次数统计。
7. 不重复创建 Agent Run。

建议响应结构：

{
  "conversation_id": "...",
  "user_message_id": "...",
  "message_id": "...",
  "request_id": "...",
  "run_id": "...",
  "status": "running",
  "idempotent": true,
  "stream_url": "/api/v1/runs/{run_id}/events"
}

具体字段可根据现有 API Contract 调整，但必须保证前端能够恢复原任务。

### 并发要求

不能只依赖先 SELECT 再 INSERT。

两个相同 client_request_id 的请求可能并发到达。

必须利用数据库唯一约束和事务处理竞争情况：

- 一个请求成功创建。
- 另一个请求读取并返回已创建的原请求。
- 不允许重复消息。
- 不允许把正常并发竞争错误地转换为 500。

需要正确处理唯一约束冲突，并区分不同唯一索引产生的 IntegrityError。

---

## 六、修复 API 调用 Agent 的超时处理

这是本次最高优先级的可靠性问题。

当前 _start_turn() 中：

AgentServiceUnavailable

会触发：

_mark_failed(..., "failed", "AGENT_UNAVAILABLE", ...)

这个处理不正确。

HTTP 超时不代表 Agent 没有创建任务。

可能发生：

1. Agent DB 已经创建 Run。
2. Worker 已经开始执行。
3. HTTP 响应返回途中发生超时。
4. API 把 assistant message 标记为 failed。
5. Agent 仍然继续执行。

### 目标改造

区分三种情况。

**A. 明确创建成功**

Agent 返回 RunCreateResponse：

- 保存 run_id。
- 消息状态进入正常执行流程。
- 前端开始订阅 SSE。

**B. 明确创建失败**

例如明确的参数错误、权限错误、不可恢复的业务冲突：

- 按实际错误类型处理。
- 不要将所有 4xx、5xx 混为一类。
- 确定任务没有创建后，才允许标记为确定失败。

**C. 创建结果未知**

例如：

- HTTP 请求超时。
- 连接在请求发送后中断。
- Agent 已提交事务但响应丢失。
- API 无法确认 Agent 是否成功创建 Run。

这种情况下：

禁止直接将 assistant message 标记为 failed。

应该保存一个可恢复的投递状态。

可以新增 submission_unknown，或者采用独立的 submission_status 字段。

要求：

- 保留原 request_id。
- 保留原 run_id。
- 保留原 message_id。
- 保留原始任务 payload 所需的数据。
- 允许后台恢复。
- 不产生第二条用户消息。
- 不产生重复 Agent Run。

不要将 submission_unknown 和 Agent 执行失败混为一谈。

注意：submission_unknown 是投递状态，不应该直接污染 messages.status 的正常回答生命周期。优先评估使用 message.meta 或独立提交状态字段实现。

---

## 七、完善 Agent 任务确认和恢复机制

Agent Service 已经有：

- POST /internal/v1/chat-runs
- POST /internal/v1/research-runs
- GET /internal/v1/runs/{run_id}
- GET /internal/v1/runs/by-message/{message_id}
- request_id 唯一约束
- run_for_request()
- enqueue() 幂等处理

尽量复用这些接口。

### API 恢复逻辑

当 API 无法确认创建结果时：

第一步：

使用原 run_id 查询 Agent。

如果存在：

- 读取真实 Run 状态。
- 恢复 API 侧消息状态。
- 如果正在运行，恢复 SSE。
- 如果已经成功或失败，执行结果回填。

如果不存在：

第二步：

使用原 request_id、run_id、message_id 和原始 payload 再次调用创建接口。

Agent 必须依靠 request_id 唯一约束保证幂等。

如果重试时 Agent 实际上已经创建任务，则返回原任务。

第三步：

如果仍然无法确认：

- 保留未知状态。
- 记录错误和重试时间。
- 留给后台恢复机制。
- 不允许误标为确定失败。

特别注意：

查询 Run 不存在与重新创建之间可能存在竞态，必须依赖 Agent 侧的 request_id 唯一约束，而不是只依赖查询结果。

---

## 八、完善 Reconciler

当前 Reconciler 主要扫描：

queued / running

并且 reconcile_message() 会跳过其他状态。

这导致一个问题：

如果消息因 API 请求超时被标记 failed，即使 Agent 最终成功，Reconciler 也不会回填。

本次必须修复。

### 目标

Reconciler 除了处理普通结果回填，还需要能够处理投递状态未知的消息。

建议拆成两个明确职责：

1. Submission Recovery：恢复尚未确认 Agent 是否创建成功的请求。
2. Result Reconciliation：将 Agent 最终结果回填到 API DB。

可以共用现有后台调度，但代码职责必须清晰。

### Submission Recovery

处理流程：

读取 submission_unknown 消息
    ↓
获取原 request_id / run_id
    ↓
查询 Agent
    ↓
Run 存在？
    ├── 是：同步状态和结果
    └── 否：使用原 ID 幂等重新创建
              ↓
          创建成功？
          ├── 是：恢复正常状态
          └── 否：保留未知状态并退避重试

要求：

- 使用数据库行锁避免多个 API 实例同时处理同一条记录。
- 网络请求不能在持有数据库行锁的事务中执行。
- 可以使用 claim / lease / next_retry_at 机制。
- 重试必须有退避。
- 必须记录重试次数、最后错误、下次重试时间。
- 不允许后台恢复任务无限高速重试。
- 恢复任务必须支持 API 进程重启后继续工作。

### Result Reconciliation

保留现有：

- RunResult 获取。
- message 行锁。
- 幂等回填。
- usage 更新。
- conversation 更新。

同时检查：

已经存在的 failed 消息是否可能对应 Agent 实际成功的 Run。

对于历史数据，设计安全的兼容策略：

- 只有能够明确关联原 Run 的消息才允许修复。
- 不要覆盖用户主动取消或明确终态的消息。
- 不要重复计费。
- 不要把真正的 Agent 失败恢复成 running。

---

## 九、实现前端原地重试

文件：

static/assets/app.js

当前：

renderRetryAction()

点击后调用：

sendQuestion(question)

必须改为独立的 retryMessage()。

### 新的产品语义

**操作一：失败卡片点击「重试」**

这是原地重试。

要求：

- 保留原 user message。
- 保留原 assistant message。
- 不新增用户消息。
- 不新增 assistant message。
- 不创建新的 client_request_id。
- 复用原逻辑请求身份。
- 原卡片由 failed/error 恢复为 running。
- 原位置继续显示 Agent 进度。
- 继续展示新的 SSE 事件。
- 最终结果写回原 assistant message。

如果任务只是 SSE 断开，而 Agent 仍在运行，不能重新创建 Run，应直接恢复原 SSE。

如果任务确实已经终态失败，才创建新的执行尝试。

### 操作二：输入框重新发送问题

这是新建一轮对话。

要求：

- 创建新的 user message。
- 创建新的 assistant message。
- 生成新的 client_request_id。
- 创建新的 request_id 和 run_id。

### 前端实现要求

新增：

retryMessage(messageId)

renderRetryAction() 改为：

点击重试
    ↓
retryMessage(messageId)

retryMessage() 应：

1. 根据 messageId 找到原 assistant message。
2. 找到对应的原 user message。
3. 获取原 conversation_id。
4. 禁止并发重复点击。
5. 调用后端专门的重试接口。
6. 根据返回的 run_id 恢复 SSE。
7. 使用原消息对象更新 UI。
8. 失败时展示真实错误。
9. 不能通过 sendQuestion() 重新创建消息。

建议新增 API：

POST /api/v1/messages/{message_id}/retry

请求不需要前端重新提交完整问题，后端应根据原消息获取原始问题和上下文。

如果你认为现有接口契约有更好的复用方式，可以调整，但必须保证原地重试语义。

### UI 状态要求

重试期间：

- 隐藏重试按钮。
- 显示执行中状态。
- 禁止重复点击。
- 原消息内容不能错误地被清空。
- 如果原回答已有部分内容，应根据新 attempt 的事件语义决定是否清理或保留，不能混淆不同 attempt 的正文。

如果重试的是一个新的执行 attempt：

- 明确发送 delta_reset 或等效事件。
- 防止旧 attempt 的 SSE 事件混入新 attempt。
- 旧事件不能覆盖新结果。

---

## 十、设计用户主动重试与 Worker 自动重试的关系

必须明确区分：

### Worker 自动重试

同一个 Run：

run_id 不变
request_id 不变
message_id 不变
attempt 增加

沿用现有 Lease、Heartbeat、Fencing。

### 用户主动重试

同一个逻辑消息：

message_id 不变
user_message_id 不变

创建新的执行 Run：

run_id 新建
request_id 新建
attempt 从初始值开始

建议后续考虑 run_attempts 表，用于保留多次用户执行记录。

但不要为了这次改造引入过度复杂的数据模型。

如果现有 chat_runs 已经能够通过 message_id 关联多个历史 Run，可以先利用现有结构。

必须检查 Agent DB 当前 chat_runs 的唯一索引，特别是 chat_runs_one_active、request_id 唯一索引，确保新 Run 不会与旧终态 Run 冲突。

对于同一 conversation 的并发控制必须继续有效。

---

## 十一、SSE 恢复必须保持现有语义

本次不要重新设计 SSE。

保留：

- session_events 持久化。
- PostgreSQL LISTEN/NOTIFY。
- Last-Event-ID。
- after_seq。
- SSE Gateway。
- run_detached。
- 断线后重新订阅。

明确区分：

SSE 重连：继续观察同一个 Run。

任务重试：重新执行一个失败的 Run。

不能因为 SSE 连接失败就自动创建新 Run。

不能因为用户主动重试就复用已经终态失败的 Run。

不同 Run / attempt 的事件必须正确隔离。

---

## 十二、跨库事务方案

本次不引入分布式事务。

API DB 和 Agent DB 仍然使用独立事务。

采用：

- 稳定的请求 ID。
- Agent 侧 request_id 唯一约束。
- API 侧 client_request_id 幂等。
- 投递结果未知状态。
- Submission Recovery。
- Result Reconciliation。

实现最终一致性。

本次暂不引入 Outbox。

但必须保证：

API 进程在 API DB 消息提交后、调用 Agent 前崩溃，重启后仍然能够恢复未完成的投递。

不能仅依赖前端收到错误后重新提交。

请基于现有 messages 表及其 meta、后台恢复机制设计最小实现。

如果经过分析发现仅依赖当前 messages 表无法安全实现，则提出最小必要的数据库结构变更，说明原因。

---

## 十三、必须补充的测试

本次改造不能只保证正常流程通过，必须增加异常场景测试。

### API 幂等测试

1. 相同 client_request_id 重复提交，不产生重复消息。
2. 相同 client_request_id 并发提交，不产生重复消息。
3. 重复请求返回原 conversation_id、message_id 和 run_id。
4. 已成功的请求重复提交，不重新执行。
5. 已运行的请求重复提交，返回原运行状态。

### Agent 投递测试

6. Agent 创建成功，但 HTTP 响应丢失。
7. API 使用原 request_id 重试，Agent 返回原 Run。
8. Agent 尚未创建 Run，API 使用原 ID 成功补建。
9. 查询 Run 与重新创建之间发生并发竞争，不产生重复 Run。
10. Agent 返回 CONVERSATION_BUSY 时，不误标为普通服务不可用。

### Reconciler 测试

11. submission_unknown 对应的 Run 已存在，恢复正常状态。
12. submission_unknown 对应的 Run 不存在，自动重新投递。
13. Agent 暂时不可用，保留未知状态并退避。
14. API 重启后仍能恢复未完成投递。
15. 多个 Reconciler 实例不会重复处理同一条记录。
16. 已失败的历史消息不会被错误覆盖。
17. usage 不重复计费。

### 前端测试

18. 点击失败卡片重试，不新增 user message。
19. 点击失败卡片重试，不新增 assistant message。
20. 原 message_id 保持不变。
21. 原地重试后能够正确恢复 SSE。
22. 正在执行时重复点击不能重复提交。
23. SSE 断开时恢复原 Run，而不是创建新 Run。
24. 真正失败后用户主动重试，创建新 Run，但复用原消息位置。
25. 普通新提问仍然正常创建新消息。

### Worker 测试

26. Worker 原有自动重试逻辑不受影响。
27. Lease、Heartbeat、Fencing 继续有效。
28. 旧 attempt 的事件不能污染新 attempt。
29. 旧 Worker 不能写入新 attempt 的最终结果。

---

## 十四、开发过程要求

请按以下顺序实施：

第一阶段：现有代码审计和状态流转设计。

第二阶段：API 幂等机制和超时状态修复。

第三阶段：Submission Recovery 和 Reconciler 改造。

第四阶段：Agent 用户主动重试接口和多 Run 关联。

第五阶段：前端原地重试。

第六阶段：补充测试、执行完整测试集。

开发过程中：

1. 不要只修改前端按钮。
2. 不要只增加一个 retry API，而不处理后端幂等和任务状态。
3. 不要通过直接删除旧消息解决 UI 问题。
4. 不要为了让测试通过而放宽租户隔离。
5. 不要绕过 Agent Service 直接访问 Agent DB。
6. 不要破坏已有数据库 Migration。
7. 新增数据库字段或索引必须提供 Migration。
8. 保证已有历史会话和旧消息能够正常展示。
9. 对接口变更同步更新 packages/contracts。
10. 前端和后端状态语义必须保持一致。

如果发现当前某个设计与目标冲突，以最小改造方式解决，不要擅自大规模重构。

---

## 十五、最终交付要求

开发完成后，请输出：

### 1. 问题修复清单

逐项说明修复了哪些问题，以及对应文件和函数。

### 2. 架构变化

说明：

- API 请求幂等如何实现。
- Agent 创建任务如何保证幂等。
- 超时状态如何恢复。
- Reconciler 如何工作。
- 用户主动重试和 Worker 自动重试如何区分。
- SSE 如何恢复。

### 3. 数据库变化

列出新增或修改的：

- 表
- 字段
- 索引
- Migration

### 4. API 接口变化

列出新增和修改的接口、请求参数、响应结构。

### 5. 前端变化

说明失败卡片重试、新建提问、SSE 重连分别如何工作。

### 6. 测试结果

列出新增测试、执行的测试命令、通过数量和失败情况。

### 7. 未解决的问题

明确列出仍然存在的风险，不要隐瞒或声称全部解决。

---

## 最终验收标准

本次改造完成后，必须满足：

**场景 A：普通失败后原地重试**

用户提问 → Agent 失败 → 点击重试 → 原 assistant message 恢复执行 → 最终答案出现在原位置。

不能新增用户消息。

**场景 B：Agent 创建成功但 HTTP 响应超时**

API 不得误标 failed。

通过原 request_id 查询或重试，最终识别原 Run，不得产生第二个 Run。

**场景 C：API 在消息写入后崩溃**

API 重启后能够发现未确认的任务投递，并自动恢复。

**场景 D：SSE 中途断开**

恢复原 run_id 和 Last-Event-ID，不重新执行 Agent。

**场景 E：用户主动重新编辑问题**

正常创建新 user message 和 assistant message，不影响之前的失败记录。

**场景 F：Worker 自动重试**

继续沿用现有 Lease、Heartbeat、Fencing 和 attempt 机制，不与用户主动重试混淆。

**核心原则：一次逻辑提问对应稳定的消息身份；一次执行对应独立的 Run 身份；网络重试不重复创建任务；用户主动重试不重复创建消息；SSE 重连不重新执行任务。**