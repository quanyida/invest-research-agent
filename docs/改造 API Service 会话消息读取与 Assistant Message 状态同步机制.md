# 任务：改造 API Service 会话消息读取与 Assistant Message 状态同步机制

## 一、改造目标

请基于当前项目源码进行实际代码审查和改造。

本次改造的核心目标：

**所有 GET 读取接口必须是只读接口，不允许在读取会话消息、查询消息状态、查询会话详情时顺手修改数据库或触发具有写入副作用的业务逻辑。**

目前 API Service 的会话消息读取流程中，存在通过 `_mark_orphan_messages()` 检查异常消息，并调用 `reconcile_message()` 从 Agent Service 获取结果、回写 assistant message 的逻辑。

需要将这些写操作迁移到 API Service 独立的后台异步任务中。

改造完成后，需要同时保证：

1. Assistant Message 状态能够自动同步。
2. Agent 已完成但 API DB 尚未回写的消息最终能够恢复。
3. 长时间运行、异常退出、API 重启等情况能够被恢复。
4. 前端打开会话时能够正确处理仍在执行的消息。
5. SSE 能够支持断线重连和历史事件回放。
6. Web 和 App 使用相同的消息读取与恢复机制。
7. 不引入不必要的微服务、消息中间件和分布式事务。

不要只提供方案，请直接修改代码、数据库迁移、接口和测试。

---

## 二、第一步：审查现有代码

请重点检查以下位置，实际路径以项目源码为准：

### API Service

- `api/routes/conversations.py`
- `api/routes/chat.py`
- `application/services/result_reconciliation.py`
- Agent HTTP Client
- Message / Conversation Models
- Message Status 定义
- 数据库迁移
- API Service 启动和生命周期管理代码
- 现有后台任务和定时任务机制
- SSE Gateway 相关代码（如果由 API Service 承担）

### Agent Service

- Internal HTTP API
- Run 查询接口
- Run Result 查询接口
- SSE Events 接口
- Worker 执行逻辑
- Run 状态定义
- Event 持久化及事件序号机制

### 前端

重点检查：

- `static/` 目录下所有相关代码
- `static/assets/app.js`
- 会话初始化和消息列表加载逻辑
- Assistant Message 渲染逻辑
- SSE 连接、重连、事件回放逻辑
- 页面刷新和重新打开会话的逻辑
- 失败消息和重新尝试逻辑

先梳理当前真实调用链，不要假设接口名称、字段和状态与设计文档一致。

---

## 三、改造 GET 读取接口：彻底只读

重点修改：

`GET /api/v1/conversations/{conversation_id}/messages`

要求：

1. 只从 API DB 查询消息。
2. 只组装和返回响应。
3. 不允许调用 `_mark_orphan_messages()`。
4. 不允许调用 `reconcile_message()`。
5. 不允许调用 `apply_run_result()`。
6. 不允许在 GET 请求中更新 assistant message。
7. 不允许在 GET 请求中修改 conversation 摘要、usage 统计、消息状态或其他业务数据。
8. 不允许因为查询消息而同步调用 Agent Service 获取最终结果。
9. 不允许因为读取消息而触发后台恢复任务。

同时检查其他 GET 接口，包括：

- GET conversation detail
- GET conversation messages
- GET message detail
- GET message status
- 其他与会话和消息相关的读取接口

所有 GET 接口都必须遵守只读原则。

注意：

只读不意味着不能读取关联数据，也不意味着不能使用数据库事务进行一致性读取，但不能产生持久化写入副作用。

请删除或重构 `_mark_orphan_messages()` 的读取流程调用关系。不要简单删除函数后导致原有恢复能力丢失。

---

## 四、新增 API Service 后台 Reconciliation Worker

在 API Service 内部增加独立的后台异步对账任务。

它负责主动检查 API DB 中尚未完成同步的 assistant message，并通过 Agent Service 内部 HTTP API 查询对应 Run 状态和最终结果。

### 4.1 运行方式

优先复用项目现有后台任务运行机制。

如果当前没有合适的机制，可以增加独立的 Reconciliation Worker。

要求：

- 随 API Service 启动。
- 随 API Service 优雅关闭。
- 不阻塞 HTTP 请求处理。
- 支持配置扫描间隔。
- 支持批量扫描。
- 支持单条消息失败不影响其他消息。
- 支持 API Service 重启后继续处理。
- 不允许创建无法退出的无限任务。
- 不允许每个 HTTP 请求都创建一个后台任务。

建议默认扫描间隔 2～5 秒，但需要结合现有架构设计配置项。

### 4.2 扫描范围

优先扫描：

