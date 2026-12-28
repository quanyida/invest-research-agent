# REQ-AGENT-032 · Failure Analyzer

状态：DEV_DONE。基线 905f088，含 PR #43、#44、#45、#46。

在 agent_eval 下只读消费 Case、Observation、Report。覆盖 F01–F12，区分失败表现、近因和假设；证据不足则保留 unknown。按机制聚类，建议绑定组件、证据、风险与验证用例。输出 JSON、Case Markdown、Cluster Markdown；可选模型假设独立校验，不覆盖确定性结果。

验收：A01–A10，真实冻结轨迹，既有 Answer V2 归档，指纹、重复运行及相关回归。不改生产服务、Prompt、Skill、Tool、Workflow、评分规则、金标或数据表；不自动执行建议。
