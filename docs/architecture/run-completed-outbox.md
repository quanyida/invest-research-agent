# Agent Runtime、RunCompleted 与跨 Run 交接摘要

```mermaid
sequenceDiagram
    participant A as Serving Agent / Handoff Middleware
    participant R as RunWorker / Application
    participant DB as Agent DB
    participant API as API Service / API DB
    participant O as Outbox Dispatcher
    participant M as Memory Service
    A->>API: 读取原始历史
    A->>DB: 读取已提交交接并核对原文指纹
    Note over A: observe 未覆盖的最近 N 轮原文
    A->>A: 原生压缩（Token 阈值达到时）
    alt 可覆盖连续完整 API 轮次，且本轮摘要未混入临时数据
        A->>API: 对照本次实际覆盖的完整历史前缀
        A->>DB: 锁定仍有效的 Run attempt，CAS 写交接
    else 无可写历史前缀
        Note over A: 仅更新本 Run 的 AgentState，不写库
    end
    Note over A: 原生压缩或提交失败，恢复 AgentState 并抛错
    A-->>R: RunResult
    R->>DB: fenced 终态、证据、审计与 RunCompleted 同事务
    R-->>API: 原有 SSE 完成事件
    API->>API: 回填 assistant 原文
    DB-->>O: NOTIFY / 轮询
    O->>DB: 领取事件并按 claim_token 续租
    O->>M: POST /turns（request_id 幂等）
    O->>DB: 确认后记录 Memory 消费
```

## 执行与持久化

- `_reply_impl → Agent.compress_context → HandoffPersistenceMiddleware → _compress_context_impl`。唯一的摘要调用来自服务该 Run 的 AgentScope 2.0.12 Agent；沿用原生计数、阈值、`reserve_ratio`、结构化生成和状态更新。交接使用单 Markdown 字段，旧摘要由框架递归传入。工具触发保持关闭，摘要失败不回退到截断。
- 只在原生切点上向前对齐到 API 已完成完整问答，保证原生已保留的内容不缩减。当前请求、工具轨迹、缺页或历史缺口不会被计为已覆盖。模型适配器校验实际摘要输入，拒绝框架可能执行的丢前缀超窗重试；不自行调用第二个模型。
- 中间件保存完整 AgentState，确认原生摘要及后缀与计划相符，再复查 API 原文的 `source_digest`。使用 Agent DB 短事务锁定当前 `chat_runs` 行并校验 `worker_id + attempt + lease_until`，CAS 检查版本和单调游标。不会在 CAS 失败后盲重试；摘要或提交失败恢复快照并向上抛错。开始 DB 写入后若收到取消，先确认事务结果，再传播取消；已提交的历史交接不撤销。
- 新 Run 只恢复已提交且指纹匹配的摘要及游标后的最近 `HISTORY_TURNS` 轮，使用 `Agent.observe()` 注入原文。API DB 完整保留原文。不恢复旧工具轨迹或 AgentState。新行为不改动既有表或 `017` 迁移。

## RunCompleted 和长期记忆

- RunWorker 与 Application 保留原终态事务、SSE 和 API/Agent 分库。RunCompleted 表示 Agent DB 已提交，不代表 API 已回填。失败或失去 Run 租约不留成功事件。
- Dispatcher 只消费 Memory，不读或生成交接，不再写 `summary` 凭据。保持 120 秒 lease / 40 秒续租、失败退避、旧令牌 fencing、`(consumer_name,event_id)` 唯一与 `request_id` 幂等。已有历史凭据保留。Memory 写入配置及召回职责不变。
- `CONTEXT_HANDOFF_ENABLED` 控制本副本加载和持久化；`app.outbox_summary_enabled` 不再使用。Memory 保持 `app.outbox_memory_enabled`。切换旧版时不能混跑旧后台摘要和新版前台摘要。
- 固定最近 N 轮窗口意味着大量短轮可能从未达到原生 Token 阈值就滑出窗口。如果未见的轮次形成缺口，不越过它推进摘要游标；在固定窗口下不会自行补齐。支持原文回查，扩大窗口使游标之后的首轮重新进入连续窗口后，新 Run 才可能生成持久化摘要。
- 没有可提交的连续历史前缀时，仍让同一个 Agent 按原生阈值和切分压缩本 Run 的工作上下文。临时摘要可包含当前问题、工具结果，仅在该 AgentState 中生效；一旦生成临时摘要，该 Run 后续摘要也禁止写交接，防止递归把临时数据混入跨 Run Summary。下一个 Run 不读取临时状态。
- 执行诊断 `context_compression` 提供 `history_gap_turns`、`handoff_commits` 和 `transient_compactions`；没有达到原生阈值时两类压缩计数均不增长。
