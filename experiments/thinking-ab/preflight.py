"""Prove the actual AgentScope adapter and gateway activate/deactivate thinking."""
import argparse
import asyncio
import json
from pathlib import Path
import sys
from dataclasses import replace

from gateway_capture import Gateway, configured_model

ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT),str(ROOT/"services/agent-service")]
from agent_service.agents.agentscope_runtime import AgentScopeRunner
from agentscope.message import UserMsg

QUESTION="What is 37 multiplied by 19, less 23? Respond with just the integer."
MODEL="deepseek/deepseek-v4.1-flash-1214"


async def exercise(proxy):
    failures={}
    for arm in ("off","on"):
        runner=AgentScopeRunner()
        runner.settings=replace(runner.settings,llm_base_url=proxy.url,llm_api_key="local-observer",
            llm_model=MODEL,llm_enable_thinking=(arm=="on"),llm_temperature=.2,
            llm_context_size=278528,llm_max_tokens=8192,context_compression_threshold=.90)
        with proxy.activate("THINKING-CANARY",1,arm):
            try:
                response=await runner._model()([UserMsg("user",QUESTION)])
                if hasattr(response,"__aiter__"):
                    async for _ in response:
                        pass
            except Exception as err:
                failures[arm]=type(err).__name__
    return failures


def main():
    arg=argparse.ArgumentParser()
    arg.add_argument("--env-file",type=Path,required=True)
    arg.add_argument("--out",type=Path,required=True)
    args=arg.parse_args()
    args.out.mkdir(parents=True,exist_ok=False)
    settings=configured_model(args.env_file)
    raw=args.out/"wire.jsonl"
    with Gateway(settings["LLM_BASE_URL"],settings["LLM_API_KEY"],settings["LLM_MODEL"],raw) as proxy:
        failures=asyncio.run(exercise(proxy))
    rows=[json.loads(line) for line in raw.read_text("utf8").splitlines()] if raw.exists() else []
    evidence={}
    for row in rows:
        usage=row["usage"] or {}
        evidence[row["arm"]]=dict(status=row["status"],wire_flag=row["settings"]["enable_thinking"],
            temperature=row["settings"]["temperature"],reasoning_present=row["returned_reasoning"],
            reasoning_tokens=(usage.get("completion_tokens_details") or {}).get("reasoning_tokens"),
            prompt_tokens=usage.get("prompt_tokens"),completion_tokens=usage.get("completion_tokens"),
            elapsed_ms=row["elapsed_ms"],response_model=row.get("response_model"),wire=row["settings"])
    off,on=evidence.get("off",{}),evidence.get("on",{})
    valid=(not failures and off.get("status")==on.get("status")==200 and
           off.get("wire_flag") is False and on.get("wire_flag") is True and
           not off.get("reasoning_present") and off.get("reasoning_tokens")==0 and
           on.get("reasoning_present") and (on.get("reasoning_tokens") or 0)>0)
    out=dict(gate_passed=valid,model=MODEL,question=QUESTION,errors=failures,evidence=evidence)
    (args.out/"preflight.json").write_text(json.dumps(out,indent=2)+"\n","utf8")
    print(json.dumps(out))
    return 0 if valid else 2


if __name__=="__main__":
    raise SystemExit(main())
