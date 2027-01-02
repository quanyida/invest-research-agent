"""Deterministic, diagnostic-only comparison against this Run's cited original Evidence."""
from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import asdict, dataclass, field
from decimal import Decimal, localcontext
from typing import Any, Literal

from agent_service.agents.evidence_values import (
    _clean, _DERIVED, _NUMBER, _period, _UNITS, _value,
)
from agent_service.agents.calculation_receipt import EvidenceInputs, KIND, authorized_receipt
from agent_eval.self_verification.claim_evidence import Claim
from packages.citations import mask_code

_METRICS = {
    "营业总收入": "营业总收入", "营业收入": "营业收入", "营收": "营业收入",
    "净利润": "净利润", "归母净利润": "归母净利润",
    "归属于上市公司股东的净利润": "归母净利润",
    "销售毛利率": "销售毛利率", "毛利率": "销售毛利率",
    "资产总计": "资产总计", "总资产": "资产总计",
    "收盘点位": "收盘点位", "收盘价": "收盘价", "总股本": "总股本",
}
_PERIOD = r"(?:\d{4}\s*(?:-\s*\d{1,2}\s*-\s*\d{1,2}|年\s*\d{1,2}\s*月\s*\d{1,2}\s*日|年\s*第?\s*[1-4]\s*季度|年(?:度)?|[Qq]\s*[1-4]))"
_ASSERTION = re.compile(
    rf"(?P<entity>[\w·.\-]{{1,36}}?)\s*[（(]?(?P<period>{_PERIOD})[）)]?\s*的?\s*"
    rf"(?P<metric>{'|'.join(_METRICS)})\s*(?:为|是|[:=]|达(?:到)?)?\s*"
    rf"(?P<value>{_NUMBER})\s*(?P<unit>{'|'.join(_UNITS)})"
)
@dataclass(frozen=True, slots=True)
class NumericClaim:
    entity: str
    metric: str
    value: str
    unit: str
    period: str


@dataclass(slots=True)
class ClaimCheck:
    claim_id: str
    status: Literal["sourced", "recomputed", "unverified"] = "unverified"
    extracted: NumericClaim | None = None
    matched_evidence_ids: list[str] = field(default_factory=list)
    issues: list[dict[str, Any]] = field(default_factory=list)


_CITATION_LABEL = re.compile(r"[,，]\s*(?:引用编号为|证据编号为|引用[:：]|证据[:：])\s*$")


def _claim_text(claim: Claim) -> str:
    text = _clean(mask_code(claim.text)).replace("−", "-").replace("**", "").replace("__", "")
    plain = _CITATION_LABEL.sub("", text) if claim.evidence_ids else text
    # A trailing label is not a second assertion. The closed numeric grammar
    # still has to match the entire remaining sentence, with all scope present.
    if "ambiguous_citation_scope" in claim.issues and plain == text:
        base, unit = _annual_annotation(plain)
        # Only closed equivalent-unit/annual-scope forms can safely retain one
        # reference for the entire assertion. Never split and spread a citation.
        if not ((unit is not None and _ASSERTION.fullmatch(base)) or _conversion_claim(plain)):
            return ""
    return plain


def _calculation_text(text: str) -> str:
    return re.sub(r"(?<=[\u3400-\u9fff、])\s+(?=[\u3400-\u9fff\d、])|(?<=\d)\s+(?=[\u3400-\u9fff、])",
                  "", _clean(text))


def _annual_annotation(text):
    match = re.fullmatch(r"(.*?)\s*\(按年报口径\s*,\s*单位\s*:\s*([^()]+)\)", text)
    return (match[1].rstrip(), _clean(match[2])) if match else (text, None)


def _parse_assertion(text):
    match = _ASSERTION.fullmatch(text)
    if not match:
        return None
    entity, period, metric, value, unit = (match[k] for k in ("entity", "period", "metric", "value", "unit"))
    if not (normalized := _period(period)):
        return None
    return NumericClaim(entity, _METRICS[metric], str(_value(value)), unit, normalized)


def _conversion_claim(text):
    # Same explicit subject, metric and period, one redundant equivalent
    # currency representation. Validate BOTH amounts and any stated formula.
    units = "|".join(map(re.escape, _UNITS))
    match = re.fullmatch(
        rf"(?P<base>.*?)\s*,\s*(?:即|折合)\s*(?P<value>{_NUMBER})\s*(?P<unit>{units})"
        rf"(?:\s*\(按\s*(?P<a>{_NUMBER})\s*(?P<op>[÷×*/])\s*(?P<b>{_NUMBER})\s*换算\))?",
        text)
    if not match or not (first := _parse_assertion(match["base"].rstrip())):
        return None
    value, unit = _value(match["value"]), match["unit"]
    old, converted = _normalized(first.value, first.unit), _normalized(value, unit)
    if (value is None or first.unit == unit or old != converted
            or old is None or old[0] not in {"CNY", "USD", "HKD", "share"}):
        return None
    if match["a"] is not None:
        lhs, rhs = _value(match["a"]), _value(match["b"])
        if lhs != Decimal(first.value) or rhs is None or rhs <= 0:
            return None
        with localcontext() as ctx:
            ctx.prec = 64
            if ((lhs / rhs if match["op"] in {"÷", "/"} else lhs * rhs) != value):
                return None
    return NumericClaim(first.entity, first.metric, str(value), unit, first.period)


