"""Run-bound Decimal calculation and replay. Inputs are references, never model numbers."""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone
from decimal import Decimal, DecimalException, ROUND_HALF_EVEN, localcontext
import hashlib
import json
import re
from uuid import UUID, uuid4

from agent_service.agents.atomic_facts import (
    _clean, _DERIVED, _fact_period, _period, _raw_index_facts, _UNITS, _value,
)

TOOL = "calculate_evidence"
KIND = "calculation_receipt"
VERSION = "1"
PRECISION = 72
SCALE = 8
QUANTUM = Decimal("0.00000001")
_MAX_INPUTS = 32
_ID = re.compile(r"E\d+-\d+")
_AGGREGATE = re.compile(r"总计|汇总|样本数|家数|聚合|累计|\b(?:agg|aggregate|average|avg|mean|sum|total|subtotal|count|weighted|rolling)\b", re.I)
_OPERATIONS = {
    "sum": ("合计", "sum(x)"), "mean": ("等权平均", "sum(x)/n"),
    "add": ("相加", "x1+x2"), "subtract": ("差额", "x1-x2"),
    "multiply": ("乘积", "x1*x2"), "divide": ("比值", "x1/x2"),
    "percentage_change": ("同比变动", "(x1/x2-1)*100"),
    "weighted_mean": ("加权平均", "sum(x*w)/sum(w)"),
}
_GROUP = {"sum", "mean", "weighted_mean"}
_CALC_UNITS = {**_UNITS, "倍": ("multiple", 1)}


class CalculationError(ValueError):
    pass


