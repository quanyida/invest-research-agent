from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from decimal import Decimal
from typing import Any

from agent_service.agents.answer_format import answer_is_complete
from agent_service.agents.claim_evidence import Claim, bind_claims
from agent_service.agents.verify import VerifyResult, strip_citations, verify_answer, verify_raw_answer
from packages.citations import build_citation_support, mask_code


@dataclass
class GuardResult:
    answer: str
    verify: VerifyResult
    answer_quality: str
    quality_issues: list[dict[str, Any]]
    repaired: bool
    claims: list[Claim] = field(default_factory=list)


def _arithmetic_warnings(answer: str) -> list[str]:
    """Recompute standalone equalities only. Never guess units or rewrite source values."""
    number = r"([+-]?\d{1,16}(?:\.\d{1,8})?)"
    money = r"(百万|十亿|亿|万|千|)(美元|港元|元)"
    unit = r"((?:百万|十亿|亿|万|千)?(?:美元|港元|元)|%|个百分点)"
    scales = {"": 1, "千": 1000, "万": 10000, "百万": 10**6, "亿": 10**8, "十亿": 10**9}
    warnings = []
    body = re.sub(r"~~~.*?~~~", "", answer, flags=re.S)
    for part in re.split(r"[\n：:。；]", mask_code(body)):
        if "=" not in part:
            continue
        expr = re.sub(r"(?<=\d),(?=\d{3}(?!\d))|\s+|\*\*", "", part)
        expr = expr.replace("−", "-").replace("％", "%").replace(r"\%", "%")
        expr = re.sub(r"\((-?\d+(?:\.\d+)?%)\)", r"\1", expr)
        addition = re.fullmatch(number + unit + r"([+-])" + number + unit + "=" + number + unit, expr)
        conversion = re.fullmatch(number + money + "=" + number + money, expr)
        if addition:
            a, u, op, b, v, actual, target = addition.groups()
            if u != v or not (u == target or (u == "%" and target == "个百分点")):
                continue
            expected = Decimal(a) + (Decimal(b) if op == "+" else -Decimal(b))
        elif conversion:
            a, u, currency, actual, v, other = conversion.groups()
            if currency != other or u == v:
                continue
            expected = Decimal(a) * scales[u] / scales[v]
            target = v + currency
        else:
            continue
        if expected != Decimal(actual):
            warnings.append(f"按式中原数复算，{expr.split('=')[0]} 应为 {expected.normalize():f}{target}。")
    return warnings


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
    claim_text = text  # Preserve attempted IDs before the existing Guard removes them.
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
            # Do not deliver superseded execution assertions as final Claims.
            claim_text = answer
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

    warnings = _arithmetic_warnings(answer)
    if warnings:
        answer += "\n\n复算提示：" + "".join(warnings)
        issues.append({"code": "arithmetic_conflict", "count": len(warnings)})
        result.issues.append("算式与结果不一致")
        result.passed = False
    quality = "normal"
    if gap and not evidences:
        quality = "insufficient_evidence"
    elif not result.passed or (not structured and result.number_count):
        quality = "unverified"
    elif gap:
        quality = "partial"
    known_ids = {
        str(item.get("citation_id") or item.get("id"))
        for item in ids
        if item.get("citation_id") or item.get("id")
    }
    claims = bind_claims(claim_text, known_ids)
    return GuardResult(answer, result, quality, issues, answer != text, claims)


def verify_payload(
    result: VerifyResult,
    answer: str | None = None,
    evidences: list[dict[str, Any]] | None = None,
    *,
    claims: list[Claim] | None = None,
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
    if claims is not None:
        payload["claims"] = [asdict(claim) for claim in claims]
    return payload
