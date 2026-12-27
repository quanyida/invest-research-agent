# 开发交付：Claim–Evidence 绑定（第一阶段）

- REQ-ID：REQ-AGENT-028
- 基线：main 6cc1f252bd103345eca9f09267cf3a14f7ac16a3
- 开发分支：feature/REQ-AGENT-028
- 实现提交：a9bf89f3ae9f7d9f9dc3fdcff353bf612b2d4b39

## 数据结构与调用链

GuardResult 新增 claims。每条 Claim 含 claim_id、text、evidence_ids、verification_status、issues。C001 起按答案顺序编号，仅当前 Run 唯一。按 Guard 原有引用空间校验：正文原文模式使用 Evidence 的 citation_id/id，结构化模式使用本轮 Evidence 内的 facts[].fact_id，避免两种编号重合时绑定到错误对象。

`工具 → EvidenceCollector.public_evidences() → guard_answer() → GuardResult.claims → verify_payload() → RunResult.meta.verify.claims → 现有结果持久化 / SSE`。

复用原 Guard 的引用解析语法；保留原有引用修复、数值验证、复算、完整性检查和质量判定。绑定跟踪常规正文中被移除的无效编号，不把它放回答案；若 Guard 更正不实的检索声明，候选改用更正后的正文，不在元数据里重放被替换的错误声明。复算提示等 Guard 诊断不是模型的 Claim。没有新增数据库表、迁移、模型调用或前端代码；不修改 Memory、Context 或 Agent Loop。

## 提取规则与范围

按 Markdown 行和句末标点分段，支持中英文标点，避免拆开小数、千分位和引用标记；逗号只在左侧已有引用且右侧不只是下一枚引用时拆分。引用按出现顺序去重，不依赖证据列表排序。略过 Markdown 标题、表头、代码和明显的列表标签；表格以数据行为单位。含歧义的复合句或表格行整体保留，记录 ambiguous_citation_scope，不向各子句或单元格自动分派证据。

- linked：所有引用都能在本轮引用空间解析。
- unlinked：没有可解析的编号；不表示这条陈述一定错误，也不影响正文。
- invalid_reference：至少一个编号不存在；issues 保留具体无效编号。

这套规则提取的是 **候选陈述**，不是自然语言事实分解器。跨段回指、复杂 Markdown / HTML、隐式共享引用无法可靠归属。未做语义蕴含、数据口径正确性、因果论证或来源权威性核验；没有对线上模型抽样测覆盖率。

## 文件清单

| 文件 | 变更 |
|---|---|
| services/agent-service/agent_service/agents/claim_evidence.py | 新增：Claim 和确定性绑定 |
| services/agent-service/agent_service/agents/answer_guard.py | 修改：GuardResult、候选正文及序列化 |
| services/agent-service/agent_service/agents/verify.py、packages/citations.py | 修改：提取共享引用解析函数，语法不变 |
| services/agent-service/agent_service/agents/agentscope_runtime.py | 修改：复用现有 meta.verify 交付 |
| tests/test_claim_evidence.py | 新增：Claim 专项 |
| tests/test_aktools_mcp.py、tests/test_run_results.py、tests/test_frontend_failure_display.py | 修改：MCP 到 RunResult、持久化及前端回归 |
| docs/service-contracts.md、requirements/backlog.md、requirements/active/REQ-AGENT-028.md | 契约及需求 |
| development/handoffs/REQ-AGENT-028-developer-report.md | 新增：本报告 |

## 验证

- Windows，隔离 PostgreSQL 16，`REQ007_TEST_POSTGRES=1 python -m pytest -q -p no:cacheprovider`：**1,008 passed**，59.61 秒，1 条现有 Starlette deprecation warning。包括 Claim 专项、Guard、RunResult 序列化、SSE、前端 JS 及 PostgreSQL 回归。
- 集成：由固定模型响应驱动 AgentScope 的原生 MCP 工具调用，工具测试服务返回数据，真实 EvidenceCollector 编号；核对正常、上游失败、参数无效三种场景的 RunResult 中的绑定和证据。未调用线上模型或真实 AKShare 上游。
- 首次不启用 PostgreSQL 的全量试跑曾出现一次已有 MCP 20ms 超时测试偶发失败；其断言及超时配置未改，最终全量回归通过。

未合并、未部署。
