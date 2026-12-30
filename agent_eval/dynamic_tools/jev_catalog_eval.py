"""Live selector-only probes from three observed research traces and existing Gold."""
import argparse
import asyncio
import json
import os
from pathlib import Path
from time import perf_counter
from types import SimpleNamespace
from .jev_stage_eval import load_model_env


async def run(args):
    load_model_env(args.model_env)
    os.environ.update(INVESTMENT_DATA_MCP_ENABLED="true",INVESTMENT_DATA_DYNAMIC_TOOLS_ENABLED="true",
        INVESTMENT_DATA_MCP_URL=args.platform_url,INVESTMENT_DATA_MCP_TOKEN="",AKTOOLS_MCP_ENABLED="false",
        WEB_SEARCH_ENABLED="false",OBSERVABILITY_ENABLED="false",MEMORY_SERVICE_URL="",
        INVESTMENT_DATA_TOOL_INITIAL_LIMIT="6",INVESTMENT_DATA_TOOL_MAX_ACTIVE="14",
        INVESTMENT_TOOL_SELECTOR_ENABLED="true",INVESTMENT_TOOL_SELECTOR_MODEL="typesafe/jev-latest",
        INVESTMENT_TOOL_SELECTOR_TOP_K="5",INVESTMENT_TOOL_SELECTOR_CANDIDATES="20",
        INVESTMENT_TOOL_SELECTOR_TIMEOUT="5",INVESTMENT_TOOL_SELECTOR_MIN_SCORE="70",
        INVESTMENT_TOOL_SELECTOR_CATALOG_TIMEOUT="12",INVESTMENT_TOOL_SELECTOR_CATALOG_MODE=args.scope)
    from agent_service.agents.run_context import build_run_context
    from agent_service.core.config import get_settings
    from agent_service.tools.loader import ToolLoader
    from agent_eval.dynamic_tools.tool_discovery_eval import cases
    q="综合铖昌科技的财报和相关机构研报分析下未来预期"
    probes=[("broad",q,[],[]),("complex",q+",要求用到最新数据或者最近半年的数据，并且分析当前股价是否price in了预期",[],[]),
        ("follow","机构研报太少了，你弄多几份交叉验证下",[q],[])]
    probes += [(c["id"],c["question"],[],[n["correct_interface"] for n in c["needs"]])
               for c in cases() if c["id"] in args.case]
    with args.out.open("x",encoding="utf8") as f:
        for mode in args.mode:
            os.environ["INVESTMENT_TOOL_SELECTOR_CATALOG_ENABLED"]=mode
            for label,question,history,gold in probes:
                if args.only and label not in args.only:
                    continue
                ctx=build_run_context(SimpleNamespace(run_type="chat",turn=2 if history else 1,
                    question=question,tenant_id="selector-probe",user_id="selector-probe",
                    conversation_id=label),get_settings())
                ctx.selector_history=tuple(history)
                t=perf_counter()
                toolkit=await ToolLoader().toolkit(ctx)
                d=toolkit.financial_discovery
                info=d.selector
                row={"mode":mode,"case":label,"selector":info,"registered":list(d.active),
                    "gold":gold,"gold_registered":[n for n in gold if n in d.active],
                    "eligible":len(d.definitions),"elapsed_ms":round((perf_counter()-t)*1000)}
                f.write(json.dumps(row,ensure_ascii=False)+"\n");f.flush()
                c=info.get("coarse",{})
                print(json.dumps({"case":label,"mode":mode,"registered":row["registered"],
                    "outcome":info.get("selection_outcome"),"retrieval_mode":info.get("retrieval_mode"),
                    "coarse_status":c.get("outcome"),"coarse_ms":c.get("duration_ms"),
                    "coarse_tokens":c.get("total_tokens"),"tokens":info.get("total_tokens"),
                    "elapsed_ms":row["elapsed_ms"],"gold":row["gold_registered"],
                    "required":gold,"recall":[x["name"] for x in info.get("recall",[])]},ensure_ascii=False),flush=True)

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--model-env",type=Path,required=True)
    p.add_argument("--platform-url",default="http://127.0.0.1:8093/mcp")
    p.add_argument("--out",type=Path,required=True)
    p.add_argument("--mode",action="append",choices=["true","false"],default=[])
    p.add_argument("--case",action="append",default=[])
    p.add_argument("--only",action="append",default=[])
    p.add_argument("--scope",choices=["all","research"],default="all")
    a=p.parse_args()
    if not a.mode:a.mode=["true","false"]
    asyncio.run(run(a))

if __name__=="__main__":main()
