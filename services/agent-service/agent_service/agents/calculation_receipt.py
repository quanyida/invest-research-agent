"""Run-bound Decimal calculation and replay. Inputs are references, never model numbers."""
from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal, DecimalException, ROUND_HALF_EVEN, localcontext
import hashlib
import json
import re
from uuid import UUID, uuid4

from agent_service.agents.evidence_values import (
    _UNITS, _value, read_envelope, read_cell, iter_cells,
)

TOOL = "calculate_evidence"
KIND = "calculation_receipt"
VERSION = "2"
PRECISION = 72
SCALE = 8
QUANTUM = Decimal("0.00000001")
_MAX_INPUTS = 32
_ID = re.compile(r"E\d+-\d+")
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
    def __init__(self, message, *, reason=None):
        super().__init__(message)
        self.reason = reason or message


def decimal_text(value: Decimal) -> str:
    if not value:
        return "0"
    text = format(value, "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def _identity(cell):
    kind, _ = _CALC_UNITS[cell["unit"]]
    return (cell["entity_id"], cell["metric"], cell["period"], kind, tuple(sorted(cell["scope"].items())))


class EvidenceInputs:
    """Resolve original Evidence cells; no persisted or separately numbered fact index."""

    def __init__(self, run_id, evidences, tool_audits=()):
        self.run_id = str(run_id or "")
        self.evidences = {}
        self.envelopes = {}
        self.current_evidence = {}
        for evidence in evidences:
            key = evidence.get("citation_id") or evidence.get("id")
            if isinstance(key, str) and _ID.fullmatch(key) and evidence.get("run_id") == self.run_id:
                self.current_evidence[key] = evidence
            env = read_envelope(evidence, self.run_id, tool_audits)
            if env is not None:
                if key in self.evidences:
                    # A reference cannot denote two independent records.
                    self.envelopes.pop(key, None)
                    continue
                self.evidences[key] = evidence
                self.envelopes[key] = env

    def cells(self, key):
        return iter_cells(self.evidences.get(key, {}), self.envelopes.get(key))

    def _resolve(self, ref, *, weight=False):
        if (not isinstance(ref, dict) or set(ref) != {"evidence_id", "field_path", "row_index"}
                or not isinstance(key := ref.get("evidence_id"), str) or not _ID.fullmatch(key)):
            raise CalculationError("invalid_reference")
        if key not in self.envelopes:
            evidence = self.current_evidence.get(key)
            if evidence is None:
                reason = "unknown_evidence_reference"
            elif evidence.get("evidence_type") == KIND or evidence.get("calculation_receipt"):
                reason = "derived_input_not_allowed"
            elif evidence.get("source_verification_contract") != "dsh_numeric_v1":
                reason = "source_contract_unavailable"
            else:
                reason = "source_provenance_invalid"
            # Preserve the original error family for existing callers. The tool
            # presents the specific reason separately, never loosening validation.
            raise CalculationError("missing_or_ambiguous_evidence_input", reason=reason)
        cell = read_cell(self.evidences[key], self.envelopes[key],
                         ref["field_path"], ref["row_index"], weight=weight)
        if cell is None:
            raise CalculationError("missing_or_ambiguous_evidence_input")
        identity = _identity(cell)
        with localcontext() as ctx:
            ctx.prec = PRECISION
            values = {Decimal(other["value"]) * _CALC_UNITS[other["unit"]][1]
                      for eid, envelope in self.envelopes.items()
                      for other in iter_cells(self.evidences[eid], envelope, weight=weight)
                      if _identity(other) == identity}
        if len(values) != 1:
            raise CalculationError("conflicting_evidence_input")
        return cell

    def resolve(self, refs, *, weight=False):
        if not isinstance(refs, list) or not 2 <= len(refs) <= _MAX_INPUTS:
            raise CalculationError("invalid_input_count")
        inputs = [self._resolve(ref, weight=weight) for ref in refs]
        if len({_identity(cell) for cell in inputs}) != len(inputs):
            raise CalculationError("duplicate_evidence_input")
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
        if len({item["entity_id"] for item in inputs}) != len(inputs):
            raise CalculationError("duplicate_entity")
        entity = "、".join(item["entity"] for item in inputs)
        if operation == "sum" and unit in {"%", "bp", "个百分点", "点", "倍"}:
            raise CalculationError("unsupported_sum_unit")
        prefix = f"{entity}{period}{metric}{label}为"
    else:
        if len(inputs) != 2 or right["entity_id"] != left["entity_id"] or right["entity"] != entity:
            raise CalculationError("invalid_pair_or_mixed_entity")
        if operation == "percentage_change":
            previous = right["period"]
            if comparison == "quarter_over_quarter":
                if (left["scope"].get("basis") != "single_quarter" or _grain(period) != "quarter" or _grain(previous) != "quarter"
                        or right["metric"] != metric
                        or (int(period[:4]) - int(previous[:4])) * 4 + int(period[-1]) - int(previous[-1]) != 1):
                    raise CalculationError("not_comparable_quarter_over_quarter")
                label = "环比变动"
            elif (right["metric"] != metric
                  or (_grain(period) not in ("year", "quarter")
                      and not (_grain(period) == "day" and left["scope"].get("basis") == "reported_to_date"))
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
    weight_inputs = None
    if operation == "weighted_mean":
        weight_inputs = index.resolve(weights, weight=True)
        if (len(weight_inputs) != len(inputs)
                or any(w["entity_id"] != x["entity_id"] or w["period"] != x["period"]
                       or w["scope"] != x["scope"] for w, x in zip(weight_inputs, inputs))
                or len({(w["metric"], w["unit"]) for w in weight_inputs}) != 1):
            raise CalculationError("incompatible_weight_scope")
        weights = [w["value"] for w in weight_inputs]
    elif weights is not None:
        raise CalculationError("unexpected_weights")
    try:
        output, _ = _calculate(operation, [Decimal(i["value"]) for i in inputs], weights)
    except DecimalException as exc:
        raise CalculationError("decimal_limit") from exc
    spec = {"run_id": index.run_id, "operation": operation, "tool_version": VERSION, "inputs": inputs, "weights": weight_inputs,
            "precision": PRECISION, "rounding": ROUND_HALF_EVEN, "scale": SCALE}
    if comparison is not None:
        spec["comparison"] = comparison
    canonical = json.dumps(spec, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return {
        **spec, "expression": _OPERATIONS[operation][1], "scope": scope,
        "input_hash": hashlib.sha256(canonical.encode("utf-8")).hexdigest(),
        "input_evidence_ids": list(dict.fromkeys(i["evidence_id"] for i in inputs + (weight_inputs or []))),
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
        def ref(item):
            return {k: item[k] for k in ("evidence_id", "field_path", "row_index")}
        refs = [ref(item) for item in items]
        weights = receipt["weights"]
        if weights is not None:
            weights = [ref(item) for item in weights]
        result = compute(index, receipt["operation"], refs, weights, receipt.get("comparison"))
        receipt_id = UUID(receipt["receipt_id"])
        time = datetime.fromisoformat(receipt["computed_at"])
        if receipt_id.version != 4 or time.utcoffset() != timezone.utc.utcoffset(time):
            return False
        return receipt == {**result, "receipt_id": str(receipt_id), "computed_at": time.isoformat()}
    except (ValueError, TypeError, KeyError, AttributeError, DecimalException):
        return False


def authorized_receipt(evidence, index, tool_audits):
    key = evidence.get("citation_id") or evidence.get("id")
    return (evidence.get("run_id") == index.run_id and evidence.get("source_tool") == TOOL
            and any(a.get("run_id") == index.run_id and a.get("tool") == TOOL and a.get("status") == "ok"
                    and key in (a.get("evidence_ids") or []) for a in tool_audits)
            and verify_receipt(evidence.get("calculation_receipt"), index))


def valid_receipt_evidences(run_id, evidences, tool_audits=()):
    """Do not deliver unverified receipts, even if their internal math looks right."""
    rows = [e for e in evidences if e.get("evidence_type") == KIND]
    if not rows:
        return []
    index = EvidenceInputs(run_id, evidences, tool_audits)
    return [e for e in rows if authorized_receipt(e, index, tool_audits)]
