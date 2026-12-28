"""Public read-only tool: compute from current Run evidence, not caller values."""
import time

from agentscope.message import TextBlock, ToolResultState
from agentscope.tool import ToolChunk

from agent_service.agents.calculation_receipt import AtomicInputs, CalculationError, create_receipt, KIND, TOOL
from agent_service.agents.evidence_collector import ToolOutcome


async def calculate(ctx, operation, inputs, weights=None, comparison=None):
    started = time.monotonic()
    evidences = ctx.collector.public_evidences()
    index = AtomicInputs(getattr(ctx.run, "run_id", None), evidences, ctx.collector.audits())
    args = {"operation": operation, "inputs": inputs}
    if weights is not None:
        args["weights"] = weights
    if comparison is not None:
        args["comparison"] = comparison
    fields = {"channel": "calculation", "source_type": "native", "tool_id": TOOL,
              "source_kind": "derived", "source_kind_label": "计算凭证", "source_name": "本轮确定性计算"}
    try:
        receipt = create_receipt(index, operation, inputs, weights, comparison)
    except CalculationError as exc:
        ctx.collector.add_error(TOOL, args, "CALCULATION_INVALID", str(exc), **fields)
        return ToolChunk(content=[TextBlock(text=f"CALCULATION_INVALID: {exc}")], state=ToolResultState.ERROR)

    scope = receipt["scope"]
    # Preserve Guard's existing namespaces. A structured reference is explicitly
    # marked non-atomic and never becomes an input or a sourced fact.
    structured = (not getattr(ctx.settings, "raw_passthrough", True)
                  and any(e.get("facts") for e in evidences))
    facts = [{"kind": KIND, "is_atomic": False, "entity": scope["entity"],
              "metric": scope["metric"], "period": scope["period"],
              "value": receipt["output"], "unit": receipt["output_unit"]}] if structured else []
    ev = {"evidence_type": KIND, "calculation_receipt": receipt, "facts": facts, "tool": TOOL,
          "source_title": "本轮确定性计算（非原始数据）", "source_id": TOOL}
    outcome = ToolOutcome("ok", ev, None, int((time.monotonic() - started) * 1000), False, "", [])
    record = ctx.collector.add_outcome(TOOL, args, outcome, **fields)
    reference = record.evidence["facts"][0]["fact_id"] if structured else record.evidence["id"]
    statement = scope["claim_prefix"] + receipt["output"] + receipt["output_unit"]
    refs = "、".join(receipt["input_evidence_ids"])
    return ToolChunk(content=[TextBlock(text=(
        f"计算凭证（非原始数据）：{receipt['receipt_id']}；输入证据：{refs}。\n"
        "如果在回答中使用此结果，把下一行作为独立的完整结论原样写入（含方括号引用）。"
        "可以另外展示表格，但不要只把凭证放在表格、来源列表或复算说明里。\n"
        f"{statement}[{reference}]。"
    ))], state=ToolResultState.SUCCESS)
