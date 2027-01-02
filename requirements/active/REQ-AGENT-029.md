# REQ-AGENT-029：确定性 Claim Checker

状态：DEV_DONE（历史能力；2027-01-02 起仅离线 Eval）

在 PR #43 的 Claim 绑定之后读取本轮引用到的事实。对可识别的单指标数值陈述，只按明确主体、指标、期间和可转换单位做十进制精确比较。冲突不选边，保留来源及原值。命中本轮证据为 sourced，不能核验为 unverified；没有运行时计算凭证，不生成 recomputed。关联状态仍独立，核验诊断不修改回答、Run 状态和旧 Guard 判定。

支持本轮结构化 facts 和单个 AKTools 日线收盘字段映射；不猜测 PDF、原始 JSON 或 HTML 中的其他字段，不拿聚合字段做计算。通过 RunResult.meta.verify.claim_checks 回传。不改 EvidenceCollector、数据库、前端或离线评测。

## 2027-01-02 范围修订（PR #62）

原线上 Claim 绑定和普通事实结构化核验退出 Agent Runtime，代码及原判分约束保留于 `agent_eval/self_verification/`，由离线评估从回答、Evidence 和 Tool Audit 重建。线上只保留引用合法性、现有证据/工具边界及数学计算核验，不生成新的 Claim ID 或 claim_checks；已有历史元数据仍可读。
