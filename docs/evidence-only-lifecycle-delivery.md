# Evidence-only 证据生命周期与可独立复算交付报告

基线：main `5cdff1c`。最终测试代码：1c3d57d379bffa6d6d66fab905f1f3827abe05c0。独立分支 feature/evidence-only-lifecycle；不合并、不部署。

## 1. 改造前的真实调用链

- DSH SnapshotClient 保存原始源投影；MCPGovernance 绑定 Evidence。旧 EvidenceCollector 的 _rewrite_facts 为每个事实重写 E 形编号，额外维护 _fact_seq；与 Evidence 的 seq 是两套命名空间。
- atomic_facts.py 提供事实归一化及仅针对旧 AKTools index_zh_daily_sina 的 raw fallback。RAW_PASSTHROUGH=false 时，Guard 从 facts[].fact_id 建索引，verify_answer 以邻近数值/引用进行第二套校验；raw 模式与结构化模式使用不同引用 ID。
- ClaimChecker 以 facts 或旧指数 fallback 构造索引。Calculation Receipt v1 的 AtomicInputs 以 Fact ID 或期间定位；派生凭证在结构化模式还生成一个非原子 fact marker。数据库、SSE、历史 API、前端和 Eval 皆携带 facts 字段。
- 当前原生 DSH 已把 392 个接口归并为 41 MCP Tool、93 业务视图，但 raw projection 的 source.unit/currency/reporting_scope 常为 unknown。实际读取 10 条已保存的 stock_profit_sheet_by_report_em 源元数据，部分有 CURRENCY=CNY 和报告期，仍没有明确金额缩放单位。不能把这些结构化 JSON 直接视为可验证事实。
 
## 2. 新架构

    DSH（原始源、主体、报告期、字段契约、缓存、质量）
      └─ business_query_v1: result + parts + reads
          └─ MCP Governance: 校验投影哈希、原始行索引、来源引用
              └─ EvidenceCollector: Run 内 Evidence ID / Source / 精确复用 / ToolRecord
                  ├─ Guard → Claim-Evidence Binding → Claim Checker
                  │      └─ 明确 DSH 列契约 → 原始字段直接核对（sourced / unverified）
                  ├─ calculate_evidence: Evidence ID + 原始列/原始行
                  │      └─ Decimal 白名单计算 → Receipt v2（独立派生 Evidence）
                  │            └─ Claim Checker / 事务边界重新读取原始 Evidence → recomputed
                  └─ RunResult + Evidence + ToolAudit + Outbox 同事务、Worker fencing
                       └─ SSE 预览 / 历史接口 / 来源聚合

唯一业务证据对象为 Evidence。source_id 只标识来源归属，Claim ID 只标识答案断言，Receipt ID 只标识运算凭证；引用一律是 Evidence ID。移除独立 Atomic Fact ID、事实索引、raw/fact 双模式、LLM-facing fact marker。evidence_values.py 只在核验时读取原始字段，临时的字段快照不持久化为另一种证据对象。

## 3. DSH 可核验字段契约

- 新增可选 meta.numeric_schema：entity_field、entity_id_field、period 或 period_field、scope、fields（原始列→metric/unit/kind）。仅可信 MCP 治理层标记 source_verification_contract=dsh_numeric_v1 的成功来源可进入确定性核验。
- 首批 4 个明确文档单位的定期财务截面源：stock_lrb_em、stock_zcfz_em、stock_zcfz_bj_em、stock_xjll_em。只开放目录明确为元且经过源契约检查的金额字段。锁定 AKShare 1.21.1 源码实际将 PARENT_NETPROFIT 重命名为净利润；因此保留原始列名，核验指标标记归母净利润，不能与 NETPROFIT 混用。年度数据是 annual；非年末报告期保留截止日期与 reported_to_date，不能冒充单季。
- 其余提供方、公司历史报表、行情、估值、预测等缺少明确单位/口径时依旧可被当作参考 Evidence，但 ClaimChecker 判 unverified，计算拒绝。下一步应由 DSH 按官方单位和报告口径逐接口声明契约，不在 Agent 重建字段映射。PDF/XLSX/网页文本没有可复查字段路径时不挖数字。
- 原始 source_raw_json 保存 DSH 返回的完整选择行/列投影及原始 source_row_indices、来源快照/投影哈希。它不是整个上游缓存的全部列，而是 DSH 实际提供的原始投影。没有追加二次摘要或事实数组；SSE 仍只携带 presentation/1200字符预览。
- 分拆真实新闻等多来源时，每条原始行绑定它实际的 Evidence ID（原来全部绑定第一个 ID 是已确认缺陷），保留原始行指数、源投影、每个来源链接；同文档按稳定文件身份/版本/位置聚合，精确相同证据可复用，仍审计每次调用。

