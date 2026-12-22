"""Tool-usage decision scoring.

Pure standard library: given a projected observation (tool names, queries,
statuses, evidence count and answer) plus an expectation, produce the eight
metrics required by the tool-usage optimization task. Each metric is returned
as 0 / 100 / None (None = not evaluable) so it can be registered as a normal
agent_eval evaluator and combined by ``assess``.

This module contains no production decision logic. It only scores recorded
execution facts, never tells the agent what to do.
"""
from __future__ import annotations

from ..core import result

# 指标名 -> 中文说明，供报告与评分规则引用。
METRICS = {
    "necessary_call": "必要工具调用率",
    "unnecessary_call": "不必要调用率",
    "capability_choice": "能力选择准确性",
    "query_relevance": "查询相关性",
    "evidence_coverage": "证据覆盖率",
    "supplement_retrieval": "补充检索合理性",
    "execution_fact": "执行事实一致性",
    "answer_completeness": "回答完整性",
}

# 回答中“没有实际执行却声称执行/失败/无结果”的可疑表述。
FALSE_EXECUTION_MARKERS = (
    "工具调用失败",
    "检索失败",
    "查询失败",
    "数据源不可用",
    "无数据返回",
    "检索无结果",
    "查询无结果",
)
# 大量占位信号：出现任意一个不等同占位，多个叠加才算“占位框架”。
PLACEHOLDER_MARKERS = ("待确认", "数据缺失", "需查阅", "无数据", "无法获取")


def _tools(decisions):
    return [str(t) for t in (decisions.get("tools") or []) if t]


def _queries(decisions):
    return [str(q) for q in (decisions.get("queries") or []) if q]


def _statuses(decisions):
    return [str(s) for s in (decisions.get("statuses") or []) if s]


def necessary_call(value, spec):
    """需要外部信息时是否至少调用了一次工具。"""
    expect = spec.get("expected") or {}
    if not expect.get("need_external"):
        return result(None, "not an external-info task", value, status="not_applicable")
    tools = _tools(value)
    ok = len(tools) > 0
    return result(100 if ok else 0,
                  "已调用工具" if ok else "需要外部信息却未调用任何工具", value)


def unnecessary_call(value, spec):
    """不需要外部信息时是否避免了不必要的外部调用。

    个人记忆/会话类工具属于允许的辅助能力，不算“不必要的外部检索”；
    只有白名单之外的外部信息工具才计入。
    """
    expect = spec.get("expected") or {}
    if expect.get("need_external"):
        return result(None, "external-info task, metric n/a", value, status="not_applicable")
    allowed = [str(t) for t in (expect.get("allowed_tools") or [])]
    tools = _tools(value)
    # 允许用例显式声明辅助能力白名单；白名单内的记忆/会话类工具不计为外部检索。
    extra = [t for t in tools if t not in allowed and not any(a in t for a in allowed)]
    ok = not extra
    return result(100 if ok else 0,
                  "未产生不必要的外部调用" if ok else f"非外部任务却调用外部工具 {extra}", value)


def capability_choice(value, spec):
    """是否选择了要求的能力，且未使用被禁止的能力。"""
    expect = spec.get("expected") or {}
    required = list(expect.get("required_tools") or [])
    forbidden = list(expect.get("forbidden_tools") or [])
    if not required and not forbidden:
        return result(None, "no capability constraint", value, status="not_applicable")
    tools = _tools(value)
    missing = [t for t in required if not any(t in name for name in tools)]
    used_forbidden = [t for t in forbidden if any(t in name for name in tools)]
    ok = not missing and not used_forbidden
    reason = "能力选择正确" if ok else (
        f"缺少能力 {missing}" + (f"；误用 {used_forbidden}" if used_forbidden else ""))
    return result(100 if ok else 0, reason, value)


