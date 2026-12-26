"""Paired live collection for the investment_capability_v1 Answer Eval."""
import argparse
import asyncio
from datetime import datetime, timezone
from pathlib import Path
import sys
import time
from types import SimpleNamespace

from ..__main__ import collect, read

ROOT = Path(__file__).resolve().parent
CASES = ROOT / "cases/investment_capability_v1.jsonl"
RUBRIC = ROOT / "rubrics/investment_capability_v1.json"
PROMPT = "你是一名通用问答助手。准确、清晰地回答用户问题。需要外部信息时可使用网页搜索，注明来源，无法确认时请说明。"


async def baseline(inputs):
    from agentscope.agent import Agent
    from agentscope.message import Msg, UserMsg
    from agentscope.tool import Toolkit
    from agent_service.agents.agentscope_runtime import AgentScopeRunner, _final_text
    from agent_service.agents.run_context import build_run_context
    from agent_service.domain.events import EventBridge
    from agent_service.tools.loader import ToolLoader

    item, = inputs
    runner = AgentScopeRunner()
    ctx = build_run_context(SimpleNamespace(run_type="chat"), runner.settings)
    search = ctx.operations.get("web_search")
    if search is None:
        raise ValueError("The original paired benchmark requires explicitly enabled Tavily; "
                         "it cannot be run with the normal no-Tavily configuration.")
    if search["service"] != "tavily":
        raise ValueError("expected Tavily web_search")
    ctx.operations = {"web_search": search}
    ctx.allowed_tools = ["web_search"]
    bridge = EventBridge(ctx.collector, ctx.budget, ctx.operations)
    agent = Agent(name="assistant", system_prompt=PROMPT, model=runner._model(),
                  toolkit=Toolkit(tools=list(ToolLoader().python_tools(ctx))),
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


async def paired(out, cases=CASES):
    from agent_service.core.config import get_settings

    settings = get_settings()
    if settings.llm_model != read(RUBRIC)[0]["criteria"][0]["model"]:
        raise ValueError("model differs from pinned rubric")
    async with asyncio.TaskGroup() as tasks:
        for arm, driver in (("agent", None), ("baseline", baseline)):
            args = argparse.Namespace(suite="answer", format="native", cases=cases,
                                      frozen=None, out=out / arm)
            tasks.create_task(collect(args, driver=driver))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path)
    sys.path.insert(0, str(ROOT.parent.parent / "services/agent-service"))
    asyncio.run(paired(parser.parse_args().out))
