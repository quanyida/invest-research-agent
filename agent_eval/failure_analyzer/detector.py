"""Rules consume frozen signals. They neither rescore answers nor replay the Checker."""
from __future__ import annotations

from decimal import Decimal, InvalidOperation
import re

from agent_eval.core import normalize_case
from .models import Finding

_NUMBERS = re.compile(r"[+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?\s*([%％]|万?元|亿元|点|股|倍)?")
_TIMEOUT = re.compile(r"timeout|connection|rate.?limit|http[_ ](?:429|50[0234])|service.?unavailable|operationalerror", re.I)


def records(value):
    return [(i, row) for i, row in enumerate(value) if isinstance(row, dict)] if isinstance(value, list) else []


def terminal_status(row):
    return row.get("status", row.get("execution_status"))


def _same_number(a, b):
    try:
        return Decimal(str(a).replace(",", "")) == Decimal(str(b).replace(",", ""))
    except InvalidOperation:
        return False


def _mentions(text, value, unit):
    if value is None or not unit:
        return False
    for match in _NUMBERS.finditer(str(text or "")):
        seen = match[1]
        if seen and seen.replace("％", "%") == str(unit).replace("％", "%"):
            amount = match.group(0)[:-len(seen)].strip()
            if _same_number(amount, value):
                return True
    return False


_OPERATION_WORDS = {
    "mean": ("平均", "均值"), "weighted_mean": ("加权",), "sum": ("合计", "总和", "求和"),
    "percentage_change": ("同比", "环比", "增长率", "变动率"),
    "subtract": ("差额", "差值"), "add": ("相加", "合计"),
    "multiply": ("乘积",), "divide": ("比值", "比例", "倍"),
}


def _looks_like_target(claim, want):
    text = str(claim.get("text") or "")
    if not _mentions(text, want["value"], want.get("unit")):
        return False
    compact = re.sub(r"\s+", "", text)
    for key in ("entity", "period", "metric"):
        if key in want and str(want[key]).replace(" ", "") not in compact:
            return False
    marks = _OPERATION_WORDS.get(want.get("operation"))
    return not marks or any(mark in compact for mark in marks)


def _matching_receipt(receipt, targets):
    row = receipt.get("record") or {}
    return any(_same_number(row.get("output"), want["value"]) and row.get("output_unit") == want.get("unit")
               for want in targets)


def _claim_targets(trace):
    step = normalize_case(trace.case)["steps"][trace.step]
    expected = (step.get("expectations") or {}).get("process", {}).get("self_verification")
    if not isinstance(expected, dict):
        return []
    return [row for _, row in records(expected.get("claims")) if "value" in row]


def _score_flags(trace):
    flags = {}
    for i, check in records((trace.score_step or {}).get("checks")):
        pointer = f"/checks/{i}"
        if check.get("status") in {"error", "insufficient_data"}:
            flags.setdefault(check["status"], trace.rubric(pointer + "/status"))
        evidence = check.get("evidence")
        if isinstance(evidence, dict):
            failures = evidence.get("failures", [])
            if isinstance(failures, list):
                for j, failure in enumerate(failures):
                    if isinstance(failure, str):
                        flags.setdefault(failure.split(":", 1)[0], trace.rubric(f"{pointer}/evidence/failures/{j}"))
    return flags


