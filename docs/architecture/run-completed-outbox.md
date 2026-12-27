# Agent Runtime 与 RunCompleted

## 调用链

改造前（main `a52672b`）：

```mermaid
flowchart LR
    W[RunWorker] --> D[dispatch_stream] --> R[AgentScopeRunner] --> A[Agent.reply_stream]
    R --> P[persist_turn]
    P --> T[run_results 触发器] --> SJ[摘要任务表]
    R --> M[同步等待 Memory POST /turns]
    W -.启动.-> S[summary_loop]
```

改造后：

```mermaid
flowchart LR
    W[RunWorker: 调度/租约/恢复] --> D[应用编排]
    D --> R[Runtime: AgentScope 适配]
    R -->|RunResult| D
    D -->|同一 Agent DB 事务| B[(run_results + outbox_events)]
    X[后台 Supervisor] --> O[Outbox Dispatcher]
    X --> S[Summary Worker]
    B --> O
    O -->|本地事务: 消费凭据+任务| SJ[(conversation_summary_jobs)]
    SJ --> S
    O -->|HTTP: request_id 幂等| M[Memory Service 持久化队列]
```

## 一次成功 Run

```mermaid
sequenceDiagram
    participant W as RunWorker / dispatch
    participant R as AgentScope Runtime
    participant DB as Agent DB
    participant API as API Service / API DB
    participant O as Outbox Dispatcher
    participant M as Memory Service
    participant S as Summary Worker
    W->>R: 执行 Chat 或 Research
    R-->>W: delta / research_progress / 其他流式事件
    R->>W: deliver_result(RunResult)
    W->>DB: BEGIN；按 worker_id + attempt 更新 running → done
    W->>DB: 写结果、证据、审计、Outbox；pg_notify
    W->>DB: COMMIT
    DB-->>O: NOTIFY（可丢；另有轮询）
    W-->>API: verify / usage / memory_context / done
    API->>DB: 按 run_id 读取结果，经 Agent API
    API->>API: API DB 回填 assistant 消息
    O->>DB: SKIP LOCKED 领取，120 秒 lease + claim_token
    O->>M: POST /turns（仅轮次坐标，不传正文）
    O->>DB: HTTP 确认后记录 Memory 消费
    O->>API: 读取完整、已回填的会话（未就绪则重试）
    O->>DB: 同事务 upsert 摘要任务并记 Summary 消费
    S->>DB: 领取摘要任务，按原有逻辑生成及持久化分段摘要
```

- RunCompleted 表示 **Agent DB 已提交**，不意味着 API DB 已回填，也不意味着两项后台业务已完成。框架 `ReplyEndEvent` 只用于 Runtime，不发布此业务事件。
- 只有成功且持有租约的 Run 可以写入。失败、取消、被接管或结果事务回滚不留事件。唯一键 `(run_id, event_type)` 阻止重复生成。Outbox 不复制问题或回答。
- Summary 以 API 的完整成功问答、现有分段指纹及失效记录为准，不按轮号取模。API 尚未投影、分页不完整、再生成尚未覆盖旧结果时先重试。Summary Handler 只创建任务；Summary Worker 才调用模型。
- Memory 复用 `POST /turns` 的 `extract-turn:<request_id>` 和 `index-turn:<request_id>` 幂等键；两条 Memory Job 在对方 DB 同事务写入。若请求成功但 Agent 未收到确认或未提交消费凭据，重发同一请求不会创建重复任务。不存在跨库事务。
- 分发器至少一次投递。`pending → processing → published`；失败时 `processing → retry → processing`（2 秒起退避，上限 60 秒，最多 8 次），耗尽为 `failed`。每 40 秒按 event_id + claim_token 续租；超时可由其他实例接管。失去租约时取消旧投递，旧 token 不能续租、落消费凭据或结束状态。两项消费独立提交，一项重试不会重做另一项已经确认的工作。
- 消费凭据唯一键 `(consumer_name, event_id)`。同一业务事务内创建本地任务与消费凭据；远程 HTTP 确认后另开事务记录。数据库只保存路由坐标与短错误类别，不保存原始 HTTP 错误或用户正文。

## 发布、排查、回退

1. 暂停领取新的 Run，先让旧版 Agent Worker 收尾并停止。迁移期间不要混跑旧 Worker：迁移移除了旧 Summary Trigger，旧代码不会写 Outbox。
2. 运行 `scripts/bootstrap_db.py`，确认 Agent DB 应用 `016_run_completed_outbox.sql`，API DB 不需新迁移。再统一启动新 Worker。各副本保持相同的 Summary / Memory 配置。启停以 Agent DB 的共享策略为准，不能只改某个 Worker 的环境变量。
3. 观察 `outbox_events` 的状态计数、最旧未终态事件和 `last_error`。API 尚未回填的短暂重试是正常；`failed` 不由程序无限循环，应排除故障后选择性重新置为 `retry` 且重置 attempts，保留已收到的消费凭据。受现有 API 历史分页上限约束，异常长或不完整会话不生成未经核对的摘要。
4. 不自动清理或回填历史事件。不复用 Run ID；对已发布事件若要做保留期清理，先归档，在同一事务先删对应 `event_consumptions` 再删事件。保留失败、未确认以及想用于审计的事件。
5. 回退前停止新版 Worker，先确认或归档 pending/retry/processing/failed，避免丢待办；执行 `infra/sql/agent/rollback/016_run_completed_outbox.sql`（恢复原触发器，移除新增表与迁移记录）再启动旧版。已生成的分段摘要和既有 Memory Job 不回滚。

## 消费者配置与乱序保护

- 默认两个订阅都开启。Worker 缺少地址、模型或 API 凭证时进入可观测的 retry；单个副本配置 `MEMORY_SERVICE_ENABLED=false` 或 `CONVERSATION_SUMMARY_ENABLED=false`，但数据库仍要求投递时，记为 `ReplicaDisabled`，不会留下成功凭据。纯配置错误退避重试且不消耗业务失败额度；其它消费仍可独立完成。
- 需要**整个 Agent DB** 停用订阅时，用其管理员或数据库所有者做显式共享配置；以下把 `invest_agent` 换成实际 Agent DB 名称：

  ```sql
  ALTER DATABASE invest_agent SET app.outbox_memory_enabled = 'off';
  ALTER DATABASE invest_agent SET app.outbox_summary_enabled = 'off';
  -- 恢复单个订阅的默认开启策略：
  ALTER DATABASE invest_agent RESET app.outbox_memory_enabled;
  ```

  只执行需要停用的那一条。在变更策略后统一重连 Worker 数据库连接（推荐协调重启），避免旧连接使用过时的默认值。明确共享关闭时会记录该订阅无需投递；以后打开不会自动重放已跳过的历史事件。Memory 局部开关只影响 Outbox 写入，不改变 Runtime 的召回配置。
- 对同一会话，摘要任务以 API 已投影的最新有效轮次、其 Run 完成时间与 request_id 比较新旧。晚到的旧事件或旧快照不能覆盖新目标；新目标已消费且任务已完成时，也不能凭旧快照重建旧任务。Summary Worker 仍以实际分段指纹跳过已生成的分段。