def decimal_text(value: Decimal) -> str:
    if not value:
        return "0"
    text = format(value, "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def _atom(fact, evidence, evidence_id):
    if (not isinstance(fact, dict) or fact.get("derived_from") or fact.get("is_aggregate")
            or fact.get("aggregate") or fact.get("aggregation") or fact.get("is_atomic") is False
            or fact.get("kind") in ("derived", "aggregate", KIND)):
        return None
    entity, metric, unit = (_clean(fact.get(k)) for k in ("entity", "metric", "unit"))
    period = _fact_period(fact)
    value = _value(fact.get("value"))
    if (not entity or not metric or not period or unit not in _CALC_UNITS or value is None
            or _DERIVED.search(metric) or _AGGREGATE.search(re.sub(r"[_\-]", " ", metric))):
        return None
    # Keep canonical scope text single-line and free of citation/claim delimiters.
    if len(entity) > 48 or len(metric) > 48 or re.search(r"[\r\n\[\]。；，:]", entity + metric):
        return None
    source = {k: _clean(evidence.get(k)) for k in ("source_id", "source_url", "source_title", "source_tool")}
    if not any(source[k] for k in ("source_id", "source_url", "source_title")):
        return None
    return {
        "evidence_id": evidence_id, "fact_id": fact.get("fact_id"),
        "entity": entity, "metric": metric, "period": period, "unit": unit,
        "value": decimal_text(value), "source": source,
        "scope": {k: _clean(fact.get(k)) for k in ("scope", "basis", "currency") if fact.get(k)},
    }


def _identity(atom):
    kind, _ = _CALC_UNITS[atom["unit"]]
    return (atom["entity"], atom["metric"], atom["period"], kind, tuple(atom["scope"].items()))


class AtomicInputs:
    """Build from authorized current-Run records, never from receipt snapshots."""

    def __init__(self, run_id, evidences, tool_audits=()):
        self.run_id = str(run_id or "")
        self.by_ref = defaultdict(list)
        self.values = defaultdict(set)
        audited = {row.get("step"): row for row in tool_audits}
        for evidence in evidences:
            if (not self.run_id or evidence.get("run_id") != self.run_id
                    or evidence.get("evidence_type") == KIND or evidence.get("calculation_receipt")):
                continue
            key = evidence.get("citation_id") or evidence.get("id")
            if not isinstance(key, str) or not _ID.fullmatch(key):
                continue
            facts = evidence.get("facts")
            if not facts:
                facts = _raw_index_facts(evidence, audited.get(evidence.get("seq"), {}))
            for fact in facts:
                if not (atom := _atom(fact, evidence, key)):
                    continue
                selector = atom["fact_id"]
                if selector is not None and (not isinstance(selector, str) or not _ID.fullmatch(selector)):
                    continue
                self.by_ref[key].append(atom)
                _, multiplier = _CALC_UNITS[atom["unit"]]
                with localcontext() as ctx:
                    ctx.prec = PRECISION
                    self.values[_identity(atom)].add(Decimal(atom["value"]) * multiplier)

    def resolve(self, refs):
        if not isinstance(refs, list) or not 2 <= len(refs) <= _MAX_INPUTS:
            raise CalculationError("invalid_input_count")
        inputs = []
        seen = set()
        for ref in refs:
            if (not isinstance(ref, dict) or set(ref) - {"evidence_id", "fact_id", "period"}
                    or not isinstance(key := ref.get("evidence_id"), str) or not _ID.fullmatch(key)):
                raise CalculationError("invalid_reference")
            fact_id = ref.get("fact_id")
            period = _period(ref.get("period")) if "period" in ref else None
            if ("period" in ref and not period
                    or "fact_id" in ref and (not isinstance(fact_id, str) or not _ID.fullmatch(fact_id))):
                raise CalculationError("invalid_selector")
            matches = [atom for atom in self.by_ref.get(key, ())
                       if (fact_id is None or atom["fact_id"] == fact_id)
                       and (period is None or atom["period"] == period)]
            if len(matches) != 1:
                raise CalculationError("missing_or_ambiguous_atomic_input")
            atom = matches[0]
            identity = _identity(atom)
            if len(self.values[identity]) != 1:
                raise CalculationError("conflicting_atomic_input")
            if identity in seen:
                raise CalculationError("duplicate_atomic_input")
            seen.add(identity)
            inputs.append(atom)
        return inputs


def _grain(period):
    return "quarter" if "Q" in period else "year" if period.endswith("年") else "day"


def _target(operation, inputs, comparison):
    left, right = inputs[:2]
    entity, metric, period, unit = (left[k] for k in ("entity", "metric", "period", "unit"))
    if any(item["scope"] != left["scope"] for item in inputs):
        raise CalculationError("mixed_scope")
    if any(item["unit"] != unit for item in inputs):
        raise CalculationError("mixed_units")
    label = _OPERATIONS[operation][0]
    if operation in _GROUP:
        if any(item["metric"] != metric or item["period"] != period for item in inputs):
            raise CalculationError("mixed_metric_or_period")
        if len({item["entity"] for item in inputs}) != len(inputs):
            raise CalculationError("duplicate_entity")
        entity = "、".join(item["entity"] for item in inputs)
        if operation == "sum" and unit in {"%", "bp", "个百分点", "点", "倍"}:
            raise CalculationError("unsupported_sum_unit")
        prefix = f"{entity}{period}{metric}{label}为"
    else:
        if len(inputs) != 2 or right["entity"] != entity:
            raise CalculationError("invalid_pair_or_mixed_entity")
        if operation == "percentage_change":
            previous = right["period"]
            if comparison == "quarter_over_quarter":
                if (_grain(period) != "quarter" or _grain(previous) != "quarter"
                        or right["metric"] != metric
                        or (int(period[:4]) - int(previous[:4])) * 4 + int(period[-1]) - int(previous[-1]) != 1):
                    raise CalculationError("not_comparable_quarter_over_quarter")
                label = "环比变动"
            elif (right["metric"] != metric or _grain(period) not in ("year", "quarter")
                  or period[4:] != previous[4:] or int(period[:4]) - int(previous[:4]) != 1):
                raise CalculationError("not_comparable_year_over_year")
            if unit in {"%", "bp", "个百分点", "倍"}:
                raise CalculationError("unsupported_growth_unit")
            prefix, unit = f"{entity}{period}{metric}{label}为", "%"
        elif operation == "subtract" and right["period"] != period:
            if right["metric"] != metric or _grain(right["period"]) != _grain(period):
                raise CalculationError("not_comparable_periods")
            prefix = f"{entity}{period}较{right['period']}{metric}{label}为"
        else:
            if right["period"] != period:
                raise CalculationError("mixed_periods")
            if operation == "divide":
                unit = "倍"
            if operation == "multiply":
                unit = f"{unit}×{unit}"
            prefix = f"{entity}{period}{metric}与{right['metric']}{label}为"
    return {"entity": entity, "metric": metric + label, "period": period, "unit": unit,
            "claim_prefix": prefix}


def _calculate(operation, values, weights):
    if weights is not None and operation != "weighted_mean":
        raise CalculationError("unexpected_weights")
    left, right = values[:2]
    with localcontext() as ctx:
        ctx.prec = PRECISION
        ctx.rounding = ROUND_HALF_EVEN
        if operation == "weighted_mean":
            if not isinstance(weights, list) or len(weights) != len(values):
                raise CalculationError("invalid_weights")
            parsed = [_value(w) if isinstance(w, str) else None for w in weights]
            if any(w is None or w < 0 for w in parsed) or not sum(parsed):
                raise CalculationError("invalid_weights")
            normalized_weights = [decimal_text(w) for w in parsed]
            out = sum(v * w for v, w in zip(values, parsed)) / sum(parsed)
        elif operation == "percentage_change":
            if right <= 0:
                raise CalculationError("nonpositive_baseline")
            out = (left / right - 1) * 100
            normalized_weights = None
        else:
            normalized_weights = None
            if operation == "divide" and right == 0:
                raise CalculationError("division_by_zero")
            out = {
                "sum": lambda: sum(values),
                "mean": lambda: sum(values) / len(values),
                "add": lambda: left + right,
                "subtract": lambda: left - right,
                "multiply": lambda: left * right,
                "divide": lambda: left / right,
            }[operation]()
        return decimal_text(out.quantize(QUANTUM)), normalized_weights


def compute(index, operation, refs, weights=None, comparison=None):
    if not isinstance(operation, str) or operation not in _OPERATIONS:
        raise CalculationError("invalid_operation")
    if comparison is not None and (operation != "percentage_change" or comparison != "quarter_over_quarter"):
        raise CalculationError("invalid_comparison")
    inputs = index.resolve(refs)
    scope = _target(operation, inputs, comparison)
    try:
        output, weights = _calculate(operation, [Decimal(i["value"]) for i in inputs], weights)
    except DecimalException as exc:
        raise CalculationError("decimal_limit") from exc
    spec = {"run_id": index.run_id, "operation": operation, "tool_version": VERSION, "inputs": inputs, "weights": weights,
            "precision": PRECISION, "rounding": ROUND_HALF_EVEN, "scale": SCALE}
    if comparison is not None:
        spec["comparison"] = comparison
    canonical = json.dumps(spec, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return {
        **spec, "expression": _OPERATIONS[operation][1], "scope": scope,
        "input_hash": hashlib.sha256(canonical.encode("utf-8")).hexdigest(),
        "input_evidence_ids": list(dict.fromkeys(i["evidence_id"] for i in inputs)),
        "input_fact_ids": [i["fact_id"] for i in inputs if i["fact_id"]],
        "output": output, "output_unit": scope["unit"],
    }


def create_receipt(index, operation, refs, weights=None, comparison=None):
    return {**compute(index, operation, refs, weights, comparison), "receipt_id": str(uuid4()),
            "computed_at": datetime.now(timezone.utc).isoformat()}


def verify_receipt(receipt, index):
    """Resolve immutable identifiers again and compare all deterministic fields."""
    if not isinstance(receipt, dict) or not index.run_id or receipt.get("run_id") != index.run_id:
        return False
    try:
        items = receipt["inputs"]
        if not isinstance(items, list) or not 2 <= len(items) <= _MAX_INPUTS:
            return False
        refs = [{"evidence_id": item["evidence_id"],
                 **({"fact_id": item["fact_id"]} if item["fact_id"] else {"period": item["period"]})}
                for item in items]
        result = compute(index, receipt["operation"], refs, receipt["weights"], receipt.get("comparison"))
        receipt_id = UUID(receipt["receipt_id"])
        time = datetime.fromisoformat(receipt["computed_at"])
        if receipt_id.version != 4 or time.utcoffset() != timezone.utc.utcoffset(time):
            return False
        return receipt == {**result, "receipt_id": str(receipt_id), "computed_at": time.isoformat()}
    except (ValueError, TypeError, KeyError, AttributeError, DecimalException):
        return False


def valid_receipt_evidences(run_id, evidences, tool_audits=()):
    """The last delivery boundary must not treat a corrupt receipt as evidence."""
    rows = [e for e in evidences if e.get("evidence_type") == KIND]
    if not rows:
        return []
    index = AtomicInputs(run_id, evidences, tool_audits)
    return [e for e in rows if e.get("run_id") == index.run_id and e.get("source_tool") == TOOL
            and verify_receipt(e.get("calculation_receipt"), index)]
