# REQ-EVAL-021 · 投研专业能力对照实验

v1 · DEV_DONE · P1

依据《投研Agent评估》，在 [架构](../../docs/architecture.md) 和 [契约](../../docs/service-contracts.md) 范围内验证当前投研聊天相对普通搜索问答的增益。仅扩展 Answer Eval，保留历史题库和 Memory Eval，不改变 Core、生产提示词、工具、Skill、数据库和数据源。

## 范围和验收

1. investment_capability_v1 设 48 道独立单轮题。财务、口径、产业链、传导、反转、估值、事件和风险各 6 题，分别配 2 道固定输入、2 道 Tavily 研究和 2 道混合题。固定输入提供明确参考，期望不传给被测模型。
2. 本地 API、Agent API、Worker 实跑投研聊天。普通问答使用相同模型、搜索接口、聊天预算和问题。保存工具、证据、回答、耗时、用量与异常。只关闭本轮启动的服务。
3. 复用 Rubric、Evaluator、Assessment、Report。事实、财务、方法、产业链、逻辑、证据、风险分别占 20、15、15、10、15、15、10%。只评适用维度，工具仅作诊断。检索失败、证据不足、未搜索和分析错误分开，报告配对覆盖和缺失原因。
4. 验证题库、权重、裁判回放、异常归因与配对统计，运行 agent_eval 回归。交付可追溯的报告、开发交接与草稿 PR。按用户授权由 Codex 本地验证，不合并。

## 风险与变更历史

v1 首次登记。真实调用有费用。网页结果可能漂移，同模型裁判可能偏好自身风格，需抽检原文，不能用模拟结果填补缺失。

交付记录见[评估报告](../../docs/Answer-Eval/Investment-Capability-Eval-Report.md)及[开发交接](../../development/handoffs/REQ-EVAL-021-developer-report.md)。
