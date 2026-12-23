# REQ-AGENT-007 开发与测试交接报告

- **基线 main**：`e3c8314bb5e7f12edfbaec202be5236848a8e2cf`
- **开发分支**：`feature/REQ-AGENT-007`
- **代码 Commit**：`39c32fe532837d040c69ac3548c9ebacb1702a78`
- **结论**：实现、迁移、回滚和本地确定性验收通过；未连接真实 LLM 网关验证摘要质量，未推送、未合并或部署。

## 改造前分析

`HistoryClient.load_history_turns → ChatContextBuilder → AgentScopeRunner._load_history_context → agent.observe(recent_messages)`。
当前 main 只有 API 原文、最近窗口（默认 3 轮，运行器沿用原项目最多 4 轮）和 AgentScope 单 Run 压缩。那些没有进入原文窗口的轮次，无法靠单 Run 压缩找回。

核对实际安装的 AgentScope 2.0.12：`Agent(..., state: AgentState | None)` 可接收状态；`AgentState.summary/context/reply_context/permission_context` 分别携带摘要、未压缩消息、执行和权限状态。该 `Agent` 类未提供旧版 `state_dict()/load_state_dict()`；状态是 Pydantic 对象。显式 `compress_context()` 也会检查阈值，`on_compress_context` 可拦截执行。此次保留原有压缩和阈值，不修改库、不复制前一 Run 的摘要/工具状态、不重复 observe 已恢复的历史。

## 架构与数据流

```mermaid
flowchart LR
  subgraph API["API Service / API DB"]
    L0["L0 已完成原文 / messages"]
    H["内部历史分页 / 同会话 by-ids"]
    L0 --- H
  end
  subgraph AG["Agent Service / Agent DB"]
    R["Run Worker / AgentScope 2.0.12"]
    RR["已提交成功 run_results"]
    Q["持久刷新队列"]
    S["L1 独立分段（10 轮）"]
    O["L2 基于有效分段重建"]
    B["ChatContextBuilder / 来源核验、排序、预算"]
    R --> RR --> Q
    Q --> S --> O
    S --> B
    O --> B
    B --> R
  end
  subgraph MEM["独立长期记忆服务"]
    V["L1–L4 跨会话画像/知识"]
  end
  Q -->|"通过 HTTP 复核已投影的完整原文"| H
  B -->|"通过 HTTP 验证源版本 / 按需回源"| H
  V -->|"原有画像中间件"| R
```

### 生成、更新与恢复

1. **分段**：成功 Run 写入 `run_results` 时事务触发去重队列；工作线程等 API 对目标消息及 request 已投影，使用显式 user message 链接或 request ID 配对。任何错误、空回答、无配对原文或未读完的分页不参加生成。每 10 个有效轮次组成一段，按独立原文生成结构化 JSON；只对缺段/失效段调用模型。源 ID、内容、组序和格式版本一起参与指纹。
2. **总览**：所有当前有效分段就绪后，从全套分段重建总览。保存有序分段版本清单；同一原文版本重复刷新不重复调用模型。晚到投影、模型或网络失败有退避重试；任务状态、租约和 fencing 抵御进程中断和多实例竞争。
3. **新 Run**：读取完整分页用于核验摘要版本，原文只投喂最近窗口。PG GIN 候选 + 精确股票代码、中文实体关键词、报告期/年份过滤排序；最多两个相关分段。编排为固定基础 System Prompt → 一条有区分的历史资料 hint → 最近的原文消息 → 当前 UserMsg。AgentScope 的 70% 压缩仍可在单 Run 生效。作业还未完成时不等 LLM，无有效摘要则使用最近原文。
4. **回溯**：遇到原话/原文请求或判断摘要不足以支撑数值，使用已有 `/messages/by-ids` 增加可选会话过滤，按候选源 ID 回读；每次最多两轮，自适应选择相关摘录。不会把过去助手的判断当成当前标的事实。
5. **去重**：来源落在最近原文窗口的摘要条目不注入；分段和总览按文本去重。长期记忆照旧检索，仅在最终渲染中去掉同起源同文本的用户陈述，保留其它观点和知识页。

## 数据库

| 表 | 内容 | 隔离 / 并发 |
| --- | --- | --- |
| `conversation_summary_segments` | 轮次与原文 IDs 范围、20 条来源 ID、结构化内容、检索词、版本、时间 | 复合 scope 主键、源版本唯一、按会话索引、词 GIN，强制 RLS |
| `conversation_summary_overviews` | 总览 JSON、来源分段版本、版本、时间 | 复合 scope 主键、源快照唯一、按会话索引，强制 RLS |
| `conversation_summary_jobs` | 租户/用户/会话/消息/请求路由 ID、版本、租约、尝试数 | 每会话一作业；内部 Worker 可跨 scope 领取；无业务正文 |

