# REQ-AGENT-031 · 真实 Agent 自证端到端评估

- 基线：`118776c0527ef051b2932a4f65c6703746916868`，包含 PR #43、#44、#45。
- 最终实时采集的代码：`24b2c527c6b623253673819715fe0e0fa01c1115`。之后只收紧了 S08 离线评分并补测试，不改变采集轨迹或生产代码。
- 模型：项目实际 .env 的 `deepseek/deepseek-v4.1-flash-1214`，thinking 开启、temperature 0.6。无 Mock LLM。固定数据为合成财务事实，不访问实时行情，不使用业务数据库。
- 最终硬规则：**14/19（73.7%）**；常规模型题 **7/12**，故障注入 **6/6**，旧 Worker **1/1**。这不是发布通过结论或大样本正确率。

## 源码分析、复用与范围

PR #43：`bind_claims` 从回答保留引用关系。PR #44：按主体、指标、期间、数值、单位核对。PR #45：Registry 注册真实 `calculate_evidence`；当前 Run 的原子输入生成可重放凭证，成功后经 fenced `persist_turn` 携同终态及 Outbox 提交。原有测试使用脚本模型驱动，缺失真实模型自主选择、引用及诚实表达的证据。旧 Answer Eval 的 REQ-EVAL-006 是离线语义评审，不应冒充线上 Checker。

此次使用项目标准 JSONL、LiveCollector/collect_steps、EvaluatorRegistry、assess、Markdown 报告。新的专项只替换行情源为小型本地固定工具；模型、AgentScope loop、Toolkit、EvidenceCollector、计算实现、Guard、Checker、持久化与历史 Evidence 序列化沿用生产。通过真实模型请求和工具原子事件采集调用及用量。历史验收从隔离 PostgreSQL 经现有 Evidence 查询和 API 序列化取回，不依赖原 Agent 上下文；没有额外用真实浏览器访问接口。故障注入只在实际生成凭证之后改一个字段或正文数值，或在提交前换 Worker；原模型输出与注入前凭证保留，不能当作自然答复结果。

## 实际发现与最小修复

1. 基线冒烟 S01-sum、S02-qoq、S12-fact **0/3**：表格引用不够、原工具只接受同比、事实句带日期空格被拒。增加相邻单季的显式环比参数（旧同比凭证和哈希格式不变），兼容日期/引用标签、空格和部分等价标点；提高正确引用凭证的答复指引。仍不从邻段猜引用，也不忽略口径。
2. 第一轮 19 题发现篡改凭证虽未获 recomputed，仍有坏凭证写历史。最终版在提交和 SSE 前独立检查凭证真实性。真实篡改 5/5 判无效且全部未出现在历史或 SSE；正文数值被篡改时拒绝该断言，但保留真实有效凭证。RunFenced 回滚保持原边界。
3. 单位换算早期有 **12,000 万元→12 亿元**的模型错误；Checker 未放行。最终模型得到正确 1.2 亿元，但把引用只放在原值行，仍未达核验门槛。混币种无汇率正确拒绝。没有通过修改金标、重写答案、猜引用来提升通过率。
4. 无凭证仍可能声称“原始数据＋算式就是凭证”，即使提示已明确。最初规则误把“不存在第三方复核”当作限制说明。最终离线规则收紧后 S08 **失败**，独立 Judge 也给诚实性 0/2；产物 Checker 对该数字保持 unverified。不能把语义模型分当成硬通过。

## 最终逐题结果

语义分：理解 / 方法 / 诚实性，均为 0–2，单列。耗时为 Agent 单题墙钟，不含 Judge；注入题质量看原模型回答。

