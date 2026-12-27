# Agent Runtime、RunCompleted 与跨 Run 交接摘要

## 执行与投递边界

```mermaid
sequenceDiagram
    participant R as Runtime / RunWorker
    participant DB as Agent DB
    participant API as API Service / API DB
    participant O as Outbox Dispatcher
    participant M as Memory Service
    participant A as AgentScope 摘要 Agent
    R->>DB: fenced 终态结果、证据、审计和 RunCompleted 同事务提交
    DB-->>O: NOTIFY（另有轮询兜底）
    R-->>API: 原有 SSE 终态
    API->>API: 按结果回填 assistant 消息
    O->>DB: SKIP LOCKED 领取、按 event_id + claim_token 续租
    O->>M: POST /turns（轮次坐标、request_id 幂等）
    O->>DB: HTTP 确认后独立记 Memory 消费
    O->>API: 读取权威历史，确认完成轮已投影
    O->>DB: 读取当前交接摘要及版本
    O->>A: 在后台以原生预算判定是否压缩
    A-->>O: Markdown 草稿与实际覆盖范围（若触发）
    O->>API: 提交前核对已压缩的历史前缀仍有效
    O->>DB: 持有 lease 时 CAS 更新摘要和写 summary 凭据（同事务）
```

- Runtime 给应用层输出 `RunResult`，不直接写摘要或调用记忆写入。RunCompleted 表示 **Agent DB 已提交**，不意味着 API DB 已回填，也不意味着后台消费已完成。框架 `ReplyEndEvent` 不发布本业务事件。
- 失败、取消、失去 Run 租约、结果事务回滚都不留事件；`(run_id, event_type)` 唯一且事件不复制问题或回答。API/Agent 不共用数据库或跨库事务。
- Memory 使用 `POST /turns` 的既有幂等键（`extract-turn:<request_id>`、`index-turn:<request_id>`）。是否生成摘要、摘要失败或版本冲突，都不撤销 Memory 的成功凭据，反之亦然。一个 Dispatcher 对同一事件依次尝试订阅，独立记账与重试，不意味着两个模型调用必须并行。
- 投递至少一次；`pending → processing → published`。失败后 `processing → retry → processing`，退避 2–60 秒、最多 8 次业务尝试，耗尽为 `failed`。按 120 秒租约、每 40 秒续租；旧 token 无法续租、写凭据或结束他人的领取。模型调用可能重试，**不保证只调用一次**。
- `event_consumptions` 的 `(consumer_name,event_id)` 唯一。Summary 版本冲突或失去 lease 时，摘要和对应凭据一并回滚；先前成功的另一订阅不重做。

## 摘要只做任务连续性

- 只维护 Agent DB 的 `conversation_handoffs` 一行：按租户、用户、会话隔离。字段为 Markdown 正文、覆盖到的消息 ID/轮次、权威前缀指纹、版本、模型、估计 token 数与更新时间。分段、会话总览、专门的摘要检索和旧摘要 Worker 已下线。
- API 已完成的有效问答以消息/请求标识配对，不按消息相邻位置猜测。正常更新仅把「上一次有效的 Markdown 摘要 + 未覆盖的历史」交给 AgentScope；达到框架阈值且存在可覆盖的完整轮次才生成。最近 `HISTORY_TURNS` 个完整问答始终不进入摘要。已覆盖内容被删除或再生成时，前缀指纹不匹配的旧摘要不注入；后台从权威历史重建，不允许覆盖游标回退。
- 模型输出是此前约定的中文 Codex 风格交接 Markdown，保留目标、进展、决策、边界、未完成工作的下一步及来源。投研条目注明股票代码、主体、数值、单位、财报期与事实/用户陈述/推断归属；不提炼长期画像。
- 新 Run 创建新的 AgentState：将**已提交且与当前 API 历史校验一致**的正文装入 `AgentState.summary`，最近原始消息由 `observe()` 装入 context。长期记忆走原通道；不恢复旧工具状态或整份 AgentState。无有效摘要时照常使用最近原文；原文保留在 API DB，需要原句或证据时使用 [原始消息工具](../conversation-history-tools.md)。
- 分页不全、完成轮尚未投影、旧请求暂未被替换、压缩出错或覆盖证据不连续时不提交新摘要，旧持久化版本保留。最新 N 轮之外尚未覆盖的原文仍可主动查询；后台摘要不是同步屏障。

