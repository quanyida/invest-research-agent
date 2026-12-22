from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from agent_service.agents.answer_format import answer_is_complete
from agent_service.agents.verify import VerifyResult, strip_citations, verify_answer, verify_raw_answer
from packages.citations import build_citation_support, mask_code


@dataclass
class GuardResult:
    answer: str
    verify: VerifyResult
    answer_quality: str
    quality_issues: list[dict[str, Any]]
    repaired: bool


def guard_answer(
    raw_answer: str,
    evidences: list[dict[str, Any]],
    *,
    verify_numbers: bool = True,
    errors: list[str] | None = None,
    empty_results: int = 0,
    public_search_failed: bool | None = None,
) -> GuardResult:
    """Validate citations and flag gaps without guessing supporting facts."""
    text = (raw_answer or "").strip()
    facts = [fact for item in evidences for fact in item.get("facts") or []]
    structured = verify_numbers and bool(facts)
    ids = [{"id": fact.get("fact_id")} for fact in facts] if structured else evidences
    answer, result = verify_raw_answer(text, ids)
    issues = []
    if not evidences and not empty_results:
        failed = bool(errors) if public_search_failed is None else public_search_failed
        notice = "检索服务调用失败，本次无法核实" if failed else "本轮未执行公开检索，相关信息未经核实"
        # Only correct assertions of execution, not instructions, negations or examples.
        negative = r"(?:未发现|没有发现|未找到|没有找到|未查到|无相关|没有相关)"
        claims = list(re.finditer(
            r"(?m)(?:^|(?<=[。！？；，：]))[ \t]*(?:[-*] )?"
            r"(?P<claim>(?:(?:我(?:们)?)?(?:经过|经|已完成|已经|已)(?:联网|公开)?(?:检索|搜索|查阅)"
            rf"|(?:通过)?(?:检索|搜索|查询)[^。！？；\n|]{{0,40}}?{negative}"
            r"|(?:未能?|没有)(?:检索|搜索)到)"
            r"(?!失败|服务|出错|超时|未完成|了?(?:历史|记忆|会话|聊天))[^，,。！？；\n|]*"
            rf"(?:[，,][ \t]*{negative}[^，,。！？；\n|]*)?)",
            mask_code(answer),
        ))
        for claim in reversed(claims):
            answer = answer[:claim.start("claim")] + notice + answer[claim.end("claim"):]
        if claims:
            issues.append({"code": "unsupported_search_claim", "count": len(claims)})
            result.issues.append("检索声明与本轮执行记录不符")
            result.passed = False
    body = strip_citations(answer).strip()
    # Removing valid references can leave the label of a source list dangling.
    if "\n" in body and body.endswith("：") and re.search(r"：\s*(?:\[E\d+-\d+\]\s*)+$", answer):
        body = body[:-1]
    if not answer_is_complete(body):
        raise RuntimeError("INCOMPLETE_ANSWER")

    if errors:
        issues.append({"code": "tool_failure", "reasons": errors[:20]})
    if empty_results:
        issues.append({"code": "empty_result", "count": empty_results})
    gap = bool(issues)
    if result.removed_citations:
        issues.append({"code": "invalid_citation", "count": result.removed_citations})
    if ids and not result.cited_fact_ids:
        issues.append({"code": "missing_citation"})
    if structured:
        numeric = verify_answer(answer, evidences)
        result.mode = "fact"
        result.number_count = numeric.number_count
        result.conflicts = numeric.conflicts
        if numeric.unverified:
            issues.append({"code": "unverified_number", "count": len(numeric.unverified)})
            result.passed = False
            result.issues.append("部分数值未能与结构化引用核对")
            if numeric.conflicts:
                answer += "\n\n提示：部分数值与所引数据不一致，请核对原始口径后再使用。"
    elif evidences:
        # Web snippets cannot establish the unit, reporting period or derivation.
        result.number_count = len(re.findall(
            r"[€£$¥￥][+-]?\d+(?:,\d{3})*(?:\.\d+)?(?!\d|[,.]\d|\s*[-+/=\\$])"
            r"|\d+(?:\.\d+)?\s*(?:[%％]|[亿万美港]?元|倍|股|个百分点|bp)", mask_code(answer)))
        if result.number_count:
            issues.append({"code": "unverified_number", "count": result.number_count})

    quality = "normal"
    if gap and not evidences:
        quality = "insufficient_evidence"
    elif not result.passed or (not structured and result.number_count):
        quality = "unverified"
    elif gap:
        quality = "partial"
    return GuardResult(answer, result, quality, issues, answer != text)


def verify_payload(
    result: VerifyResult,
    answer: str | None = None,
    evidences: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    payload = {
        "passed": result.passed,
        "mode": result.mode,
        "issues": result.issues[:20],
        "unverified": result.unverified[:20],
        "cited_fact_ids": result.cited_fact_ids[:100],
        "number_count": result.number_count,
        "numeric_conflicts": result.conflicts,
        "removed_citations": result.removed_citations,
        "removed_citation_ids": result.removed_citation_ids[:20],
        "normalized_citations": result.normalized_citations,
    }
    if answer is not None and evidences is not None:
        payload["citation_support"] = build_citation_support(answer, evidences)
    return payload
