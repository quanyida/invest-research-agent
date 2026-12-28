# 开发交付：Run-bound Calculation Receipt

- REQ-ID：REQ-AGENT-030
- 基线：main `2f3161f47f7c7fe8ce348cc21cab69a86fa2963b`（PR #44）
- 分支：`feature/REQ-AGENT-030`
- 实现提交：`37796dcb5e8a0276ad10c6955a853e9be4e96374`

## 改造前源码结论

注册表经 ToolLoader 构造 AgentScope 的 Run-bound FunctionTool。MCP 和其他工具经 ToolOutcome 进入 EvidenceCollector；Collector 用 turn/seq 编号证据并改写结构化 fact_id。旧 Answer Guard 只复算正文里已写出的算式，不能证明输入来自证据。PR #44 已能核对直接事实和日线收盘字段，但没有运行时计算凭证。EvidenceRecord 的 JSONB payload 可通过 Agent 内部历史查询送到 API，旧序列化未保存 receipt。持久化由 Application 触发，Worker fencing、RunResult 与 Outbox 的事务仍为唯一结果提交路径。

## 实际数据流

1. Registry / ToolLoader → `calculate_evidence`。输入是当前 Run 的 Evidence ID，按需带同一 Evidence 内的 fact_id 或行期间；模型不能传输入值、公式、Run ID 或代码。
2. 原子解析在 Collector 本轮证据上校验 Run、父 Evidence 与 fact_id、主体/指标/期间/单位、可追溯来源及同口径输入冲突。日线沿用 #44 唯一白名单接口与收盘字段；原文其他字段不猜测。聚合/派生事实和凭证本身不能当输入。
3. 固定算子用 Decimal，高精度 72、结果最多保留 8 位，ROUND_HALF_EVEN。除零、非正同比基期、重复输入和不兼容口径明确失败。加权均值的权重是非负十进制参数，至少一个为正，不能替代原子值。
4. 唯一 UUID 凭证带 Run、操作、固定表达式、输入快照、来源、结果、单位、精度、时间和版本。SHA-256 绑定规范化的Run ID、有序输入、操作、权重及版本精度；不是可替代原始证据的签名。
5. Claim Checker 用本轮原证据独立重建凭证并比较全部计算字段。只有引用相应凭证、可靠匹配工具生成的口径陈述、重新计算一致且同口径无冲突，才为 recomputed。原 sourced、linked、unverified 分别保持自己的语义。未自动修订答案或改变旧 Guard 规则。
6. 凭证是 `evidence_type=calculation_receipt` 的非原始证据，不计入独立原始来源数。输入原证据、凭证 JSONB、终态 RunResult 与 Outbox 在原事务内共同提交。失败状态不写凭证，失去 Worker 所有权整体回滚；只有成功提交后才发有效凭证 SSE。历史 API 返回相同引用编号和完整输入快照；日线只额外保存复算所需的公开接口、symbol，避免保存整个工具参数。

## 保守边界

仅支持已结构化的合法原子指标及已适配日线；不解析任意财报原文。不接受混合单位或隐式汇率换算。汇总/均值要求相同指标、期间及口径，允许明确列出的不同主体；二元运算要求同一主体，跨期差额只允许同指标、同粒度，同比只支持明确的年度或单季同季对比。绝不把链式推导、任意改写或错误号误判为通过。当前复算只核对确定性声明，不验证投资推论；历史证据仍服从已有消息重试替换和租户隔离规则。

## 文件清单

- 新增：`agents/atomic_facts.py`、`agents/calculation_receipt.py`、`tools/tool/calculation.py`（均在 Agent Service），`tests/test_calculation_receipt.py`。
- 修改：`agents/claim_checker.py`、`agents/agentscope_runtime.py`、`agents/evidence_collector.py`、`agents/run_context.py`、`domain/events.py`、`tools/registry.yaml`、`infrastructure/events/persist.py`（均在 Agent Service），API Service 的 `api/routes/conversations.py`，共享 `packages/citations.py`、`packages/source_meta/channels.py`。
- 测试：`tests/test_aktools_mcp.py`、`tests/test_run_completed_outbox.py`、`tests/test_tool_registry.py`、`tests/test_file_workspace.py`。
- 文档：`TODO.md`、`docs/service-contracts.md`、`requirements/backlog.md`、`requirements/active/REQ-AGENT-030.md`、本交付报告。无迁移或表结构变更。

## 验证

- 专项 **131 项通过**（包括 MCP → 确定性计算 → Checker → SSE 和 PostgreSQL 历史回放）。随后加入英文聚合字段拒绝反例。
- 最终提交 Windows + 隔离 PostgreSQL 16：**1,062 项通过**（82.70 秒，1 条已有 Starlette 弃用警告）；包含新增反例、旧 Worker fencing 回滚、失败不留凭证及跨租户隔离。实例已关闭。

使用固定行情样本和脚本模型，未调用线上 LLM 或行情上游。未合并、未部署。
