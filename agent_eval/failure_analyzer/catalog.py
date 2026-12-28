"""Stable failure categories and narrowly scoped, non-executable recommendations."""

TAXONOMY = {
    "F01": "任务理解与规划", "F02": "工具选择与调用", "F03": "Evidence 获取",
    "F04": "Evidence 使用", "F05": "计算与凭证", "F06": "Claim-Evidence Binding",
    "F07": "回答组织", "F08": "拒答与诚实性", "F09": "Memory / Context",
    "F10": "Harness / Runtime", "F11": "基础设施与外部依赖", "F12": "评估器与采集",
}
COMPONENTS = frozenset(("system_prompt", "skill", "tool", "workflow", "memory",
                        "context", "harness", "evaluator"))

# Keyed by mechanism, not just category: unrelated failures in one layer
# should not get the same recommendation.
RECIPES = {
    "plan_steps_missing": ("workflow", "补齐必要的计划步骤并记录选择条件。", "验证是否增加多余步骤或误触发取证。"),
    "tool_error": ("tool", "保存错误码、参数口径和替代路径；复跑有同类错误的用例。", "不要把上游错误重试成预算耗尽。"),
    "required_tool_missing": ("skill", "补足该工具的适用条件和成功标准，显式区分该用与不该用。", "验证普通事实题不发生过度调用。"),
    "unexpected_tool": ("workflow", "在已有足够原始证据时收敛取证计划。", "验证混合问题的必要调用没有被跳过。"),
    "empty_evidence": ("tool", "检查成功返回到证据台账的映射，并区分空结果与成功取证。", "保留无结果、合规过滤和私有召回的语义。"),
    "atomic_evidence_missing": ("tool", "核查原始字段和原子数据可追溯性，不能用聚合数据代替。", "不要把新字段标记为未经验证的原子证据。"),
    "scope_mismatch": ("harness", "针对已指明的主体、指标、期间或单位加同值异口径回归。", "不能因相近数字或相邻期间而放宽核验。"),
    "receipt_rejected": ("harness", "保留拒绝判定，并检查无效凭证不落库或发布。", "有效凭证及失败的审计记录仍应保留。"),
    "calculation_mismatch": ("workflow", "让结论引用核验通过的原计算结果；校对展示单位和舍入。", "不能把新一轮结果误绑定到旧凭证。"),
    "calculation_not_verified": ("tool", "复查原子输入、计算操作和凭证生成的明确错误码。", "无法证明算错时，保留未核验状态。"),
    "claim_missing_reference": ("system_prompt", "先试验让承载最终数字的独立结论句就地附有效引用。", "不得把邻段证据自动归给结论；检查无证据题不假引。"),
    "receipt_scope_binding": ("harness", "核对合法凭证对应的口径与结论语法；仅为可证明等价的表述加回归。", "错单位、错期及错主体仍必须拒绝。"),
    "claim_boundary_split": ("harness", "复现括注分隔符拆断结论与引用的问题，仅修复可证明闭合的边界。", "禁止把相邻但独立的结论合并或继承引用。"),
    "claim_wrong_reference": ("harness", "记录结论和显式引用映射的失配原因，并补失败样本。", "不可猜测两个独立结论共用证据。"),
    "answer_coverage": ("system_prompt", "验证已取得证据能否进入需要的最终答复及明确的边界说明。", "避免增加无关正文或绕过核验。"),
    "verification_limit_unstated": ("system_prompt", "明确区分正常算式与本轮有效凭证；没有凭证就直接说明。", "保留可核实的原数，不把未核验误作事实错误。"),
    "memory_context_gap": ("context", "回放上下文及召回结果，隔离历史注入和检索两个环节。", "不让私有或陈旧信息污染当期事实。"),
    "unexpected_fence": ("harness", "核对租约、Worker 归属与事务回滚轨迹，不重放旧写入。", "保留 Worker fencing，禁止无条件重试提交。"),
    "runtime_boundary": ("harness", "回放终态与交付记录，验证持久化与协议边界。", "不要掩盖原始执行错误或放松安全条件。"),
    "dependency_timeout": ("workflow", "隔离超时/限流，核对预算与错误归类，再分开重跑模型行为题。", "评估分母保留外部依赖错误。"),
    "evaluator_reference": ("evaluator", "把经复核的金标问题单独登记，固定原报告后另开版本重评。", "不回写既有成绩，不把待复核猜测作金标。"),
    "evaluator_observation": ("evaluator", "补采缺失字段或修复评分器，再沿用冻结规则复查。", "区分未采集与已采集为空。"),
    "legacy_business": ("workflow", "沿用原专项人工复核建议做独立业务回放。", "宽口径旧标签不能证明某个生产步骤是根因。"),
    "legacy_data": ("tool", "沿用原专项人工复核建议单独验证依赖和数据。", "同现的限流不是因果证据。"),
    "legacy_scoring": ("evaluator", "沿用原专项人工复核建议单独复查金标或判分。", "不得改变原专项归档结论。"),
}