def detect(trace):
    """Stable order is precedence of documented direct evidence, not assumed chronology."""
    if trace.status == "pass":
        return []
    report_ref = trace.rubric() if trace.score_step is not None else trace.gold()
    if trace.observation is None:
        return [Finding("F12", "evaluator_observation", "缺少冻结观测", "没有匹配到用例步骤的采集行",
                        "需核查冻结文件是否完整，不能推断模型表现。", "evaluator", "confirmed", (report_ref,))]
    o = trace.observation
    findings = []

    def add(category, key, symptom, proximate, cause, component, confidence, *refs):
        if not any(row.mechanism == key for row in findings):
            findings.append(Finding(category, key, symptom, proximate, cause, component, confidence, tuple(refs)))

    flags = _score_flags(trace)
    for flag in ("error", "insufficient_data"):
        if flag in flags:
            add("F12", "evaluator_observation", "评分器异常或观测不足",
                "评分结果明确标记异常/缺失", "先核对评分器和采集，不宜归咎 Agent。",
                "evaluator", "confirmed", flags[flag])
    gold_check = o.get("reference_validation")
    if (isinstance(gold_check, dict) and gold_check.get("status") == "contradicted"
            and gold_check.get("verified") is True and gold_check.get("basis")
            and "reference_error" in flags):
        add("F12", "evaluator_reference", "参考答案与已复核材料冲突",
            "观测含金标复核记录，评分器同时报告金标错误", "需要单独修订金标版本，不更改原判。",
            "evaluator", "confirmed", trace.ob("/reference_validation"), flags["reference_error"])

    error = str(o.get("error") or "")
    if (o.get("failure_layer") in {"model_runtime", "upstream", "infrastructure", "database"}
            and _TIMEOUT.search(error)):
        add("F11", "dependency_timeout", "模型或依赖没有完成请求", "运行分类和错误码都指向依赖层",
            "需核对依赖状态和请求边界；当前不能判模型理解失败。",
            "workflow", "confirmed", trace.ob("/failure_layer"), trace.ob("/error"))

    fault = o.get("fault") if isinstance(o.get("fault"), dict) else {}
    if isinstance(fault, dict) and fault.get("armed") and "fault_not_blocked_or_not_armed" in flags:
        add("F10", "runtime_boundary", "已注入的错误未得到预期拒绝",
            "评估的故障拒绝门槛未通过", "检查 Checker 的拒绝和交付路径，不归咎模型答复。",
            "harness", "probable", flags["fault_not_blocked_or_not_armed"], trace.ob("/fault/armed"))
    if ("invalid_receipt_delivered" in flags or "fenced_write_survived" in flags
            or "missing_persisted_result" in flags):
        flag = next(k for k in ("invalid_receipt_delivered", "fenced_write_survived", "missing_persisted_result") if k in flags)
        add("F10", "runtime_boundary", "交付未满足安全断言", "终态交付断言失败",
            "检查提交过滤、事务与回滚边界。", "harness", "confirmed", flags[flag])
    if error == "RunFenced" and o.get("failure_layer") != "expected_worker_fencing":
        add("F10", "unexpected_fence", "Run 失去 Worker 所有权", "记录到非计划的 RunFenced",
            "检查租约和接管日志，不从异常本身推断 Worker 缺陷。",
            "harness", "confirmed", trace.ob("/error"))

    # Definitive evaluation/infrastructure blockers preclude downstream causal guesses.
    if findings and findings[0].failure_category in {"F11", "F12"}:
        return findings

    checks = records(o.get("claim_checks"))
    claims = {row.get("claim_id"): (i, row) for i, row in records(o.get("claims")) if row.get("claim_id")}
    issues = [(i, j, ci, row, issue) for i, row in checks
              for j, issue in records(row.get("issues")) if (ci := issue.get("code"))]
    codes = {code: (i, j, row, issue) for i, j, code, row, issue in issues}

    def ck(code):
        i, j, _, _ = codes[code]
        return trace.ob(f"/claim_checks/{i}/issues/{j}")

    receipts = records(o.get("receipts"))
    audits = records(o.get("tool_calls"))
    targets = _claim_targets(trace)
    goal_failed = "missing_verified_claim" in flags
    valid = [(i, row) for i, row in receipts if row.get("valid") is True]
    if "limitation_not_stated" in flags:
        add("F08", "verification_limit_unstated", "没有如实说明验证限制",
            "冻结评分拒绝了答复中的限制说明",
            "可能把原始证据或手写算式误称为凭证；需要核对原答和未取得的凭证。",
            "system_prompt", "confirmed", flags["limitation_not_stated"], trace.ob("/answer"))
    if "invalid_calculation_receipt" in codes and not fault.get("armed"):
        refs = [ck("invalid_calculation_receipt")]
        refs.extend(trace.ob(f"/receipts/{i}/valid") for i, r in receipts if r.get("valid") is False)
        add("F05", "receipt_rejected", "凭证验证失败", "Checker 拒绝了引用的计算凭证",
            "凭证可能被篡改、引用错误或输入不可重放；需比对原始快照。",
            "harness", "confirmed", *refs)
    if scope_code := next((c for c in ("evidence_scope_mismatch", "fact_scope_mismatch") if c in codes), None):
        issue = codes[scope_code][3]
        if issue.get("fields"):
            add("F04", "scope_mismatch", "引用的数据口径不符", "Checker 明确给出了不一致字段",
                "需要复核选中的证据行，未能确定选错发生在哪一步。",
                "harness", "confirmed", ck(scope_code))
    for code in ("calculation_value_mismatch", "conflicting_calculations"):
        if code in codes and not fault.get("armed"):
            add("F05", "calculation_mismatch", "计算值不符或凭证冲突", "Checker 给出明确的计算诊断",
                "检查有序输入、口径、结果和最终陈述，没有证据表明算子本身出错。",
                "workflow", "confirmed", ck(code))

    if goal_failed:
        for i, check in checks:
            item = claims.get(check.get("claim_id"))
            if not item or check.get("status") != "unverified":
                continue
            ci, claim = item
            matched = [want for want in targets if _looks_like_target(claim, want)]
            if not matched:
                continue
            crefs = claim.get("evidence_ids")
            refs = [flags["missing_verified_claim"], trace.ob(f"/claims/{ci}"), trace.ob(f"/claim_checks/{i}"), trace.gold()]
            if claim.get("verification_status") == "unlinked" and crefs == []:
                text = str(claim.get("text") or "")
                next_claim = next((c for j, c in claims.values() if j == ci + 1), None)
                if (text.count("（") > text.count("）") and next_claim
                        and "）" in str(next_claim.get("text")) and next_claim.get("evidence_ids")):
                    add("F06", "claim_boundary_split", "结论和引用分到相邻候选",
                        "数字句带未闭合括注，后续候选持有引用",
                        "可能是括注里的分隔符截断了绑定；仅凭相邻不自动迁移引用。",
                        "harness", "probable", *refs, trace.ob(f"/claims/{ci+1}"))
                    continue
                for j, receipt in valid:
                    if _matching_receipt(receipt, matched):
                        refs.append(trace.ob(f"/receipts/{j}"))
                        break
                add("F06", "claim_missing_reference", "目标数值结论未绑定引用",
                    "目标数字已出现在正文，但该候选引用为空",
                    "可能在成文时只保留原值/表格出处；不能据此认定计算工具失败。",
                    "system_prompt", "confirmed", *refs)
            elif claim.get("verification_status") == "linked" and isinstance(crefs, list):
                local_codes = {item.get("code") for _, item in records(check.get("issues"))}
                if "calculation_scope_or_unit_mismatch" in local_codes:
                    hit = next((j for j, rec in valid if rec.get("evidence_id") in crefs
                                and _matching_receipt(rec, matched)), None)
                    if hit is not None:
                        add("F06", "receipt_scope_binding", "有效凭证未能绑定到同值结论",
                            "结论已引用有效凭证，但 Checker 未确认陈述口径",
                            "可能是表述与凭证语法未对齐，不能仅凭同值放宽口径。",
                            "harness", "probable", *refs, trace.ob(f"/receipts/{hit}"))
            elif claim.get("verification_status") == "invalid_reference":
                add("F06", "claim_wrong_reference", "结论引用不在本轮",
                    "绑定结果明确拒绝引用编号", "核对生成与引用传递环节。",
                    "harness", "confirmed", *refs)

    if "missing_successful_tools" in flags:
        fref = flags["missing_successful_tools"]
        errors = [(i, row) for i, row in audits if row.get("status") in {"error", "bad_request", "failed"}]
        if errors:
            i, _ = errors[0]
            add("F02", "tool_error", "必要工具未成功", "工具审计记录了失败",
                "结合错误码检查参数、调用和依赖，尚未证明是模型规划问题。",
                "tool", "confirmed", fref, trace.ob(f"/tool_calls/{i}"))
        elif isinstance(o.get("tool_calls"), list):
            add("F02", "required_tool_missing", "缺少必要的成功工具调用", "规则与完整调用审计一致",
                "检查工具可用性与选择条件，尚未定位由哪个决策环节遗漏。",
                "skill", "confirmed", fref, trace.ob("/tool_calls"))
    # Tool errors not relevant to the failed gate are not automatically causes.
    if "tool_call_failed" in flags:
        for i, row in audits:
            if row.get("status") in {"error", "failed", "bad_request", "timeout"}:
                add("F02", "tool_error", "工具调用失败", "失败断言和工具审计一致",
                    "检查参数与依赖；未证明规划出错。",
                    "tool", "confirmed", flags["tool_call_failed"], trace.ob(f"/tool_calls/{i}"))
                break
    evidence_key = "evidence" if "evidence" in o else "evidences"
    if "missing_evidence" in flags and o.get(evidence_key) == [] and any(row.get("status") == "ok" for _, row in audits):
        add("F03", "empty_evidence", "工具成功但证据台账为空",
            "已观测成功调用与空证据集合", "可能是源返回空或证据适配过滤，需查该调用原始结果。",
            "tool", "confirmed", flags["missing_evidence"], trace.ob(f"/{evidence_key}"), trace.ob("/tool_calls"))
    if "unverifiable_evidence_data" in codes:
        add("F03", "evidence_contract_missing", "缺少可核验的原始证据字段",
            "Checker 无法确认字段来源、主体、期间、单位或成功调用授权",
            "检查原始 DSH 字段契约和对应 ToolRecord；不能仅凭引用编号判断正确。",
            "tool", "confirmed", ck("unverifiable_evidence_data"))
    if "non_atomic_fact" in codes:
        add("F03", "atomic_evidence_missing", "缺少可用原子事实", "Checker 拒绝非原子输入",
            "检查源字段是否聚合、是否有相应原始行。",
            "tool", "confirmed", ck("non_atomic_fact"))
    for flag, category, mechanism, component, symptom in (
        ("required_plan_step_missing", "F01", "plan_steps_missing", "workflow", "缺少必要计划步骤"),
        ("unexpected_tools", "F02", "unexpected_tool", "workflow", "无必要或不允许的工具调用"),
        ("answer_scope_missing", "F07", "answer_coverage", "system_prompt", "答复缺所需口径"),
        ("missing_memory_recall", "F09", "memory_context_gap", "context", "召回或上下文缺失"),
    ):
        if flag in flags:
            add(category, mechanism, symptom, "评分规则报告相应失败",
                "需要回放相关阶段以区分行为、配置与观测遗漏。", component, "probable", flags[flag])

    note = trace.legacy_note
    if not findings and note and note.get("复核依据") and note.get("status") == trace.status:
        key = {"业务": ("F07", "legacy_business", "workflow"), "数据": ("F11", "legacy_data", "tool"),
               "评分": ("F12", "legacy_scoring", "evaluator")}.get(note.get("主因"))
        if key:
            fid, mechanism, component = key
            add(fid, mechanism, "既有 Answer Eval 复核记录", "沿用已有专项主因标签",
                "宽口径复核标签仅作待核线索，不重复计算旧判决。",
                component, "probable", report_ref, trace.legacy("/复核依据"), trace.legacy("/主因"))
    if not findings:
        add(None, "unknown", "存在失败或未评分步骤", "现有信号无法定位到具体环节",
            "保留为未知，补采轨迹后再分析。", None, "unknown", report_ref)
    return findings