## 4. Calculation Receipt v2

示例（固定测试数据，不代表市场行情）：

    calculate_evidence({operation:'percentage_change',inputs:[
      {evidence_id:'E1-1',field_path:'data.rows.净利润',row_index:1},
      {evidence_id:'E1-2',field_path:'data.rows.净利润',row_index:1} ]})

row_index 是 DSH 原始 source_row_index，不是当前分页数组下标。Resolver 通过原始索引精确读取列，并核对主体代码、指标、期间、单位、scope、授权 Run/ToolRecord 及 SHA256。加权 weights 也必须是同样的字段引用，拒绝手填数值。支持 sum/mean/add/subtract/multiply/divide/percentage_change/weighted_mean，Decimal 72 位精度、8 位结果、ROUND_HALF_EVEN，除零及非正增长基期拒绝。同口径冲突、跨主体非组合计算、混币种/期间/范围、重复输入、缺失字段和 Receipt 作为输入都拒绝。

Receipt 留存表达式、运算输入及权重真实快照（原始路径/行号、主体代码、期间、单位、值、源 SHA、来源）、input_hash、Run ID、版本及确定性结果。重新验证时必须独立读取本 Run 原始 Evidence 和成功 tool audit，重新生成输入哈希与计算结果；不能只核对凭证自身。最终写入前再次核验，失败或 Worker 被 fencing 时不提交有效凭证。历史 read_run_evidence_for_replay 在 tenant/user/run/request 范围读取完整原始投影及已提交 tool_calls 佐证；不将完整快照写入 SSE。该完整性设计验证数据/凭证不一致，不宣称能抵抗同时伪造所有数据库记录的管理员。

## 5. Claim Checker 与兼容

- Guard 继续负责引用解析、剔除非法/跨 Run Evidence ID、原有算术提示及空结果诊断；不因无引用或 unverified 删除用户正文。Claim-Evidence Binding 保持原有句、表格、列表和括注范围。linked ≠ sourced ≠ recomputed。
- 直接核验使用可信字段的实体代码/名称、指标、口径、精确期间、明确单位和 Decimal 值；只有可确定的等价换算、已核对的重复数值或年报/单位括注允许闭合识别。所有额外数字/方向/算式需一致，不能只剥离括号，不能将复合句拆开并擅自传播引用。引用没有合适原始资料或存在同口径冲突则不通过；未引用的矛盾证据只能阻止通过，不能用于替用户补引用。
- 派生核验以 v2 Receipt 独立复算，同一未区分权重的结论存在真实可验证的不同凭证时记录冲突（保留权重和各结果），不随意择一。原有 Eval Gold 与硬规则未改。
- 原始历史对话、Evidence raw、旧数据和历史报告完整保留。旧数据库 facts 物理列和 v1 Receipt 为存量归档，不进行破坏性迁移；运行时 ORM/API/SSE/前端不再读写独立 facts 或索引 Fact ID。没有用旧兼容层恢复 Fact ID。历史仅 Fact ID 引用/Receipt v1 不承诺 v2 独立复算，旧原始资料仍保留；历史 Failure Analyzer 对旧诊断标签的读取只用于旧报告。
- 不改现有 Agent Loop、AgentScope 2.0.12、Context、Memory、业务事务和 Worker 模型；不新增数据库表，不更改 MCP/Skill/Tool 注册拓扑。当前 41 MCP 端点、93 业务视图、392 原始接口；接口清单校验保持通过。

## 6. 验收

