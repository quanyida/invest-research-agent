"""Deterministic, diagnostic-only comparison against this Run's cited facts."""
from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import asdict, dataclass, field
from decimal import Decimal, localcontext
from typing import Any, Literal

from agent_service.agents.atomic_facts import (
    _clean, _DERIVED, _fact_period, _NUMBER, _period, _raw_index_facts, _UNITS, _value,
)
from agent_service.agents.calculation_receipt import AtomicInputs, KIND, TOOL, verify_receipt
from agent_service.agents.claim_evidence import Claim
from packages.citations import mask_code

_METRICS = {
    "营业收入": "营业收入", "营收": "营业收入",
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
    return "" if "ambiguous_citation_scope" in claim.issues and plain == text else plain


def _calculation_text(text: str) -> str:
    return re.sub(r"(?<=[\u3400-\u9fff、])\s+(?=[\u3400-\u9fff\d、])|(?<=\d)\s+(?=[\u3400-\u9fff、])",
                  "", _clean(text))


def _extract(claim: Claim) -> NumericClaim | None:
    match = _ASSERTION.fullmatch(_claim_text(claim))
    if not match:
        return None
    entity, period, metric, value, unit = (
        match[k] for k in ("entity", "period", "metric", "value", "unit")
    )
    if not (normalized := _period(period)):
        return None
    return NumericClaim(entity, _METRICS[metric], str(_value(value)), unit, normalized)


def _evidence_index(evidences, audits, mode):
    index = defaultdict(list)
    by_step = {row.get("step"): row for row in audits}
    for evidence in evidences:
        if evidence.get("evidence_type") == KIND:
            continue
        key = evidence.get("citation_id") or evidence.get("id")
        facts = [fact for fact in evidence.get("facts") or [] if isinstance(fact, dict)]
        if mode == "fact":
            for fact in facts:
                if isinstance(ref := fact.get("fact_id"), str) and ref:
                    index[ref].append((fact, evidence))
        elif isinstance(key, str) and key:
            for fact in facts or _raw_index_facts(evidence, by_step.get(evidence.get("seq"), {})) or [{}]:
                index[key].append((fact, evidence))
    return index


def _normalized(value, unit):
    parsed = _value(value)
    if parsed is None or unit not in _UNITS:
        return None
    kind, factor = _UNITS[unit]
    with localcontext() as ctx:
        ctx.prec = 64
        return kind, parsed * factor


def _check(claim: Claim, index) -> ClaimCheck:
    check = ClaimCheck(claim.claim_id, extracted=_extract(claim))
    target = check.extracted
    if target is None:
        code = "calculation_receipt_missing" if _DERIVED.search(claim.text) else "unsupported_claim"
        check.issues.append({"code": code})
        return check
    expected = _normalized(target.value, target.unit)
    usable = []
    for ref in claim.evidence_ids:
        if ref not in index:
            check.issues.append({"code": "missing_evidence", "evidence_id": ref})
            continue
        scope_misses = []
        saw_scope = False
        for fact, evidence in index[ref]:
            if not fact:
                item = {"code": "no_atomic_facts", "evidence_id": ref}
            else:
                entity = _clean(fact.get("entity"))
                metric = _clean(fact.get("metric"))
                period = _fact_period(fact)
                unit = _clean(fact.get("unit"))
                item = {"evidence_id": ref, "source_title": evidence.get("source_title"),
                        "source_url": evidence.get("source_url"), "entity": entity,
                        "metric": metric, "period": period, "value": _clean(fact.get("value")), "unit": unit}
                if fact.get("derived_from") or fact.get("is_aggregate") or _DERIVED.search(metric):
                    item["code"] = "non_atomic_fact"
                elif not all((entity, metric, period)):
                    item["code"] = "missing_fact_fields"
                else:
                    differences = [k for k, actual in (
                        ("entity", entity), ("metric", _METRICS.get(metric, metric)), ("period", period)
                    ) if actual != getattr(target, k)]
                    if differences:
                        item.update(code="fact_scope_mismatch", fields=differences)
                        scope_misses.append(item)
                        continue
                    saw_scope = True
                    value = _normalized(item["value"], unit)
                    if unit not in _UNITS or _UNITS[unit][0] != expected[0]:
                        item["code"] = "incompatible_unit"
                    elif value is None:
                        item["code"] = "invalid_fact_value"
                    else:
                        usable.append((value, item))
                        continue
            if item not in check.issues:
                check.issues.append(item)
        if scope_misses and not saw_scope:
            check.issues.append(min(scope_misses, key=lambda item: len(item["fields"])))
    if len({value for value, _ in usable}) > 1:
        check.issues.append({"code": "conflicting_values", "facts": [item for _, item in usable]})
    elif usable and not any(i["code"] in {"incompatible_unit", "invalid_fact_value"} for i in check.issues):
        if usable[0][0] == expected:
            check.status = "sourced"
            check.matched_evidence_ids = list(dict.fromkeys(item["evidence_id"] for _, item in usable))
        else:
            check.issues.append({"code": "value_mismatch", "facts": [item for _, item in usable]})
    if not claim.evidence_ids:
        check.issues.append({"code": "no_references"})
    return check


def _receipt_checks(evidences, mode, inputs):
    refs = {}
    scopes = defaultdict(list)
    for evidence in evidences:
        if evidence.get("evidence_type") != KIND:
            continue
        receipt = evidence.get("calculation_receipt")
        valid = (evidence.get("run_id") == inputs.run_id and evidence.get("source_tool") == TOOL
                 and verify_receipt(receipt, inputs))
        keys = ([fact.get("fact_id") for fact in evidence.get("facts") or [] if fact.get("kind") == KIND]
                if mode == "fact" else [evidence.get("citation_id") or evidence.get("id")])
        for ref in keys:
            if not ref:
                continue
            refs[ref] = receipt if valid else None
            if valid:
                scopes[receipt["scope"]["claim_prefix"]].append((ref, receipt))
    return refs, scopes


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
        variants = (prefix, prefix.removesuffix("为") + ":") if prefix.endswith("为") else (prefix,)
        matched = next((head for head in variants if text.startswith(head)), None)
        if not matched or not text.endswith(unit):
            continue
        value = _value(text[len(matched):-len(unit)])
        # A wrong amount can still be extracted; only exact replay may pass.
        if value is None:
            continue
        result.extracted = NumericClaim(scope["entity"], scope["metric"], format(value, "f"), unit, scope["period"])
        comparable = scopes[scope["claim_prefix"]]
        if len({(item["output"], item["output_unit"]) for _, item in comparable}) > 1:
            result.issues.append({"code": "conflicting_calculations", "receipts": [
                {"evidence_id": key, "receipt_id": item["receipt_id"],
                 "value": item["output"], "unit": item["output_unit"]} for key, item in comparable
            ]})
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
    claims: list[Claim], evidences: list[dict], *, mode: str, tool_audits: list[dict], run_id: Any = None,
) -> list[dict[str, Any]]:
    """Recompute only when a cited receipt and its own inputs can be replayed."""
    index = _evidence_index(evidences, tool_audits, mode)
    refs, scopes = ({}, {})
    if any(e.get("evidence_type") == KIND for e in evidences):
        refs, scopes = _receipt_checks(evidences, mode, AtomicInputs(run_id, evidences, tool_audits))
    return [asdict(_recomputed(claim, refs, scopes) or _check(claim, index)) for claim in claims]
