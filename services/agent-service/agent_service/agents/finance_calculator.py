"""Deterministic financial arithmetic over explicit, comparable units."""
from __future__ import annotations

from decimal import Decimal, localcontext
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, TypeAdapter, ValidationError

# Strings prevent JSON float rounding; neither exponents nor expressions are accepted.
DecimalText = Annotated[str, StringConstraints(
    strict=True, pattern=r"^-?[0-9]{1,20}(\.[0-9]{1,12})?$", max_length=34,
)]
Unit = Literal["number", "CNY", "CNY_10K", "CNY_100M", "USD", "USD_M", "USD_B", "HKD", "HKD_M",
               "shares", "shares_10K", "shares_M", "units", "units_10K", "units_M"]
_FACTORS: dict[str, tuple[str, int]] = {
    "number": ("number", 1),
    "CNY": ("CNY", 1), "CNY_10K": ("CNY", 10_000), "CNY_100M": ("CNY", 100_000_000),
    "USD": ("USD", 1), "USD_M": ("USD", 1_000_000), "USD_B": ("USD", 1_000_000_000),
    "HKD": ("HKD", 1), "HKD_M": ("HKD", 1_000_000),
    "shares": ("shares", 1), "shares_10K": ("shares", 10_000), "shares_M": ("shares", 1_000_000),
    "units": ("units", 1), "units_10K": ("units", 10_000), "units_M": ("units", 1_000_000),
}


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Amount(_Strict):
    value: DecimalText
    unit: Unit


class Rate(_Strict):
    value: DecimalText
    unit: Literal["percent", "fraction"]

    def fraction(self) -> Decimal:
        x = Decimal(self.value)
        return x / 100 if self.unit == "percent" else x


class Ratio(_Strict):
    operation: Literal["ratio"]
    numerator: Amount
    denominator: Amount


class PercentChange(_Strict):
    operation: Literal["percent_change"]
    prior: Amount
    current: Amount


class VolumePriceChange(_Strict):
    operation: Literal["volume_price_change"]
    volume_change: Rate
    price_change: Rate


class SolveVolume(_Strict):
    operation: Literal["solve_volume"]
    target_revenue_change: Rate
    price_change: Rate


class Period(_Strict):
    inflow: Amount
    outflow: Amount


class TwoPeriodNet(_Strict):
    operation: Literal["two_period_net"]
    prior: Period
    current: Period


_Request = Annotated[
    Ratio | PercentChange | VolumePriceChange | SolveVolume | TwoPeriodNet,
    Field(discriminator="operation"),
]
_ADAPTER = TypeAdapter(_Request)


class CalculationError(ValueError):
    """A stable, non-sensitive failure for invalid or undefined calculations."""

    def __init__(self, code: str, description: str) -> None:
        super().__init__(description)
        self.code = code


def _comparable(*amounts: Amount) -> tuple[str, list[Decimal]]:
    units = [_FACTORS[a.unit] for a in amounts]
    base = units[0][0]
    if any(unit != base for unit, _ in units):
        raise CalculationError("INCOMPATIBLE_UNITS", "Amounts must use the same dimension and currency.")
    return base, [Decimal(a.value) * scale for a, (_, scale) in zip(amounts, units, strict=True)]


def _safe_divide(a: Decimal, b: Decimal) -> Decimal:
    if not b:
        raise CalculationError("ZERO_DENOMINATOR", "The denominator must be nonzero.")
    return a / b


def _growth(rate: Rate) -> Decimal:
    factor = 1 + rate.fraction()
    if factor < 0:
        raise CalculationError("INVALID_RATE", "A quantity, price, or revenue change cannot be below -100%.")
    return factor


def _text(number: Decimal) -> str:
    if not number:
        return "0"
    return format(number, "f").rstrip("0").rstrip(".") if number.as_tuple().exponent < 0 else format(number, "f")


def _rate(number: Decimal) -> dict[str, str]:
    return {"fraction": _text(number), "percent": _text(number * 100)}