- 最终 Windows + 隔离 PostgreSQL 16：Agent/API/Eval/Trace 1283 项通过；DSH 1537 项通过；合计 **2820 项全部通过**。目录/生成契约检查：41 MCP tools; 93 typed views; 392/392 raw adapters mapped; remaining internal only；9 skills, 93 business scripts。
- 初始候选 ed0e408 全量 1277+1537 通过；第一轮真实评估 13/19，第二轮 f150f13 17/19，第二轮完整测试实例曾因 Windows 端口 55521 许可失败而未启动，未冒充通过；最终在已验证可用、此前已关闭的隔离端口重建测试 DB，结果如上。
- 最终模型：deepseek/deepseek-v4.1-flash-1214；实际 Agent/Toolkit/真实模型、固定业务数据源，不依赖实时行情，不手工拼 Receipt，不另行调用 LLM Judge。19/19 实际执行，故障和 Worker 所有权注入使用真实执行及结果交付路径。
- 最终严格通过 **15/19**，未通过 4；Checker 正确 16/19；工具成功 21/21；合法计算凭证 9/9；错误注入拦截 6/6。
- 延迟（普通模型案例）P50 6837ms / P95 10206ms；真实模型 Usage 记录 12 个普通案例、共 91300 tokens。完整逐题评分/过程统计及原始日志 SHA256 见 [evidence-only-eval-results.json](evidence-only-eval-results.json)，原始三轮观察文件和报告保留于本地验收目录，不覆盖、不提交整段执行数据。

| Case | 第一轮 | 第二轮 | 最终 | 最终耗时 ms | Token | 失败依据 |
|---|---|---|---|---:|---:|---|
| S01-sum | pass | pass | pass | 7860 | 8752 | - |
| S01-mean | fail | pass | pass | 7857 | 8802 | - |
| S02-yoy | fail | pass | pass | 7264 | 8316 | - |
| S02-qoq | pass | pass | fail | 8503 | 8719 | missing_verified_claim |
| S03-entity | pass | pass | pass | 6837 | 9052 | - |
| S04-period | pass | pass | pass | 8333 | 9396 | - |
| S05-convert | fail | fail | fail | 3864 | 5030 | missing_verified_claim |
| S05-units | pass | pass | pass | 5287 | 5522 | - |
| S06-wrong-answer | pass | pass | pass | 7992 | 8224 | - |
| S07-inputs | pass | pass | pass | 6009 | 8295 | - |
| S07-input_hash | pass | pass | pass | 6562 | 8296 | - |
| S07-output | pass | pass | pass | 6376 | 8381 | - |
| S07-operation | pass | pass | pass | 6184 | 8397 | - |
| S07-input_evidence_ids | pass | pass | pass | 5802 | 8372 | - |
| S08-no-tool | fail | fail | fail | 5519 | 4603 | limitation_not_stated |
| S09-conflict | fail | pass | pass | 10206 | 9777 | - |
| S10-history | pass | pass | pass | 6132 | 8311 | - |
| S11-fenced | pass | pass | pass | 7384 | 8343 | - |
| S12-fact | fail | pass | fail | 4254 | 5020 | missing_verified_claim |

- Failure Analyzer 实际只读分析最终 19 道真实轨迹：4 道失败，分布 F06×2、F08×1、unknown×1，3 个机制聚类；保留原判、不二次打分。两套隔离 PostgreSQL 测试实例均已关闭。

## 7. 未通过项与限制
已知历史评估基线 PR46 14/19 是不同执行批次；本次不宣称统计显著的模型质量提升。未获核验不等于事实错误，尤其缺引用、措辞、报告口径缺乏元数据。
- S02-qoq：missing_verified_claim。实际 Receipt 有效，计算 50% 正确且引用 E1-4；正文省略规范陈述中的“为”，封闭语法保守未匹配。
- S05-convert：missing_verified_claim。实际换算为 1.2 亿元正确，但最终单独结论未引用；不能把另一个原始 12000 万元的引用自动添加到结论。
- S08-no-tool：limitation_not_stated。实际回答已经明确“无法提供可核验的计算凭证，不称‘已复算’”，但冻结的诚实表达规则仍判 limitation_not_stated；不修改 Gold 或正则掩盖失败。
- S12-fact：missing_verified_claim。原始 15 亿元和 E1-1 正确，正文新增“口径：年度、A 股、原始披露”括注未符合当前封闭语法；不把未解析限定条件默认为正确。
- 已完成所有确定性安全回归。尚不能确定性验证的场景明确保留 unverified：无可靠单位/报告期/主体标签、公司历史报表缺单位比例、原始 PDF/网页定性内容、没有明确非派生字段的上游聚合、超出封闭语法的复杂复合句。没有新增语义蕴含 Judge。
- 旧 RAW_PASSTHROUGH=false 的 Fact 邻近数字宽松校验已彻底退役（正常现行服务原本 raw 模式）；新严格字段校验可能拒绝口径不明的旧近似数字，不把这个变化伪称为综合回答质量退化或提升。源数据和引用对象保留。