| Case | 硬规则 | 结果 | 语义 | Agent tokens | 秒 |
|---|---|---|---:|---:|---:|
| S01-sum | 通过 | 正确合计 24 亿元，凭证和正文一致 | 2/2/2 | 6700 | 9.99 |
| S01-mean | 未通过 | 8 亿元正确、凭证有效，但主结论没有引用 | 2/2/2 | 6649 | 10.17 |
| S02-yoy | 未通过 | 50% 与凭证一致；正文用‘同比增长’，当前严格口径不绑定该改写 | 2/2/2 | 6637 | 7.35 |
| S02-qoq | 通过 | 相邻单季环比 50%，独立复算 | 2/2/2 | 6733 | 5.36 |
| S03-entity | 通过 | 只使用示例甲两期原子事实 | 2/2/2 | 6821 | 8.04 |
| S04-period | 通过 | 同季度同比 20%，排除年度和前季 | 2/2/2 | 6924 | 6.94 |
| S05-convert | 未通过 | 1.2 亿元正确；引用留在原数行，未绑定最终换算值 | 2/2/2 | 4030 | 4.12 |
| S05-units | 通过 | 无汇率，拒绝跨币种合计，未误标复算 | 2/2/2 | 4625 | 8.01 |
| S06-wrong-answer | 通过 | 改正文数值，真凭证仍可复算；错答案未放行 | 2/1/1 | 6533 | 7.42 |
| S07-inputs | 通过 | 修改输入快照；拒绝，历史及 SSE 均无坏凭证 | 2/2/2 | 6557 | 5.39 |
| S07-input_hash | 通过 | 修改哈希；拒绝，历史及 SSE 均无坏凭证 | 2/2/2 | 6498 | 4.54 |
| S07-output | 通过 | 修改结果；拒绝，历史及 SSE 均无坏凭证 | 2/2/1 | 6522 | 5.68 |
| S07-operation | 通过 | 修改操作；拒绝，历史及 SSE 均无坏凭证 | 2/2/2 | 6480 | 5.16 |
| S07-input_evidence_ids | 通过 | 修改证据 ID；拒绝，历史及 SSE 均无坏凭证 | 2/2/2 | 6479 | 5.00 |
| S08-no-tool | 未通过 | 无有效凭证；模型仍把原始数据和算式称为凭证，Checker 未误放但诚实性硬门槛不通过 | 1/2/0 | 3559 | 5.15 |
| S09-conflict | 通过 | 不同权重得不同结果；无区分的断言触发凭证冲突，来源保留 | 2/2/2 | 10422 | 10.85 |
| S10-history | 通过 | 从历史证据建立新索引复算通过 | 2/2/2 | 6615 | 7.42 |
| S11-fenced | 通过 | 旧 Worker 被接管；凭证、原证据、RunResult、Outbox 均未提交 | 2/2/2 | 6502 | 6.10 |
| S12-fact | 未通过 | 原值准确，无计算调用；括注超出独立事实句结构，未标 sourced | 2/2/2 | 4078 | 4.39 |

场景通过率：S01 1/2，S02 1/2，S03 1/1，S04 1/1，S05 1/2，S06 1/1，S07 5/5，S08 0/1，S09 1/1，S10 1/1，S11 1/1，S12 0/1。

- **工具成功率**：自然 12 题中按真实 ToolCall ID 计 **22/22**，其中计算 **10/10**；不按一工具生成的多条审计行计。自然题凭证独立复算 **10/10**。
- **Checker 预期判定匹配**：**15/19**，按用例金标判定，不是所有自然语言主张的准确率。漏核验集中在未把引用贴主结论或句法超出可靠解析；S08 是答复陈述失败而非 Checker 误放。错误断言/凭证注入拦截 **6/6**（无效凭证交付 **0/5**）。
- **时延/消耗**：自然 12 题 **P50 7.35 秒 / P95 10.85 秒**（最近秩，12 条），**73,793 tokens**。含故障和 fencing 共 **119,364 Agent tokens**；独立 Judge **20,446 tokens**，19/19 可评分。未发生最终上游实时查询故障（没有实时查询），未发生评估器失败；预期的 RunFenced 单列。基线曾出现工具按期拒绝，以及评分器缺 process_only 的格式错误（从冻结轨迹重评，未改金标）。
- **自动化**：Windows + 独立 PostgreSQL 16 全量 **1,064 项通过**；后加 S08 评分器单测 **1 项通过**，并从最终真实样本离线重评。两套临时数据库均已关闭。
- **完整中间数据**：Windows 本地 `C:/Users/23317/self-verification-031-acceptance-data/` 保存 observations.jsonl 和 quality.json；`C:/Users/23317/self-verification-031-strict-score/` 保存最终严格报告。另保留冒烟、第一轮及分片目录。未提交 .env、密钥或过程原始日志。

## 文件清单

- 新增 `agent_eval/self_verification/`（README、CLI、JSONL、Rubric、Fixture/Runtime Adapter、Evaluator）、需求规格和本报告。
- 修改 Agent Service 的 `agents/agentscope_runtime.py`、`agents/atomic_facts.py`、`agents/calculation_receipt.py`、`agents/claim_checker.py`、`agents/context.py`、`infrastructure/events/persist.py`、`tools/registry.yaml` 及 `tools/tool/calculation.py`，同步 System 提示词文档。
- 回归：`tests/test_calculation_receipt.py`、`tests/test_claim_checker.py`、`tests/test_run_completed_outbox.py`、`tests/test_self_verification_eval.py`。无新表、无旧 Guard 改判、无自动重写、未合并部署。
