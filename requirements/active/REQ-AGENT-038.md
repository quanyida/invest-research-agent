# REQ-AGENT-038：AKShare 官方分类 Skill 驱动运行时发现

## 背景与目标
以 PR #56 已合并的 main（a4ebb8dacc9b9a75d852ed2da76fcc50129f8d32）为基线。取消 Run 初始化的 AKShare 搜索、Jev 粗/细选择器、独立接口注册；由原生 AgentScope Skill Viewer 按需引入领域指南，Runtime discovery 保留独立 Tool 动态注册。

## 范围及验收
- 九个官方股票文档组、每个中文 SKILL.md、完整接口索引和数据使用指南；锁定 392 个接口一一映射，逐接口保持现有 Schema 和契约。目录存在不等于准许执行（原来拒绝的 6 个契约仍拒绝）。
- 真实第一轮模型只见 Skill 名称与描述；后续原生 Skill 工具返回正文。额外只读参考资料工具仅能读取当前 Run 已激活 Skill 的两个固定部署文件，不提供 LLM 文件系统入口。
- 初始化零搜索/零 Jev/零独立注册；按需调用现有 discover_financial_tools，官方检索与契约验证、独立 FunctionTool 及 Toolkit.add_tool、MCP、已注册 Tool 刷新 Schema、隔离和降级边界不变。未启用 Skill 或接入不可用时保持既有兼容能力。
- 多领域、追问及无取数问候，已有适用工具优先；失败或口径/字段不匹配可继续查，批次上限须可观测且剩余需求可继续。
- Trace Viewer 按实际执行记录元数据、正文成功返回、reference、搜索/验证/生成/注册/调用；仅记录经验证的分类、接口、公开领域标签、计数及耗时，不上传原始用户文本/完整参数/证据。
- 使用同一真实 LLM 配置，独立隔离中台 fixture（固定可核对的原始行）执行 20 个评分问题：单领域、综合公司、上下文追问、跨域各 5；追问的先行 Run 也实际执行。保留原 Gold，统计已取得原始事实、严格带引用正确率、Skill 精确率和召回率、实际独立 Tool 覆盖、真实 Usage（缺失标记不可用）、时间和重复发现。真实外部金融来源烟测单列，不把 fixture 当线上数据。
- 不改 Agent Loop、金融数据中台、EvidenceCollector、Claim Checker、计算规则、数据库/SSE、原 Gold。不合并、不部署；Draft PR 等待评审与真实回归。

## 变更历史
- v1（2026-12-31）：用户确定官方九组 Skill 驱动策略，替换独立前置 Selector；保留旧 Jev 模块供已存评价及独立离线试验，不再被生产 Run 路径调用。

- v2（2026-12-31）：基于第一轮真实配对的召回偏差，只增强九 Skill 的准确接口索引使用与发现描述；Windows/PG 1267 通过，真实上游烟测通过。真实配对注册/取证 39/39，严格 16/20 vs 旧方案 19/20，Token/延迟仍退化，保留 Draft，发布门槛不通过。详见 [开发报告](../../docs/akshare-skill-delivery.md)。
