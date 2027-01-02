"""Public read-only tool: compute from current Run evidence, not caller values."""
import time
import json
from itertools import chain, islice
from dataclasses import dataclass

from agentscope.middleware import MiddlewareBase
from agentscope.message import TextBlock, ToolResultState
from agentscope.tool import ToolChunk

from agent_service.agents.calculation_receipt import EvidenceInputs, CalculationError, create_receipt, KIND, TOOL
from agent_service.agents.evidence_collector import ToolOutcome


@dataclass
class _RetryState:
    signature: tuple
    failures: int = 0
    blocked: bool = False
    reason: str = ""


def _input_index(ctx):
    return EvidenceInputs(getattr(ctx.run, "run_id", None),
                          ctx.collector.public_evidences(), ctx.collector.audits())


def _retry_state(ctx, index):
    # Only newly authorized numeric evidence can reopen a blocked calculator.
    # Repeated fetches of untyped data and calculator error records cannot.
    signature = tuple(sorted((eid, env[2]) for eid, env in index.envelopes.items()))
    state = getattr(ctx, "_calculation_retry_state", None)
    if state is None or state.signature != signature:
        state = _RetryState(signature)
        ctx._calculation_retry_state = state
    return state


def _error(ctx, index, state, args, reason, started, fields):
    available = []
    if not state.blocked:
        for eid in index.envelopes:
            for cell in index.cells(eid):
                available.append({k: cell[k] for k in ("evidence_id", "field_path", "row_index",
                                                       "entity", "metric", "period", "unit")})
                if len(available) >= 12:
                    break
            if len(available) >= 12:
                break
        state.failures += 1
        # There is no parameter correction that can manufacture two trusted
        # cells. With usable evidence permit one correction; after two
        # consecutive failures await newly authorized evidence. A success
        # resets failures so unrelated valid calculations are not penalized.
        state.blocked = len(available) < 2 or state.failures >= 2
        state.reason = reason
    else:
        reason = state.reason
    error = {"code": "CALCULATION_INVALID", "reason": reason,
             "retryable": not state.blocked,
             "message": ("当前可核验输入不足或连续校验失败；不要继续变换路径或运算重试。"
                         "只有取得新的可核验原始 Evidence 后才可再次计算；否则如实注明未取得计算凭证。"
                         if state.blocked else
                         "仅允许根据下面真实字段引用校正一次；未列为可核验的证据不能用于计算。")}
    if available and not state.blocked:
        error["available_inputs"] = available
    if state.blocked:
        error["recoverable_by"] = "new_verified_evidence"
    message = json.dumps(error, ensure_ascii=False, separators=(",", ":"))
    ctx.collector.add_error(TOOL, args, "CALCULATION_INVALID", message,
                            latency_ms=int((time.monotonic()-started)*1000), **fields)
    return ToolChunk(content=[TextBlock(text=message)], state=ToolResultState.ERROR)


def _canonical_refs(refs):
    """Accept an exact source column at the tool boundary; receipts stay canonical."""
    if not isinstance(refs, list):
        return refs
    out = []
    for ref in refs:
        if isinstance(ref, dict) and isinstance(path := ref.get("field_path"), str):
            # No path traversal: read_cell still looks up an exact allowlisted column.
            if path and not path.startswith("data.rows."):
                ref = {**ref, "field_path": "data.rows." + path}
        out.append(ref)
    return out


class CalculationAvailabilityMiddleware(MiddlewareBase):
    """Expose the calculator only with enough attested cells and no retry block.

    The Toolkit and other tools are unchanged. Native AgentScope obtains its
    normal schemas next round; new attested source cells reopen calculation.
    The handler also refuses calls made against the blocked evidence set.
    """
    def __init__(self, ctx):
        self.ctx = ctx

    async def on_model_call(self, agent, input_kwargs, next_handler):
        tools = input_kwargs.get("tools") or []
        if any(t.get("function", {}).get("name") == TOOL for t in tools):
            index = _input_index(self.ctx)
            state = _retry_state(self.ctx, index)
            # All supported operations require at least two source cells.
            candidates = chain.from_iterable(index.cells(eid) for eid in index.envelopes)
            if state.blocked or len(list(islice(candidates, 2))) < 2:
                tools = [t for t in tools if t.get("function", {}).get("name") != TOOL]
                input_kwargs = {**input_kwargs, "tools": tools}
                if not tools:
                    input_kwargs["tool_choice"] = None
        return await next_handler(**input_kwargs)


async def calculate(ctx, operation, inputs, weights=None, comparison=None):
    started = time.monotonic()
    index = _input_index(ctx)
    state = _retry_state(ctx, index)
    args = {"operation": operation, "inputs": inputs}
    if weights is not None:
        args["weights"] = weights
    if comparison is not None:
        args["comparison"] = comparison
    fields = {"channel": "calculation", "source_type": "native", "tool_id": TOOL,
              "source_kind": "derived", "source_kind_label": "计算凭证", "source_name": "本轮确定性计算"}
    if state.blocked:
        return _error(ctx, index, state, args, state.reason, started, fields)
    try:
        receipt = create_receipt(index, operation, _canonical_refs(inputs), _canonical_refs(weights), comparison)
    except CalculationError as exc:
        return _error(ctx, index, state, args, exc.reason, started, fields)
    state.failures = 0
    state.reason = ""

    scope = receipt["scope"]
    ev = {"evidence_type": KIND, "calculation_receipt": receipt, "tool": TOOL,
          "source_title": "本轮确定性计算（非原始数据）", "source_id": TOOL}
    outcome = ToolOutcome("ok", ev, None, int((time.monotonic() - started) * 1000), False, "", [])
    record = ctx.collector.add_outcome(TOOL, args, outcome, **fields)
    reference = record.evidence["id"]
    statement = scope["claim_prefix"] + receipt["output"] + receipt["output_unit"]
    refs = "、".join(receipt["input_evidence_ids"])
    return ToolChunk(content=[TextBlock(text=(
        f"计算凭证（非原始数据）：{receipt['receipt_id']}；输入证据：{refs}。\n"
        "如果在回答中使用此结果，把下一行作为独立的完整结论原样写入（含方括号引用）。"
        "可以另外展示表格，但不要只把凭证放在表格、来源列表或复算说明里。\n"
        f"{statement}[{reference}]。"
    ))], state=ToolResultState.SUCCESS)
