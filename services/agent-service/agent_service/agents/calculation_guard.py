"""Verify math tied to cited Calculation Receipts, not the answer's factual claims.

No Claim model, fact extraction, LLM or network call. A successful verdict
means the authorized receipt replayed and a single explicit nearby amount
agrees with that receipt; it is NOT a statement of semantic entailment.
"""
from __future__ import annotations

import re
from collections import defaultdict
from decimal import Decimal, DecimalException, localcontext, ROUND_HALF_EVEN
from typing import Any

from agent_service.agents.calculation_receipt import EvidenceInputs, KIND, authorized_receipt
from agent_service.agents.evidence_values import _NUMBER, _UNITS, _clean, _value
from packages.citations import CITATION_BLOCK_RE, CITATION_RE, mask_code

_BOUNDARY = re.compile(r"[。！？；!?;\n]|\.(?=\s|$)")
_POSITIVE = re.compile(r"(?:增长|上升|增加|上涨|提高)\s*(?:约\s*)?$")
_NEGATIVE = re.compile(r"(?:下降|减少|下滑|下跌|降低)\s*(?:约\s*)?$")


def _number(text: str, expected_unit: str):
    """One explicitly stated numeric amount ending immediately before citation.

    Reject ranges, multiple amounts, ambiguous prose/parenthetical expressions.
    Unitless amounts and units outside the receipt's known vocabulary abstain.
    Decimal values with thousands separators and Markdown emphasis are safe.
    """
    text = _clean(text).replace("**", "").replace("__", "").replace("−", "-")
    text = text.strip().rstrip("。！？；!?;").strip()
    units = "|".join(re.escape(u) for u in sorted({*_UNITS, expected_unit, "倍"}, key=len, reverse=True))
    matches = list(re.finditer(rf"(?<![\d.,+\-])(?P<num>{_NUMBER})\s*(?P<unit>{units})", text))
    if len(matches) != 1:
        return None
    match = matches[0]
    if text[match.end():].strip():
        return None
    before = text[:match.start()]
    # Do not interpret a digit from a malformed number or numeric interval.
    if (re.search(r"[\d.](?:\s+|\s*[-~～至到+×*/÷^]\s*)$", before)
            or re.search(r"\d[eE][+-]?\s*$", before)
            or re.search(r"(?:[<>≤≥]|不超过|不低于|大于|小于|至少|至多|超过|不足)\s*$", before)):
        return None
    amount = _value(match["num"])
    if amount is None:
        return None
    unit = match["unit"]
    if unit == "%":
        if _NEGATIVE.search(before):
            # "下降20%" means -20%; an explicit plus contradicts the word.
            if match["num"].startswith("+"):
                return None
            amount = -abs(amount)
        elif _POSITIVE.search(before) and amount < 0:
            return None
    return amount, unit


def _matches(actual: Decimal, unit: str, expected: Decimal, expected_unit: str) -> bool | None:
    """Compare in the displayed unit and at its explicitly stated decimal precision.

    No approximate relative tolerance. Only explicitly declared same-dimension
    unit conversions and ROUND_HALF_EVEN display rounding are accepted.
    """
    try:
        with localcontext() as ctx:
            ctx.prec = 72
            ctx.rounding = ROUND_HALF_EVEN
            if unit != expected_unit:
                a, b = _UNITS.get(unit), _UNITS.get(expected_unit)
                if not a or not b or a[0] != b[0]:
                    return None
                expected = expected * b[1] / a[1]
            return actual == expected.quantize(Decimal(1).scaleb(actual.as_tuple().exponent))
    except DecimalException:
        return None


def check_calculations(answer: str, evidences: list[dict[str, Any]], *,
                       tool_audits: list[dict[str, Any]], run_id: Any) -> list[dict[str, Any]]:
    current = [e for e in evidences if run_id and e.get("run_id") == str(run_id)]
    derived = [e for e in current if e.get("evidence_type") == KIND]
    if not derived:
        return []
    masked = mask_code(answer)
    blocks = list(CITATION_BLOCK_RE.finditer(masked))
    refs = {e.get("citation_id") or e.get("id"): e for e in derived}
    if not any(any(m[1] in refs for m in CITATION_RE.finditer(block[0])) for block in blocks):
        return []
    index = EvidenceInputs(run_id, current, tool_audits)
    valid = {key: e["calculation_receipt"] for key, e in refs.items()
             if authorized_receipt(e, index, tool_audits)}
    scopes = defaultdict(list)
    for key, receipt in valid.items():
        scopes[receipt["scope"]["claim_prefix"]].append((key, receipt))
    checks = []
    previous_end = 0
    for block in blocks:
        ids = list(dict.fromkeys(m[1] for m in CITATION_RE.finditer(block[0]) if m[1] in refs))
        local = masked[previous_end:block.start()].rstrip()
        previous_end = block.end()
        # Citation after sentence punctuation is still attached to that sentence.
        local = local.rstrip("。！？；!?;.").rstrip()
        local = _BOUNDARY.split(local)[-1]
        local = local.lstrip(" \t，,、")
        for key in ids:
            check = {"evidence_id": key, "status": "unverified",
                     "receipt_verified": key in valid, "issues": []}
            checks.append(check)
            if key not in valid:
                check.update(status="invalid_receipt", issues=[{"code": "invalid_calculation_receipt"}])
                continue
            receipt = valid[key]
            check.update(receipt_id=receipt["receipt_id"], operation=receipt["operation"],
                         expected=receipt["output"], expected_unit=receipt["output_unit"])
            comparable = scopes[receipt["scope"]["claim_prefix"]]
            if len({(r["output"], r["output_unit"]) for _, r in comparable}) > 1:
                check.update(status="conflict", issues=[{"code": "conflicting_calculations", "receipts": [
                    {"evidence_id": k, "receipt_id": r["receipt_id"], "value": r["output"], "unit": r["output_unit"]}
                    for k, r in comparable]}])
                continue
            if len(ids) != 1:
                check["issues"].append({"code": "ambiguous_calculation_reference"})
                continue
            parsed = _number(local, receipt["output_unit"])
            if parsed is None:
                check["issues"].append({"code": "ambiguous_calculation_amount"})
                continue
            amount, unit = parsed
            check.update(actual=format(amount, "f"), actual_unit=unit)
            matches = _matches(amount, unit, Decimal(receipt["output"]), receipt["output_unit"])
            if matches is None:
                check["issues"].append({"code": "calculation_unit_mismatch"})
            elif matches:
                check["status"] = "recomputed"
            else:
                check.update(status="mismatch", issues=[{"code": "calculation_value_mismatch"}])
    return checks
