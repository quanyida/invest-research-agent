"""Local-only Worker runner; preserve native conversation-history traces for synthetic evaluation."""
from pathlib import Path
import json
import os
import sys
from threading import Lock

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "services/agent-service")]
from agent_service.agents import history_tools
from agent_service.agents.agentscope_runtime import AgentScopeRunner
from agent_service.worker_main import main

TRACE = Path(os.environ["CAP_HISTORY_TRACE"])
LOCK = Lock()
BASE = history_tools.Audit.on_tool_call
TOOLS = TRACE.with_name("data-tool-exposure.jsonl")
BUILD_TOOLKIT = AgentScopeRunner._toolkit


def benchmark_toolkit(self, ctx):
    # External retrieval is the same Tavily operation as the native baseline.
    # Production middleware, Skills and internal-history helpers remain product differences.
    ctx.ensure_capabilities()
    original = dict(ctx.operations)
    search = original.get("web_search")
    if not isinstance(search, dict) or search.get("service") != "tavily":
        raise RuntimeError("benchmark web_search must be the native Tavily operation")
    internal = {name: op for name, op in original.items() if op.get("service") == "conversation_history"}
    ctx.operations = {"web_search": search, **internal}
    ctx.allowed_tools = list(ctx.operations)
    blocked_skills = {"sec-filings", "finance-calculator"}
    ctx.allowed_skills = [name for name in ctx.allowed_skills if name not in blocked_skills]
    ctx.skill_paths = [path for path in ctx.skill_paths if Path(path).name not in blocked_skills]
    with LOCK, TOOLS.open("a", encoding="utf8") as f:
        f.write(json.dumps({"run_id": str(getattr(ctx.run, "id", None) or getattr(ctx.run, "run_id", "")),
                            "external_operations": {"web_search": "tavily"},
                            "filtered_external_operations": sorted(set(original) - set(ctx.operations)),
                            "internal_history_operations": sorted(internal),
                            "skills_enabled": sorted(ctx.allowed_skills)}, ensure_ascii=False)+"\n")
    return BUILD_TOOLKIT(self, ctx)


KEYS = {"query","stock_codes","period","limit","message_ids"}


async def observed(self, tool, input_kwargs, next_handler):
    async for chunk in BASE(self,tool,input_kwargs,next_handler):
        run = self.ctx.run
        fields = dict(run_id=str(getattr(run,"id",None) or getattr(run,"run_id","")),
                      request_id=str(getattr(run,"request_id","")),tool=tool.name,
                      arguments={k:v for k,v in input_kwargs.items() if k in KEYS})
        try:
            body = json.loads(chunk.content[0].text)
            items = body.get("items",[])
            fields.update(status=body.get("status"),count=body.get("count"),
                          truncated=body.get("truncated"),
                          result_ids=[r.get("segment_id") or r.get("id") or r.get("message_id")
                                      for r in items],
                          source_message_ids=[m for r in items for m in r.get("source_message_ids",[])])
        except (AttributeError,IndexError,TypeError,ValueError):
            fields["status"] = "no_structured_evidence"
        with LOCK, TRACE.open("a",encoding="utf8") as f:
            f.write(json.dumps(fields,ensure_ascii=False)+"\n")
        yield chunk


if __name__ == "__main__":
    TRACE.parent.mkdir(parents=True,exist_ok=True)
    TRACE.touch(exist_ok=True)
    history_tools.Audit.on_tool_call = observed
    AgentScopeRunner._toolkit = benchmark_toolkit
    main()