- `queued` assistant message
- `running` assistant message
- 已提交 Agent Run，但结果尚未同步的 assistant message
- 曾经处于 submission unknown 等不确定投递状态的消息（如果当前系统存在这种状态）

不要简单地只依赖 `updated_at` 判断消息是否需要处理。

建议增加独立的对账元数据，例如：

- `last_reconciled_at`
- `next_reconcile_at`
- `reconciliation_attempts`
- `last_reconciliation_error`

字段名称可以根据当前项目规范调整。

如果已经有等价字段，优先复用。

### 4.3 对账流程

对每条消息：

1. 从 API DB 获取 assistant message。
2. 获取对应的 `run_id`。
3. 通过 Agent Service 内部 API 查询 Run。
4. 根据 Agent Run 状态判断是否需要更新 API DB。
5. 如果 Run 仍在执行，更新必要的同步元数据并安排下一次检查。
6. 如果 Run 已经完成，获取最终结果。
7. 将最终结果回写到 API DB。
8. 更新 assistant message 状态。
9. 更新相关会话摘要、usage 统计等原有业务数据，但必须保证幂等。
10. 记录对账时间和处理结果。

### 4.4 状态映射

按照项目当前真实状态定义进行映射，至少覆盖：

| Agent Run 状态 | API Assistant Message 状态 |
|---|---|
| queued | queued |
| running | running |
| done | done |
| degraded | degraded |
| failed | failed |
| error | error |
| cancelled | cancelled |

如果当前项目存在其他终态或中间态，也需要完整处理。

不要让未知状态被错误地映射为 failed。

### 4.5 幂等性

这是本次改造的重点。

同一个 Run 可能被重复扫描、重复查询和重复回填。

必须保证：

- 同一个最终结果可以重复处理。
- 不会重复创建 assistant message。
- 不会重复增加 usage 统计。
- 不会重复追加相同的最终回答。
- 不会重复更新 conversation 摘要造成错误。
- 已经终态的消息不会被旧状态覆盖。
- 不能让较早的 Agent 状态覆盖较新的 API 状态。

请检查现有 `apply_run_result()`，如果不具备幂等性，需要一并修复。

### 4.6 多实例并发

考虑 API Service 未来可能有多个实例。

不能让多个实例无保护地同时处理同一条 assistant message。

优先使用 PostgreSQL 现有能力，例如：

- `SELECT ... FOR UPDATE SKIP LOCKED`
- 数据库行锁
- Lease / Claim 机制

不要为了本次需求额外引入 Redis、Celery 或其他消息中间件。

如果使用 Lease，需要有过期回收机制，避免 Worker 异常退出后任务永久卡住。

---

## 五、处理 Agent 已完成但 API DB 尚未回写的情况

这是本次改造必须解决的核心场景。

例如：

Agent DB：

```json
{
  "run_id": "run_001",
  "status": "done",
  "result": {
    "content": "最终研究结果"
  }
}
```

API DB：

```json
{
  "message_id": "assistant_001",
  "run_id": "run_001",
  "status": "running",
  "content": null
}
```

此时用户打开会话。

GET messages 必须直接返回 API DB 当前持久化的数据：

```json
{
  "message_id": "assistant_001",
  "run_id": "run_001",
  "status": "running",
  "content": null
}
```

GET 接口不能为了获取最新结果而同步请求 Agent Service。

后台 Reconciliation Worker 应在下一轮扫描时发现 Agent Run 已经 done，然后将最终结果回填 API DB。

允许存在短暂的最终一致性窗口，但不能永久丢失结果。

特别检查以下情况：

- Agent 已经完成，API 尚未回写。
- Agent 已经完成，API Service 随即重启。
- Agent 已经完成，Reconciliation Worker 执行失败。
- API DB 写入成功，但 Worker 在更新同步元数据前崩溃。
- 多个 API 实例同时扫描同一条消息。
- Agent Service 暂时不可用。
- Agent 返回结果暂时不可读取。

这些场景都必须能够安全恢复。

---

## 六、前端会话消息加载与 SSE 恢复

由于 GET messages 不再承担结果回填，前端必须能够正确处理 API DB 和 Agent DB 的短暂状态不一致。

### 6.1 会话打开流程

用户打开会话时：

```text
前端
  |
  | GET /api/v1/conversations/{conversation_id}/messages
  |
API Service
  |
  | 查询 API DB
  |
返回历史消息
```

前端根据 assistant message 状态决定是否建立 SSE：

| Assistant Message 状态 | 前端行为 |
|---|---|
| queued | 显示排队状态，准备订阅事件 |
| running | 显示运行状态，建立 SSE |
| done | 直接展示最终回答 |
| degraded | 直接展示最终回答及降级提示 |
| failed | 展示失败状态及重试入口 |
| cancelled | 展示取消状态 |

