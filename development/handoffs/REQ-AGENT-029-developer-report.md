# 开发交付：确定性 Claim Checker

- REQ-ID：REQ-AGENT-029
- 基线：main ecdc7c2978ec0a16fe91c220918173f9829d8fe7（PR #43）
- 开发分支：feature/REQ-AGENT-029
- 实现提交：d5b26be58069591b7593d32a16bad25cab9f8000

## 调用链与架构

MCP / 其他现有工具 → EvidenceCollector → Answer Guard（原 Claim 绑定）→ Claim Checker → RunResult.meta.verify.claim_checks → 现有 SSE 与持久化。Checker 使用本轮 Guard 的引用空间（原文证据 ID 或结构化 fact_id），不用其他 Run、未引用的证据或模型猜测补齐。事务、Run 成功语义、回答、前端源码和原 Guard 判定不变。未调整 EvidenceCollector、Context、Memory 或 agent_eval。

## 判定规则

- 只识别显式主体、期间、白名单指标、单个数值及单位的断言。年度、单季和具体日期不是同一个口径；证据期间标签不能与原日期矛盾。白名单指标可使用少量明确别名，如“营收”。
- 同主体、指标和报告期后，按明确比例把同类单位转为基准值并用 Decimal 精确比较。不做汇率换算，也不把百分比和百分点混用，不自动猜测四舍五入。
- sourced 表示有引用的原子事实与陈述一致；相同口径的可比较事实若出现不同值，在 issues 的 conflicting_values 项 保留各来源、原值、单位，不选边。未知编号、缺字段、不兼容的单位、同口径数值不符、主体/指标/期间不符均有诊断。
- unverified 不等于错误；可与第一阶段 linked 并存。若有充分有效证据但同时存在无效引用，仍可 sourced，原绑定的 invalid_reference 与 Checker 的 missing_evidence 均保留。
- 当前 main 没有可追溯到本轮证据的可信计算凭证。现有 Guard 的独立算式检查照旧，派生标识、聚合指标和无凭证的推导均不会成为复算结果，不返回 recomputed。

## 已覆盖的数据路径与限制

除现有 facts[] 外，只有一个明确的 AKTools 原子行映射：从本轮成功调用 index_zh_daily_sina 的审计参数解析指数主体，在同一工具返回的原始日线 JSON 读取 date 与 close，映射为收盘点位。不将涨跌幅、平均值、合计、count 等聚合字段当作原子数据。无法定位主体、原文被截断、换了接口或字段，就不猜。其他未结构化 JSON、公告 PDF、表格自由文本、复杂复合句、定性分析、转述和自动四舍五入不在本轮范围内。

后续复算至少需要工具生成不可由回答文本自报的计算凭证，绑定 Run、操作、输入证据 ID 与精确行/字段、原子性、期间、单位、输入摘要及生成结果，并独立复算。若后续做纠错，先按这些诊断衡量误报，明确哪些冲突可确定、哪些只是未能核验，再决定是否重写或追查证据。本次不自动纠错、不增加 LLM Judge。

## 文件清单

| 文件 | 变更 |
|---|---|
| services/agent-service/agent_service/agents/claim_checker.py | 新增：Claim 提取、事实选择、原子性与冲突诊断 |
| services/agent-service/agent_service/agents/agentscope_runtime.py | 接到 Guard 后的新 meta 字段 |
| tests/test_claim_checker.py | 新增：直接支持、数值和口径反例、冲突、聚合、凭证缺失及引用状态 |
| tests/test_aktools_mcp.py | 官方日线样本回放、真实 AgentScope MCP 路径、RunResult/SSE 断言 |
| tests/test_run_results.py、tests/test_frontend_failure_display.py | 既有 JSON 序列化和 UI 兼容断言 |
| docs/service-contracts.md、requirements/backlog.md、requirements/active/REQ-AGENT-029.md | 契约和需求 |
| development/handoffs/REQ-AGENT-029-developer-report.md | 本报告 |

## 验证

- 通过本地官方 AKTools MCP 读出两条上证指数日线，将公开 date/close 字段冻结到回放用例。固定模型响应中同一个数值分别引用 2026 年和 2025 年：两个引用都 linked，正确日期为 sourced，错年为 unverified，报告期诊断可查。集成测试不发模型请求、不依赖上游在线。
- Windows + 隔离 PostgreSQL 16：最终提交全量 **1,033 passed**，68.38 秒，1 条已有 Starlette 弃用警告。覆盖 Claim 单测、MCP 集成、SSE、RunResult 序列化、前端 JavaScript 与 PostgreSQL 回归。
- 未运行线上 LLM 或整个答案评测，不从单接口回放外推全部真实回答的核验覆盖率。

未合并、未部署。
