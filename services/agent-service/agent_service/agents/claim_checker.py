"""Deterministic, diagnostic-only comparison against this Run's cited facts."""
from __future__ import annotations

import json
import re
import unicodedata
from collections import defaultdict
from dataclasses import asdict, dataclass, field
from datetime import date
from decimal import Decimal, DecimalException, localcontext
from typing import Any, Literal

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
_UNITS = {
    "元": ("CNY", 1), "万元": ("CNY", 10**4), "百万元": ("CNY", 10**6),
    "亿元": ("CNY", 10**8), "美元": ("USD", 1), "百万美元": ("USD", 10**6),
    "亿美元": ("USD", 10**8), "港元": ("HKD", 1), "亿港元": ("HKD", 10**8),
    "%": ("ratio_percent", 1), "个百分点": ("percentage_point", 1),
    "bp": ("percentage_point", Decimal("0.01")), "点": ("index_point", 1),
    "股": ("share", 1), "万股": ("share", 10**4), "亿股": ("share", 10**8),
}
_PERIOD = r"(?:\d{4}(?:-\d{1,2}-\d{1,2}|年\d{1,2}月\d{1,2}日|年第?[1-4]季度|年(?:度)?|[Qq][1-4]))"
_NUMBER = r"[+-]?(?:\d{1,25}|\d{1,3}(?:,\d{3}){1,8})(?:\.\d{1,12})?"
_ASSERTION = re.compile(
    rf"(?P<entity>[\w·.\-]{{1,36}}?)\s*[（(]?(?P<period>{_PERIOD})[）)]?\s*的?\s*"
    rf"(?P<metric>{'|'.join(_METRICS)})\s*(?:为|是|[:=]|达(?:到)?)?\s*"
    rf"(?P<value>{_NUMBER})\s*(?P<unit>{'|'.join(_UNITS)})"
)
_DERIVED = re.compile(r"同比|环比|增幅|涨跌幅|增长率|变动|增加|减少|复算|均值|平均|合计|差额|count", re.I)
_INDEXES = {"sh000001": "上证指数", "sz399001": "深证成指",
            "sz399006": "创业板指", "sh000300": "沪深300"}
_INDEX_INTERFACE = "index_zh_daily_sina"
_MIDNIGHT = re.compile(r"(\d{4}-\d{2}-\d{2})T00:00:00(?:\.0{1,6})?")
_TOOL = "mcp__aktools__get_data"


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


def _clean(value: Any) -> str:
    return unicodedata.normalize("NFKC", "" if value is None else str(value)).strip()


def _period(value: Any) -> str:
    text = _clean(value)
    year = re.fullmatch(r"(\d{4})(?:年(?:度)?)?", text)
    if year:
        return year[1] + "年"
    quarter = re.fullmatch(r"(\d{4})(?:年第?([1-4])季度|[Qq]([1-4]))", text)
    if quarter:
        return f"{quarter[1]}Q{quarter[2] or quarter[3]}"
    day = re.fullmatch(r"(\d{4})[-年](\d{1,2})[-月](\d{1,2})日?", text)
    if day:
        try:
            return date(*map(int, day.groups())).isoformat()
        except ValueError:
            pass
    return ""


def _fact_period(fact: dict) -> str:
    label, raw = fact.get("period_label"), fact.get("period")
    if not label:
        return _period(raw)
    period = _period(label)
    base = _period(raw)
    if not raw or period == base:
        return period
    # A descriptive label can qualify an end date, but cannot contradict it.
    ends = {"1": "03-31", "2": "06-30", "3": "09-30", "4": "12-31"}
    if period.endswith("年") and base == f"{period[:4]}-12-31":
        return period
    if len(period) == 6 and period[4] == "Q" and base == f"{period[:4]}-{ends[period[-1]]}":
        return period
    return ""


def _value(value: Any) -> Decimal | None:
    text = _clean(value).replace("−", "-")
    if re.fullmatch(_NUMBER, text):
        return Decimal(text.replace(",", ""))
    return None


def _extract(claim: Claim) -> NumericClaim | None:
    if "ambiguous_citation_scope" in claim.issues:
        return None
    text = _clean(mask_code(claim.text)).replace("−", "-")
    text = text.replace("**", "").replace("__", "")
    match = _ASSERTION.fullmatch(text)
    if not match:
        return None
    entity, period, metric, value, unit = (
        match[k] for k in ("entity", "period", "metric", "value", "unit")
    )
    if not (normalized := _period(period)):
        return None
    return NumericClaim(entity, _METRICS[metric], str(_value(value)), unit, normalized)


def _raw_index_facts(evidence: dict, audit: dict) -> list[dict]:
    """One allowlisted atomic field; do not mine numbers from arbitrary snippets."""
    if evidence.get("source_tool") != _TOOL or audit.get("tool") != _TOOL:
        return []
    if audit.get("status") != "ok":
        return []
    args = audit.get("args") or {}
    name = args.get("name")
    if name != _INDEX_INTERFACE:
        return []
    params = args.get("params")
    symbol = params.get("symbol") if isinstance(params, dict) else None
    entity = _INDEXES.get(symbol) if isinstance(symbol, str) else None
    if not entity:
        return []
    try:
        data = json.loads(evidence.get("raw_text") or "", parse_float=Decimal)
    except (ValueError, TypeError, RecursionError, DecimalException):
        return []
    if not isinstance(data, dict) or data.get("name") != name or not isinstance(data.get("rows"), list):
        return []
    result = []
    for row in data["rows"]:
        if not isinstance(row, dict) or "date" not in row or "close" not in row:
            continue
        period = _clean(row["date"])
        if match := _MIDNIGHT.fullmatch(period):
            period = match[1]
        # A midnight timestamp is the documented date serialization for
        # this daily row, not an arbitrary intraday quote.
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", period):
            continue
        result.append({"entity": entity, "metric": "收盘点位", "period": period,
                       "value": row["close"], "unit": "点"})
    return result


def _evidence_index(evidences, audits, mode):
    index = defaultdict(list)
    by_step = {row.get("step"): row for row in audits}
    for evidence in evidences:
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


def check_claims(
    claims: list[Claim], evidences: list[dict], *, mode: str, tool_audits: list[dict],
) -> list[dict[str, Any]]:
    """Never infer proof from a citation or invent recomputation without a receipt."""
    index = _evidence_index(evidences, tool_audits, mode)
    return [asdict(_check(claim, index)) for claim in claims]