### 6.2 Agent 已完成但 API DB 尚未同步

例如：

API DB 仍然是 running，但 Agent DB 已经 done。

前端不能只依赖 SSE 新事件。

SSE Gateway 必须支持历史事件回放：

- `Last-Event-ID`
- 或 `after_seq`

具体参数沿用项目已有协议。

当客户端建立 SSE 连接时，必须能够获取已经持久化的历史事件，包括已经产生的最终完成事件。

如果完成事件已经产生，SSE Gateway 应通过回放返回，不应该因为客户端晚连接而丢失。

前端收到完成事件后，可以立即展示最终结果。

但要注意：

**SSE 收到的完成事件不等于 API DB 已经完成持久化。**

需要设计好前端状态处理，避免用户刷新页面后出现状态倒退。

### 6.3 最终结果持久化确认

前端可以在 SSE 完成事件后：

- 暂时展示 SSE 中携带的最终结果。
- 保留该消息正在等待 API DB 同步的状态。
- 通过后续消息刷新或轻量状态确认获取 API DB 最终持久化状态。

不要把 SSE 事件直接当作长期会话历史的唯一来源。

API DB 仍然是产品层面消息历史的权威数据源。

### 6.4 SSE 断线恢复

必须验证：

1. 页面刷新后可以恢复正在执行的消息。
2. 重新打开历史会话后可以恢复正在执行的消息。
3. SSE 断开后可以通过 Last-Event-ID / after_seq 继续回放。
4. Agent 已完成但前端尚未收到完成事件时，可以恢复最终结果。
5. SSE Gateway 不可用时，前端不会永久卡在 running。

可以保留轻量状态查询接口作为兜底，但该接口也必须是只读的，不能直接修改数据库或同步执行完整 reconciliation。

---

## 七、Result Reconciliation 与 Recovery 的职责划分

请明确区分两个概念。

### Result Reconciliation

职责：

- 根据现有 run_id 查询 Agent Run。
- 获取最终结果。
- 回填 API assistant message。
- 更新必要的会话和统计信息。

### Submission Recovery

职责：

- 恢复 API 创建消息后，向 Agent 提交任务时出现的未知状态。
- 处理 Agent 创建成功但 HTTP 响应丢失。
- 处理 API 在提交过程中崩溃。
- 使用原 request_id 进行幂等查询或重试创建。
- 确保同一逻辑请求不会产生多个 Agent Run。

如果当前项目已有 Submission Recovery 机制，保留并整合。

如果尚未实现，请根据现有请求模型和数据库结构设计，不能只做结果对账而忽略任务可能根本没有成功投递的情况。

注意：

- Worker 自动重试：同一个 run_id，attempt 增加。
- 用户主动重试：按现有设计创建新的 run_id，但复用原消息 ID。
- SSE 重连：继续观察同一个 run，不创建新 run。

不要混淆这三种操作。

---

## 八、架构约束

本次改造遵守以下边界：

1. API Service 只访问 API DB。
2. Agent Service 只访问 Agent DB。
3. API Service 通过 Agent Service 内部 HTTP API 获取 Run 状态和最终结果。
4. Agent Worker 不直接写 API DB。
5. GET 读取接口不承担任何业务写入。
6. SSE 用于实时事件传输和回放。
7. 后台 Worker 负责状态同步和异常恢复。
8. 不引入分布式事务。
9. 不引入新的消息中间件。
10. 不改变现有业务接口的语义，除非确实必要；如有变更必须同步更新前端和接口文档。

---

## 九、测试要求

必须增加自动化测试，至少覆盖：

### GET 只读测试

- GET messages 不修改 assistant message。
- GET messages 不调用 Agent Service。
- GET messages 不调用 reconciliation。
- GET messages 不更新 conversation 摘要。
- GET messages 不更新 usage 统计。
- 其他相关 GET 接口同样满足只读要求。

可以通过 Mock Agent Client 和数据库前后快照验证。

### Reconciliation 测试

- queued Run 正确同步。
- running Run 正确同步。
- done Run 正确回填结果。
- degraded Run 正确回填结果。
- failed Run 正确更新状态。
- cancelled Run 正确更新状态。
- Agent 不可用时不会错误地将消息标记为 failed。
- 重复执行不会重复写入业务数据。
- 并发 Worker 不会重复处理同一条消息。
- Worker 崩溃后能够重新处理。

### 数据一致性测试

- Agent 完成但 API DB 尚未回写。
- API 重启后可以恢复。
- API DB 写入成功但 Worker 崩溃。
- Agent 返回结果失败。
- API Service 与 Agent Service 短暂网络中断。
- 长时间 running 的消息能够恢复或正确识别异常。

