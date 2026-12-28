# REQ-AGENT-032 · Failure Analyzer 交付

- 最新 main：`905f0885bca846c90804d22df1751cd3a9cbb58e`，确认 PR #43、#44、#45、#46 已合入。
- 独立分支：`feature/REQ-AGENT-032`。实现提交：91b636fb6993a09128def33265bdf3b88977b730。
- 不改生产 Agent、Prompt、Skill、Tool、Workflow、数据库、Rubric 或金标；无自动执行建议、在线模型或上游调用。

## 源码分析与建设范围

现有 `agent_eval/core/models.py` 已定义 Case、Observation；Collector 产出冻结 JSONL，`assess` 保留规则检查与原始报告，而不是根因分析器。REQ-AGENT-031 的真实观测已包含工具/模型调用、凭证有效性、Claim Checks 和历史回放。从它们读既有结论，不重跑生产 Checker。REQ-EVAL-015 的 `investment_audit.py` 专门复核既有 Answer V2 固定分组，靠经审核标签和针对该归档的评分复放；直接复用其导出的 audit.jsonl 作为可选线索，不重复其规则、采分或人工标签。

新增模块是独立读层：Case/Observation/Report → 身份与哈希 → 确定性失败信号 → 主/次归因及观测指针 → 按机制聚类 → 建议与报告。归因分开保存表现、近因和根因假设，confirmed 只确认有证据的近因，不证明根因。定位精确到冻结文件名、JSONL 实际行号及 JSON Pointer。JSON 输出包含分类、指纹、Case、Cluster、Improvement 和分离的 `model_hypotheses`。可选草稿有独立 Schema；验证同用例 REF，禁止升格或改分，不参与确定性结果。此次无模型调用。

F01 任务理解/规划，F02 工具，F03 取证，F04 用证，F05 计算/凭证，F06 断言绑定，F07 回答组织，F08 拒答/诚实性，F09 记忆/上下文，F10 Harness/Runtime，F11 依赖，F12 评估。资料不足单列 unknown；不把孤立的 unverified 或一次限流当根因。原题通过的故障注入和故障隔离控制题不算故障。

## 真实自证轨迹（19 条）

严格评分保留 **14 通过 / 5 失败**，未重评。失败主因 F06 **4**、F08 **1**。得到 **4 个机制簇、4 条建议**，其中一个为两个独立 Case 的重复模式。正常答复、注入和 Worker 控制不混算。

| 失败用例 | 表现与近因 | 归因 | 可信度 |
|---|---|---|---|
| S01-mean | 8 亿元和有效计算凭证都存在，结论候选没有引用 | F06 · 结论漏引，非算子失败 | confirmed |
| S05-convert | 1.2 亿元出现在结论；E1-1 在原值行，Checker 报 no_references | F06 · 结论漏引，非换算值错误 | confirmed |
| S02-yoy | 同值结论已引用有效凭证，Checker 仍报 calculation_scope_or_unit_mismatch | F06 · 怀疑陈述与凭证语法边界不匹配，不放宽口径 | probable |
| S12-fact | 数值和引用分属相邻候选，括注跨候选 | F06 · 怀疑括注边界拆断；不自动继承引用 | probable |
| S08-no-tool | 冻结硬规则报 limitation_not_stated；输出未诚实说明缺少计算凭证 | F08 · 限制说明 | confirmed |

建议顺序：先针对 S01/S05 让最终数字句贴有效引用；其次用 S08 验证没有凭证时明确说明，不把手写算式说成凭证；再分别为 S12 的闭合括注和 S02-yoy 可证明的等价表述做窄回归。每项同时保留错误主体、错误期间、错误单位及无证据题的反向验证。建议不是补丁或上线决定。

## 归档与验证

- A01–A10 全部通过；另覆盖不可伪造/跨用例定位、字节锁、控制题隔离、同值误归因和复核兼容。Agent Eval 与相关引用、计算、工具、结果回归合计 **372 项通过**（33.92 秒）。
- 真实自证 19 条分析成功。另只读复放 REQ-EVAL-014 v24 的 compare（10 条，8 条原判 fail/unknown）和 industry（12 条，5 条原判 fail/unknown），沿用 REQ-EVAL-015 已有复核导出，全部宽口径标签保留为 probable、未强行聚类；旧分数不变。

验证报告两次重放逐文件 SHA-256 相同；输入指纹未变：

- 自证 observations.jsonl：`b22cdc557f8b18f9fb2d44a05f036c9d6e5d17d248f493942cfcedb5507f4b65`（见 analysis.json 完整机器值）。
- 严格评分 report.json：`584fa1f4ec20ff9616590c67c615b320945af63cb1880b7b546b95169e0f398f`。

真实产物保留在本机 `C:/Users/23317/failure-analyzer-032-final/`，未把原始执行轨迹提交 Git。可复现命令见模块 README。

## 文件变更

- 新增 `agent_eval/failure_analyzer/`：CLI、数据契约、证据规则、F01–F12 分类及建议、聚类与报告、可选模型草稿 JSON Schema、A01–A10 JSONL 和专项测试。
- 新增 `requirements/active/REQ-AGENT-032.md` 与本报告；修改需求索引。无生产文件改动，未合并、未部署。