def calculate(payload: dict) -> dict:
    """Execute one allowlisted operation, returning decimal strings and explicit units.

    Repeating division is rounded only by the 50-digit Decimal working precision.
    Monetary and count operations normalize comparable inputs to their base units.
    """
    try:
        request = _ADAPTER.validate_python(payload)
    except ValidationError:
        raise CalculationError("INVALID_ARGUMENTS", "The calculation did not match its operation's schema.") from None

    with localcontext() as ctx:
        ctx.prec = 50
        if isinstance(request, Ratio):
            _, (numerator, denominator) = _comparable(request.numerator, request.denominator)
            return {"operation": request.operation, "value": _rate(_safe_divide(numerator, denominator))}
        if isinstance(request, PercentChange):
            unit, (prior, current) = _comparable(request.prior, request.current)
            if prior < 0:
                raise CalculationError("NONPOSITIVE_BASE", "Percent change requires a positive prior amount.")
            delta = current - prior
            return {"operation": request.operation, "delta": {"value": _text(delta), "unit": unit},
                    "change": _rate(_safe_divide(delta, prior))}
        if isinstance(request, VolumePriceChange):
            revenue_change = _growth(request.volume_change) * _growth(request.price_change) - 1
            return {"operation": request.operation, "revenue_change": _rate(revenue_change)}
        if isinstance(request, SolveVolume):
            volume_change = _safe_divide(_growth(request.target_revenue_change), _growth(request.price_change)) - 1
            return {"operation": request.operation, "volume_change": _rate(volume_change)}
        unit, (prior_in, prior_out, current_in, current_out) = _comparable(
            request.prior.inflow, request.prior.outflow, request.current.inflow, request.current.outflow,
        )
        old, new = prior_in - prior_out, current_in - current_out
        delta = new - old
        values = {key: {"value": _text(value), "unit": unit} for key, value in
                  (("prior_net", old), ("current_net", new), ("delta", delta))}
        return {"operation": request.operation, **values, "change": _rate(delta / old) if old > 0 else None}


def tool_request_schema() -> dict:
    """Expose a closed schema without external references for local Skill discovery."""
    schema = _ADAPTER.json_schema()
    definitions = schema.pop("$defs")

    def inline(node):
        if isinstance(node, list):
            return [inline(x) for x in node]
        if not isinstance(node, dict):
            return node
        if "$ref" in node:
            return inline(definitions[node["$ref"].split("/")[-1]])
        return {k: inline(v) for k, v in node.items() if k not in {"title", "discriminator"}}

    return {"type": "object", "properties": {"calculation": inline(schema)},
            "required": ["calculation"], "additionalProperties": False}


async def execute(ctx, calculation: dict):
    """AgentScope boundary; do not treat calculated values as sourced facts."""
    import json
    import time

    from agentscope.message import TextBlock, ToolResultState
    from agentscope.tool import ToolChunk

    from agent_service.agents.budget import BudgetExceeded
    from agent_service.agents.evidence_collector import ToolOutcome

    name = "calculate_financial_metrics"
    started = time.monotonic()
    tags = dict(source_type="skill", tool_id=name, source_kind="calculation",
                source_kind_label="Calculation")
    try:
        if name not in ctx.allowed_tools or "read" not in ctx.allowed_permissions:
            raise CalculationError("TOOL_NOT_ALLOWED", "The calculation tool is not available for this run.")
        ctx.budget.take_tool()
        result = calculate(calculation)
        payload = {"status": "ok", "result": result}
        record = ctx.collector.add_outcome(name, {"operation": result["operation"]},
            ToolOutcome("ok", None, None, int((time.monotonic()-started)*1000), False, "", []),
            **tags)
        record.observation = "deterministic calculation; cite the input source separately"
    except (CalculationError, BudgetExceeded) as exc:
        code = exc.code if isinstance(exc, CalculationError) else "TOOL_BUDGET_EXHAUSTED"
        payload = {"status": "invalid_argument" if isinstance(exc, CalculationError) else "budget_exhausted",
                   "code": code, "message": str(exc)}
        if code == "TOOL_NOT_ALLOWED":
            payload["status"] = "forbidden"
        ctx.collector.add_error(name, {}, code, code,
                                latency_ms=int((time.monotonic()-started)*1000), **tags)
    return ToolChunk(content=[TextBlock(text=json.dumps(payload, ensure_ascii=False, separators=(",", ":")))],
                     state=ToolResultState.SUCCESS if payload["status"] == "ok" else ToolResultState.ERROR)


def function(ctx, operation):
    from functools import partial
    from agentscope.permission import PermissionBehavior, PermissionDecision
    from agentscope.tool import FunctionTool

    allowed = operation["name"] in ctx.allowed_tools and "read" in ctx.allowed_permissions
    return FunctionTool(partial(execute, ctx), name=operation["name"], description=operation["description"],
                        input_schema=operation["parameters"], is_read_only=True,
                        permission=PermissionDecision(
                            behavior=PermissionBehavior.ALLOW if allowed else PermissionBehavior.DENY,
                            message="deterministic local calculation",
                        ))
