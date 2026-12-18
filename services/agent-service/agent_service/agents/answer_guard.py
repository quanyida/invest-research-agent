from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from agent_service.agents.answer_format import answer_is_complete
from agent_service.agents.verify import VerifyResult, strip_citations, verify_answer, verify_raw_answer
from packages.citations import build_citation_support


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
) -> GuardResult:
    """Only change citation syntax and flag unresolved structured discrepancies."""
    text = (raw_answer or "").strip()
    facts = [fact for item in evidences for fact in item.get("facts") or []]
    structured = verify_numbers and bool(facts)
    ids = [{"id": fact.get("fact_id")} for fact in facts] if structured else evidences
    answer, result = verify_raw_answer(text, ids)
    if not answer_is_complete(strip_citations(answer)):
        raise RuntimeError("INCOMPLETE_ANSWER")

    issues = []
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
        result.number_count = len(re.findall(r"\d+(?:\.\d+)?\s*(?:[%％]|[亿万美港]?元|倍|股|个百分点|bp)", answer))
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