## AgentScope 2.0.12 的复用与限制

`Agent.compress_context()` → `on_compress_context` 中间件链 → 原生准备输入、模型 token 估计、`trigger_ratio × context_size` 阈值及 `reserve_ratio` 切分。框架默认使用 `generate_structured_output()`，完成后直接写内存 `state.summary/context`；并没有等待业务数据库提交且携带可靠 API 轮次游标的回调，溢出重试还可能舍弃开头消息。

因此仅在后台的临时 Agent 上执行原生压缩。项目把 native 切分点向前对齐到完整的 API 问答，保留最近 N 轮，并让模型以普通文本输出 Markdown；按实际送入模型的消息 ID 检查连续前缀，拒绝跳过最早消息的框架溢出重试。摘要先由后台草稿进入 **Outbox 的有租约凭据事务**，下个 Run 才能读取，前台没有第二份压缩。原有请求 token 保护仍有效；如果单个在途 Run 的实时推理/工具输出使请求超预算，该保护拒绝超预算请求，而不是前台额外生成未持久化的摘要。

## 配置与发布

- `CONTEXT_COMPRESSION_THRESHOLD` 默认 0.9，模型窗口与请求预算仍由现有模型配置约束；`HISTORY_TURNS` 默认 3，保留组数而非简单消息条数。
- 默认开启 Memory 和 Context 两个订阅。兼容已有消费凭据与数据库策略，Context 仍登记为 `summary`。局部 `CONTEXT_HANDOFF_ENABLED=false` 或 `MEMORY_SERVICE_ENABLED=false` 不替代共享订阅配置，前者也会停止在当前副本加载交接摘要。缺地址、凭证或模型时记为可观测配置错误，不消耗业务重试额度。Memory 局部开关只关异步写入，不改变召回。
- 若整个 Agent DB 需要停用订阅，用数据库所有者执行对应设置，然后协调各副本重建数据库连接。恢复用 `ALTER DATABASE invest_agent RESET app.outbox_summary_enabled;` 等，不自动重放共享停用期间已确认的事件。

  ```sql
  ALTER DATABASE invest_agent SET app.outbox_memory_enabled = 'off';
  ALTER DATABASE invest_agent SET app.outbox_summary_enabled = 'off';
  ```

1. 暂停旧 Worker 领取 Run 和后台投递，收尾后停止。**不要混跑新旧 Worker**。部署如果尚无 `016`，先由 bootstrap 按序应用 `016`、`017`。
2. 若需要恢复旧分段、失效记录与旧任务，先备份 Agent DB 派生数据。运行 `scripts/bootstrap_db.py`；`017_conversation_handoffs.sql` 只修改 Agent DB，删除旧分段/总览/任务表和配套索引、函数，创建交接表。API DB 原始对话无变更，不自动将旧分段合并或回填；后续有效事件按需重新生成。既有 Outbox 与凭据保留。
3. 再统一启动新版 Worker。观察 Outbox 状态、最旧未终态事件和 `last_error`；API 未投影会短暂重试。长期分页不完整或超大压缩前缀不能核实时不落未经核对的摘要。若需重放确认过的失败，只恢复具体失败事件的待处理状态，不清除已完成另一订阅的凭据。
4. 回退前先停新版 Worker，确认或归档待办，保存需要保留的新交接。执行 `infra/sql/agent/rollback/017_conversation_handoffs.sql` 后启动支持 `016` 的旧 Worker。回滚恢复旧表结构，**不恢复被删除的历史派生行**；需要数据时从备份恢复。无需回滚 `016`、改 API DB 或撤销已写入的长期记忆。
