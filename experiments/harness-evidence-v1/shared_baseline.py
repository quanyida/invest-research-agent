"""Native neutral baseline, with matched local calculator exposure only.

Execution loop is kept in parity with agent_eval.answer.capability.baseline.
The pinned prompt is imported unmodified. The alternate arm leaves ranking,
scores and web evidence rules completely unchanged.
"""
import asyncio
from datetime import datetime, timezone
import json
import time
from types import SimpleNamespace
from agent_eval.answer.capability import PROMPT
from tool_policy import registered_functions, select_operations, tool_evidence


async def baseline_with_calculator(inputs, case_id, evidence_path):
    from agentscope.agent import Agent
    from agentscope.message import Msg, UserMsg
    from agentscope.tool import Toolkit
    from agent_service.agents.agentscope_runtime import AgentScopeRunner, _final_text
    from agent_service.agents.run_context import build_run_context
    from agent_service.domain.events import EventBridge
    from agent_service.skills.http import functions

    item, = inputs
    runner = AgentScopeRunner()
    ctx = build_run_context(SimpleNamespace(run_type="chat"), runner.settings)
    select_operations(ctx, shared_calc=True, internal=False)
    toolkit = Toolkit(tools=list(functions(ctx)))
    record = tool_evidence(ctx, registered_functions(toolkit), shared_calc=True)
    with evidence_path.open("a", encoding="utf8") as file:
        file.write(json.dumps(dict(case_id=case_id, **record), ensure_ascii=False)+"\n")
    bridge = EventBridge(ctx.collector, ctx.budget, ctx.operations)
    agent = Agent(name="assistant", system_prompt=PROMPT, model=runner._model(),
                  toolkit=toolkit,
                  context_config=runner._context_config(), react_config=runner._react_config(ctx))
    row = dict(question=item["question"], started_at=datetime.now(timezone.utc).isoformat(),
               status="error", answer="")
    start = time.monotonic()
    try:
        async with asyncio.timeout(ctx.budget.timeout_seconds):
            user = UserMsg(name="user", content=item["question"])
            async for event in agent.reply_stream(user, yield_final_msg=True):
                if isinstance(event, Msg):
                    row["answer"] = _final_text(event)
                else:
                    bridge.handle(event)
            if row["answer"] and bridge.llm_audits and bridge.llm_audits[-1]["finish_reason"] not in {
                    "interrupted", "length", "max_tokens", "content_filter", "error"}:
                row["status"] = "done"
            else:
                row["error_code"] = "incomplete"
    except Exception as exc:
        row["error_code"] = type(exc).__name__
    yield dict(row, usage=bridge.usage(), llm_calls=bridge.llm_audits,
               tool_calls=ctx.collector.audits(), evidence=ctx.collector.public_evidences(),
               wall_ms=round((time.monotonic() - start) * 1000))