### SSE 和前端测试

- running 消息打开会话后能够恢复 SSE。
- 已产生的 done 事件能够回放。
- Last-Event-ID / after_seq 正确工作。
- SSE 断线后能够重连。
- Agent 已完成但 API DB 未回写时，前端仍能展示最终结果。
- 刷新页面后不会丢失已完成的回答。
- API DB 状态尚未同步时，不会因为重新拉取消息而把前端已展示的最终结果错误覆盖为空。

---

## 十、最终交付内容

完成代码改造后，请输出：

1. 当前 GET messages 原有写入逻辑的具体位置和调用链。
2. 删除或迁移了哪些读取接口中的写入逻辑。
3. 新增的后台 Worker 结构及启动、关闭方式。
4. Reconciliation 的具体处理流程。
5. Submission Recovery 是否需要改造。
6. 是否新增或修改数据库字段及迁移。
7. 前端会话加载流程如何变化。
8. SSE 回放和断线恢复是否完整。
9. 新增或修改了哪些 HTTP API。
10. 自动化测试结果。
11. 尚未解决的风险和限制。

请提供涉及修改的文件清单。

不要只输出伪代码、设计文档或修改建议。必须实际修改项目代码并运行相关测试。

**最终验收标准：任何 GET 读取接口都不会产生数据库写入副作用；即使用户从未重新打开会话，Agent 已经完成的结果也能通过 API Service 后台机制最终回写到 API DB。**

---

## 十一、实现结果（2026-11-30）

### 读取路径

- `GET /api/v1/conversations/{conversation_id}/messages` 已删除 `_mark_orphan_messages()` 调用，
  不再查询 Run 状态、不再触发 reconciliation，也不修改 Message / Conversation / Usage。
- 该接口仍可按现有证据协议调用 Agent 的只读 `list_evidence`；失败时仅省略证据，不影响消息读取。
- `_watch_run()` 已删除流结束后的 `_reconcile_run_result()`，SSE 只做投递恢复、Run 读取、事件转发和 detach 通知。
- `require_principal()` 对 GET / HEAD / OPTIONS 只验证会话，不调用 `touch_session()`，避免读取时刷新登录活跃时间。

### 状态收拢

- `domain/message_status.py`：纯状态机，覆盖投递 unknown/delivered、结果回填、失败、用户重试和孤儿标记。
- `application/services/message_state.py`：助手 Message 生命周期字段的唯一数据库写入入口；统一加锁读取、
  `request_id` fencing、会话摘要与 usage 投影更新。
- 新问题、投递事件、结果对账、用户主动重试和后台孤儿处理均通过该服务写入。
- `request_id` 是 attempt 隔离键：旧投递完成事件、旧结果、旧孤儿候选都不能覆盖新一轮请求。

### 后台编排

现有 API lifespan 中的 `_reconcile_loop()` 继续负责启动、取消和优雅关闭，每轮顺序执行：

1. `recover_pending_submissions()`：恢复 pending/unknown 投递。
2. `pending_reconcile_messages()` + `reconcile_message()`：补偿 Agent 已完成的结果。
3. `pending_orphan_messages()` + `reconcile_orphans()`：检查超时 running 消息。

孤儿判定先尝试结果对账，再查询 Run；只有 Agent 明确返回 Run 不存在才标记 `CHAT_ORPHANED`。
Agent 不可用、结果暂未就绪或 Run 仍存在时保持原状态。网络调用均在数据库事务外执行。

### 数据库与接口

- 新增 `infra/sql/api/010_orphan_reconcile.sql`，只新增跨租户扫描函数，不新增 Message 字段。
- 函数为 `SECURITY DEFINER`，固定 `search_path`，owner 转交 `invest_auth`，仅授予 `invest_api` EXECUTE，
  并使用 `FOR UPDATE SKIP LOCKED`；bootstrap 已增加 owner 与执行权限校验。
- 未新增或修改公开 HTTP API；前端消息加载、异常卡片、原地重试和 SSE 回放协议保持不变。

### 验证与限制

- 新增状态边界测试覆盖 GET 无写入、SSE 不回写、旧 attempt 隔离、后台顺序、孤儿判定和迁移权限。
- 完整 Python 回归通过；真实 API DB 验证 GET 前后快照一致、确认缺失时标异常、Agent 不可用时保持 running。
- API Message 仍是最终一致性投影，Agent 完成到后台回填之间存在短暂窗口。
- 多实例下结果回填依靠行锁、终态守卫和 `request_id` fencing 保证幂等；当前未新增独立的对账 lease 字段。