def _extract(claim: Claim) -> NumericClaim | None:
    raw = _claim_text(claim)
    if converted := _conversion_claim(raw):
        return converted
    text, annotation_unit = _annual_annotation(raw)
    claim_value = _parse_assertion(text)
    if claim_value and annotation_unit is not None and (
            annotation_unit != claim_value.unit or not claim_value.period.endswith("年")):
        return None
    return claim_value


def _normalized(value, unit):
    parsed = _value(value)
    if parsed is None or unit not in _UNITS:
        return None
    kind, factor = _UNITS[unit]
    with localcontext() as ctx:
        ctx.prec = 64
        return kind, parsed * factor


def _check(claim: Claim, evidence_by_id, inputs) -> ClaimCheck:
    check = ClaimCheck(claim.claim_id, extracted=_extract(claim))
    target = check.extracted
    if target is None:
        code = "calculation_receipt_missing" if _DERIVED.search(claim.text) else "unsupported_claim"
        check.issues.append({"code": code})
        return check
    expected = _normalized(target.value, target.unit)
    _, annotation_unit = _annual_annotation(_claim_text(claim))
    usable = []
    for ref in claim.evidence_ids:
        if ref not in evidence_by_id:
            check.issues.append({"code": "missing_evidence", "evidence_id": ref})
            continue
        cells = list(inputs.cells(ref))
        if not cells:
            check.issues.append({"code": "unverifiable_evidence_data", "evidence_id": ref})
            continue
        scope_misses = []
        saw_scope = False
        for cell in cells:
            item = {k: cell[k] for k in ("evidence_id", "field_path", "row_index", "entity",
                                         "entity_id", "metric", "period", "value", "unit")}
            item.update(source_title=cell["source"]["source_title"], source_url=cell["source"]["source_url"],
                        scope=cell["scope"])
            differences = [k for k, actual in (
                ("entity", cell["entity"]), ("metric", _METRICS.get(cell["metric"], cell["metric"])),
                ("period", cell["period"])) if actual != getattr(target, k)]
            if annotation_unit is not None and (cell["scope"].get("basis") != "annual" or cell["scope"].get("report_scope") != "as_reported"):
                differences.append("scope")
            if differences:
                item.update(code="evidence_scope_mismatch", fields=differences)
                scope_misses.append(item)
                continue
            saw_scope = True
            actual = _normalized(cell["value"], cell["unit"])
            if actual is None or actual[0] != expected[0]:
                check.issues.append({**item, "code": "incompatible_unit"})
            else:
                usable.append((actual, item))
        if scope_misses and not saw_scope:
            check.issues.append(min(scope_misses, key=lambda item: len(item["fields"])))
    if usable:
        known = {(item["entity_id"], _METRICS.get(item["metric"], item["metric"]), item["period"], tuple(sorted(item["scope"].items())))
                 for _, item in usable}
        for key in sorted(evidence_by_id.keys() - set(claim.evidence_ids)):
            for cell in inputs.cells(key):
                identity = (cell["entity_id"], _METRICS.get(cell["metric"], cell["metric"]), cell["period"], tuple(sorted(cell["scope"].items())))
                actual = _normalized(cell["value"], cell["unit"])
                if identity in known and actual and actual[0] == expected[0] and all(actual != v for v, _ in usable):
                    item = {k: cell[k] for k in ("evidence_id","field_path","row_index","entity","entity_id","metric","period","value","unit")}
                    item.update(scope=cell["scope"],source_title=cell["source"]["source_title"],source_url=cell["source"]["source_url"])
                    usable.append((actual,item))
    if len({(item["entity_id"], tuple(sorted(item["scope"].items()))) for _, item in usable}) > 1:
        check.issues.append({"code": "ambiguous_evidence_scope", "cells": [item for _, item in usable]})
    elif len({value for value, _ in usable}) > 1:
        check.issues.append({"code": "conflicting_values", "cells": [item for _, item in usable]})
    elif usable and not any(i["code"] == "incompatible_unit" for i in check.issues):
        if usable[0][0] == expected:
            check.status = "sourced"
            check.matched_evidence_ids = list(dict.fromkeys(item["evidence_id"] for _, item in usable))
        else:
            check.issues.append({"code": "value_mismatch", "cells": [item for _, item in usable]})
    if not claim.evidence_ids:
        check.issues.append({"code": "no_references"})
    return check