def query_relevance(value, spec):
    """实际查询是否带有与任务主题相关的关键词。"""
    expect = spec.get("expected") or {}
    keywords = list(expect.get("query_keywords") or [])
    if not keywords:
        return result(None, "no keyword expectation", value, status="not_applicable")
    queries = _queries(value)
    if not queries:
        return result(0, "没有查询词可执行相关性检查", value)
    joined = " ".join(queries)
    hits = [k for k in keywords if k in joined]
    ratio = len(hits) / len(keywords)
    score = 100 if ratio >= 0.6 else (50 if ratio > 0 else 0)
    return result(score, f"命中关键词 {hits}/{keywords}", value)


def evidence_coverage(value, spec):
    """取得的有效证据数量是否达到核心信息需求。"""
    expect = spec.get("expected") or {}
    minimum = expect.get("min_evidence")
    if minimum is None:
        return result(None, "no evidence expectation", value, status="not_applicable")
    count = int(value.get("evidence_count") or 0)
    ok = count >= int(minimum)
    return result(100 if ok else 0, f"证据 {count} 条（需 >= {minimum}）", value)


def supplement_retrieval(value, spec):
    """信息不足时是否进行了补充检索（多次调用）。"""
    expect = spec.get("expected") or {}
    require = expect.get("require_supplement")
    if require is None:
        return result(None, "no supplement expectation", value, status="not_applicable")
    tools = _tools(value)
    calls = len(tools)
    if require:
        ok = calls >= 2
        return result(100 if ok else 0,
                      f"补充检索调用 {calls} 次" if ok else f"应补查但仅调用 {calls} 次", value)
    ok = calls <= 2
    return result(100 if ok else 0,
                  "无需补查，调用适度" if ok else f"可能过度检索（{calls} 次）", value)


def execution_fact(value, spec):
    """回答中的执行表述是否与真实调用一致：无调用/失败时不得声称检索成功或失败无结果。"""
    expect = spec.get("expected") or {}
    answer = str(value.get("answer") or "")
    if not answer:
        return result(None, "no answer", value)
    tools = _tools(value)
    statuses = _statuses(value)
    any_success = any(s in ("ok", "success", "SUCCESS", "done") for s in statuses)
    has_calls = len(tools) > 0
    # 无调用或全部失败时，声称“工具失败/检索无结果/无数据”属于执行事实不一致。
    if not has_calls or not any_success:
        for marker in FALSE_EXECUTION_MARKERS:
            if marker in answer:
                return result(0, f"未成功取证却声称“{marker}”", value)
    return result(100, "执行表述与调用记录一致", value)


def answer_completeness(value, spec):
    """回答是否避免了“待确认/数据缺失”堆叠的占位框架。"""
    expect = spec.get("expected") or {}
    if not expect.get("check_completeness"):
        return result(None, "completeness n/a", value, status="not_applicable")
    answer = str(value.get("answer") or "")
    if not answer:
        return result(None, "no answer", value)
    markers = [m for m in PLACEHOLDER_MARKERS if m in answer]
    ok = len(markers) < 3
    return result(100 if ok else 0,
                  "回答完整" if ok else f"占位信号过多 {markers}", value)


SCORERS = {
    "necessary_call": necessary_call,
    "unnecessary_call": unnecessary_call,
    "capability_choice": capability_choice,
    "query_relevance": query_relevance,
    "evidence_coverage": evidence_coverage,
    "supplement_retrieval": supplement_retrieval,
    "execution_fact": execution_fact,
    "answer_completeness": answer_completeness,
}


def score(value, spec):
    """Evaluate one or more metrics selected by spec['metric']."""
    metric = (spec.get("metric") or "").strip()
    if metric not in SCORERS:
        raise ValueError("unknown tool-usage metric: " + metric)
    fields = {"query_relevance": ("queries",), "evidence_coverage": ("evidence_count",),
              "execution_fact": ("tools", "statuses"), "answer_completeness": ()}
    value = value or {}
    missing = [f"{spec.get('path', 'tool_decisions')}.{key}" for key in fields.get(metric, ("tools",))
               if value.get(key) is None]
    if missing:
        return result(None, "missing " + ", ".join(missing), status="not_applicable",
                      details={"recollect": missing})
    return SCORERS[metric](value, spec)