迁移 `infra/sql/agent/013_conversation_summaries.sql`；回滚用同名 `rollback/` 文件，先停用并回退新版代码。API DB 不增加摘要表或跨库访问。持久化 `token_count` 是 UTF-8 字节预算的保守代理值，不是网关实际计费 token。

## 修改文件

| 文件 | 说明 |
| --- | --- |
| `.env.example` | 摘要功能整组开关，默认开启 |
| `README.md` / `docs/architecture.md` | 校正原有会话上下文描述并说明两层机制 |
| `requirements/backlog.md` / `requirements/active/REQ-AGENT-007.md` | 需求编号与验收规格 |
| `infra/sql/agent/013_conversation_summaries.sql` / `infra/sql/agent/rollback/013_conversation_summaries.sql` | 表、索引、RLS、队列触发及回滚 |
| `scripts/bootstrap_db.py` | 纳入新表及数据库边界校验 |
| `packages/contracts/history.py` / `services/api-service/api_service/api/routes/internal_history.py` | 显式配对信息、按会话回源 |
| `services/agent-service/agent_service/clients/history_client.py` | 保留完整导出的源行，复用内部 API 回源 |
| `services/agent-service/agent_service/agents/conversation_summary.py` | 合法轮次、分段、结构化生成、检索与注入 |
| `services/agent-service/agent_service/agents/summary_service.py` | 持久化、队列、租约、重试及跨 Run 恢复 |
| `services/agent-service/agent_service/agents/chat_context.py` / `agentscope_runtime.py` | 新 Run 上下文编排、保留原生压缩 |
| `services/agent-service/agent_service/agents/profile_context.py` | L4 注入时精确去重，不影响检索 |
| `services/agent-service/agent_service/core/config.py` / `worker/runner.py` | 摘要 Worker 的启停 |
| `tests/test_conversation_summary.py` | 单测、PG/API 联调与 100 轮固定用例 |

## 运行与结果

- Python 3.12，AgentScope 2.0.12；临时 PostgreSQL 16.2，两个独立库、独立非超级用户应用角色。未修改 Windows 原工作区。
- `python -m pytest -q --tb=short`：**827 通过，2 跳过**。其中一个是需要手动开启的本需求 PostgreSQL 用例，已经另跑；另一个是仓库原有可选用例。
- `REQ007_TEST_POSTGRES=1 python -m pytest -q -s --tb=short tests/test_conversation_summary.py`：**7 通过**。含真实 PostgreSQL、真实 FastAPI 路由及 HTTP 客户端契约，模型响应以固定测试桩替代。10/20 轮分段、总览加版本，持久化后全新 Agent 获取历史；并行领取只有一方获得租约，结果投影等待、LLM 503 重试、同消息不同 request 防串、重复提交、跨租户与同租户异用户隔离均通过。
- **100 轮**：10 段、总览第 10 版；早期事实命中 **10/10**、决策保留 **10/10**、脚本化回答 **10/10**、无关分段注入 **0/10**；10 个问题的历史 hint 平均 **945 B**、峰值 **946 B**，100 轮原文内容合计 **11,984 B**，不含系统提示词及最近原文。字节为预算代理，不是实际模型用量。
- 70% 原生压缩测试：真实框架中 699/1000 不调用摘要，710/1000 触发并生成摘要；测试桩不验证真实模型质量。
- `scripts/bootstrap_db.py`、迁移回滚后重新初始化、应用角色跨库拒绝均验证。原有 `scripts/verify_db_isolation.py` 在基线缺少 `_env` 导入，未改无关脚本，用真实数据库连接和 RLS 断言替代。
- `git diff --check` 与应用补丁预检通过。

## 已知限制与下一步

- 未用你的 LLM/付费额度跑真实长会话；这份固定回放证明链路、来源和隔离，不能证明真实摘要的召回率、回答准确率、延时或计费 token。建议下一次验收连接你指定的非生产网关，用用户已确认的 100 轮样本实测。
- 不修改生产数据库。刷新为最终一致；刚到边界而后台未完成时仍能正常问答。读取完整分页有固定上限；超过客户端分页上限会安全停止更新/恢复摘要。非常长的总览输入超过模型预算时重试并降级，未引入滚动摘要、额外向量库或隐式模型。
- 已失效的摘要不从新 Run 注入；历史版本仍留审计，未新增整会话跨库物理删除和保留期限任务。发布前需要确认数据保留策略。