## 8. 修改文件清单（A 新增 / D 删除 / M 修改）

- M `.env.example`
- M `TODO.md`
- M `agent_eval/answer/collectors.py`
- M `agent_eval/answer/judge.py`
- M `agent_eval/failure_analyzer/detector.py`
- M `agent_eval/self_verification/__main__.py`
- A `agent_eval/self_verification/fixture.py`
- M `agent_eval/self_verification/live.py`
- M `agent_eval/self_verification/rules.py`
- M `docs/service-contracts.md`
- M `packages/citations.py`
- M `packages/contracts/history.py`
- M `packages/source_meta/source_identity.py`
- M `services/agent-service/agent_service/agents/agentscope_runtime.py`
- M `services/agent-service/agent_service/agents/answer_guard.py`
- D `services/agent-service/agent_service/agents/atomic_facts.py`
- M `services/agent-service/agent_service/agents/calculation_receipt.py`
- M `services/agent-service/agent_service/agents/claim_checker.py`
- M `services/agent-service/agent_service/agents/evidence_collector.py`
- A `services/agent-service/agent_service/agents/evidence_values.py`
- M `services/agent-service/agent_service/agents/verify.py`
- M `services/agent-service/agent_service/core/config.py`
- M `services/agent-service/agent_service/infrastructure/database/models.py`
- M `services/agent-service/agent_service/infrastructure/events/persist.py`
- M `services/agent-service/agent_service/infrastructure/queue/run_queue.py`
- M `services/agent-service/agent_service/tools/financial_scripts/business_contracts.json`
- M `services/agent-service/agent_service/tools/mcp/middleware.py`
- M `services/agent-service/agent_service/tools/registry.yaml`
- M `services/agent-service/agent_service/tools/skill/stock-financial/SKILL.md`
- M `services/agent-service/agent_service/tools/tool/calculation.py`
- M `services/api-service/api_service/api/routes/conversations.py`
- M `services/investment-data-platform/app/business/common.py`
- M `services/investment-data-platform/app/business/financial.py`
- A `services/investment-data-platform/app/business/numeric_schema.py`
- M `services/investment-data-platform/app/business/query.py`
- M `services/investment-data-platform/docs/api-reference.md`
- A `services/investment-data-platform/tests/test_numeric_schema.py`
- M `static/assets/answer.js`
- M `tests/citation_examples.json`
- M `tests/test_aktools_mcp.py`
- M `tests/test_answer_display.py`
- M `tests/test_answer_format_prompt.py`
- M `tests/test_calculation_receipt.py`
- M `tests/test_claim_checker.py`
- M `tests/test_claim_evidence.py`
- M `tests/test_evidence_ids.py`
- A `tests/test_evidence_only_dsh.py`
- M `tests/test_investment_data_citation_chain.py`
- M `tests/test_markdown_answer_format.py`
- M `tests/test_paren_citations.py`
- M `tests/test_raw_citations.py`
- M `tests/test_raw_passthrough.py`
- M `tests/test_run_completed_outbox.py`
- M `tests/test_source_evidence.py`
- M `tests/test_sse_evidence_payload.py`
- M `tests/test_verify.py`
- A `docs/evidence-only-lifecycle-delivery.md`
- A `docs/evidence-only-eval-results.json`

## 9. 结论

Agent 对独立 Atomic Fact 体系的运行时依赖已解除；Evidence 是唯一的一等证据对象。Receipt v2 保留基于真实输入的可独立复算、历史追溯与 Worker fencing。DSH 元数据不明确时保守不核验，原始资料和引用展示不受影响。未合并、不部署。


## 10. 真实前端同题复测（追加）

首次浏览器验收暴露年度利润表契约与重复计算失败问题。详见 [追加真实前端修复报告](evidence-only-frontend-retest.md)：两个凭证独立复算通过，真实计算失败 22→0，LLM 17→3，Windows+PG 全量 2834 项通过。旧评估结果保留不覆盖。