def _receipt_checks(evidences, inputs, tool_audits):
    refs = {}
    scopes = defaultdict(list)
    for evidence in evidences:
        if evidence.get("evidence_type") != KIND:
            continue
        receipt = evidence.get("calculation_receipt")
        valid = authorized_receipt(evidence, inputs, tool_audits)
        ref = evidence.get("citation_id") or evidence.get("id")
        if not ref:
            continue
        refs[ref] = receipt if valid else None
        if valid:
            scopes[receipt["scope"]["claim_prefix"]].append((ref, receipt))
    return refs, scopes


def _conflicting_receipts(result, comparable):
    if len({(item["output"], item["output_unit"]) for _, item in comparable}) <= 1:
        return False
    result.issues.append({"code": "conflicting_calculations", "receipts": [
        {"evidence_id": key, "receipt_id": item["receipt_id"], "value": item["output"],
         "unit": item["output_unit"], "weights": item.get("weights")}
        for key, item in comparable]})
    return True


def _amount_for_receipt(text, prefix, unit, operation):
    # Semantically identical closed marker: (等权)平均 vs 等权平均.
    if operation == "mean":
        text = text.replace("(等权)平均", "等权平均")
    # For percentage change only, allow an exactly redundant direction/amount
    # annotation. Reject a mismatching amount or a contradictory sign.
    repeat = None
    if operation == "percentage_change" and unit == "%":
        suffix = re.fullmatch(rf"(.*%)\(即?(增长|上升|增加|下降|减少|下滑)\s*({_NUMBER})%\)", text)
        if suffix:
            text, direction, raw = suffix.groups()
            parsed = _value(raw)
            if parsed is None or parsed < 0:
                return None
            repeat = -parsed if direction in {"下降","减少","下滑"} else parsed
    variants = (prefix, prefix.removesuffix("为") + ":") if prefix.endswith("为") else (prefix,)
    matched = next((head for head in variants if text.startswith(head)), None)
    if not matched or not text.endswith(unit):
        return None
    value = _value(text[len(matched):-len(unit)])
    return value if repeat is None or value == repeat else None


def _weighted_scope_matches(text, prefix, unit):
    stem = prefix.removesuffix("加权平均为")
    if stem == prefix or not text.startswith(stem):
        return False
    ratio = r"\d+(?:\.\d+)?(?::\d+(?:\.\d+)?)+"
    return bool(re.fullmatch(rf"(?:按{ratio}|等权\({ratio}\))加权平均为{_NUMBER}{re.escape(unit)}",
                             text[len(stem):]))


def _recomputed(claim, refs, scopes):
    cited = [(ref, refs[ref]) for ref in claim.evidence_ids if ref in refs]
    if not cited:
        return None
    result = ClaimCheck(claim.claim_id)
    claim_text = _claim_text(claim)
    if not claim_text:
        result.issues.append({"code": "ambiguous_calculation_claim"})
        return result
    if invalid := [ref for ref, receipt in cited if receipt is None]:
        result.issues.append({"code": "invalid_calculation_receipt", "evidence_ids": invalid})
        return result
    text = _calculation_text(claim_text)
    for ref, receipt in cited:
        scope = receipt["scope"]
        prefix, unit = _calculation_text(scope["claim_prefix"]), _clean(receipt["output_unit"])
        comparable = scopes[scope["claim_prefix"]]
        if receipt["operation"] == "weighted_mean" and _weighted_scope_matches(text, prefix, unit):
            if _conflicting_receipts(result, comparable):
                return result
        value = _amount_for_receipt(text, prefix, unit, receipt["operation"])
        if value is None:
            continue
        result.extracted = NumericClaim(scope["entity"], scope["metric"], format(value, "f"), unit, scope["period"])
        if _conflicting_receipts(result, comparable):
            return result
        if value != Decimal(receipt["output"]):
            result.issues.append({"code": "calculation_value_mismatch", "expected": receipt["output"],
                                  "unit": receipt["output_unit"], "evidence_id": ref})
            return result
        result.status = "recomputed"
        result.matched_evidence_ids = [key for key, item in cited if item["scope"] == scope]
        result.issues.extend({"code": "missing_evidence", "evidence_id": issue.split(":", 1)[1]}
                             for issue in claim.issues if issue.startswith("invalid_reference:"))
        return result
    result.issues.append({"code": "calculation_scope_or_unit_mismatch"})
    return result


def check_claims(
    claims: list[Claim], evidences: list[dict], *, tool_audits: list[dict], run_id: Any = None,
) -> list[dict[str, Any]]:
    """No citation, numeric source or calculation can cross the Run boundary."""
    current = [e for e in evidences if run_id and e.get("run_id") == str(run_id)]
    evidence_by_id = {e.get("citation_id") or e.get("id"): e for e in current}
    inputs = EvidenceInputs(run_id, current, tool_audits)
    refs, scopes = _receipt_checks(current, inputs, tool_audits)
    return [asdict(_recomputed(claim, refs, scopes) or _check(claim, evidence_by_id, inputs)) for claim in claims]
