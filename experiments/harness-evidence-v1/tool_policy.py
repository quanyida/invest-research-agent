
"""Experiment-only paired lookup of the actual registered Tavily and local calculator tools."""
from collections import Counter
import hashlib
import json

CALC = "calculate_financial_metrics"
WEB = {"web_search": "tavily"}


def select_operations(ctx, *, shared_calc, internal):
    original = dict(ctx.operations)
    names = dict(WEB)
    if shared_calc:
        names[CALC] = "finance_calculator"
    allowed = {}
    for name, service in names.items():
        op = original.get(name)
        if not isinstance(op, dict) or op.get("service") != service:
            raise RuntimeError(f"benchmark operation {name} missing or not registered to {service}")
        allowed[name] = op
    if internal:
        allowed.update({name: op for name, op in original.items()
                        if op.get("service") == "conversation_history"})
    ctx.operations = allowed
    ctx.allowed_tools = list(allowed)
    return sorted(set(original)-set(allowed))


def registered_functions(toolkit):
    return [getattr(t, "tool", t) for g in toolkit.tool_groups for t in g.tools]


def tool_evidence(ctx, functions, *, shared_calc):
    tools = sorted(t.name for t in functions)
    counts = Counter(tools)
    wanted = {"web_search", *([CALC] if shared_calc else [])}
    if any(counts[name] != 1 for name in wanted) or (not shared_calc and counts[CALC]):
        raise RuntimeError("baseline external or shared-calculator tool registration mismatch")
    allowed_internal = {name for name, op in ctx.operations.items()
                        if op.get("service") == "conversation_history"}
    if set(tools) - wanted - allowed_internal:
        raise RuntimeError("unplanned benchmark tool exposed")
    sigs = {name: hashlib.sha256(json.dumps(ctx.operations[name], ensure_ascii=False,
                                          sort_keys=True, separators=(",", ":")).encode()).hexdigest()
            for name in sorted(wanted)}
    return dict(function_names=tools, external_operations=WEB, native_calculator=shared_calc,
                shared_operation_sha256=sigs, internal_history_operations=sorted(allowed_internal))
