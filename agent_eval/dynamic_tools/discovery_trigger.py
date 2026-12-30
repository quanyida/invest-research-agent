"""Compare old and new guidance with dynamic discovery enabled in both arms.
Uses the existing frozen-fixture MCP service and scoring, never a mock model.
Run each arm with its own checkout on sys.path; keep all failed attempts.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
from dataclasses import replace
from types import SimpleNamespace
from uuid import uuid4

import benchmark as common


def matrix():
    cases = {r["id"]: r for r in common.read_jsonl(common.CASES)}
    rows = [dict(cases[k], scenario="covered") for k in
            ("D01", "D03", "D04", "D05", "D07", "D09", "D11", "D13", "D15", "D18")]
    rows.extend(dict(cases[k], scenario="multi") for k in ("D29", "D30"))
    for a, b in (("D03", "D18"), ("D01", "D06"), ("D07", "D12")):
        x, y = cases[a], cases[b]
        rows.append(dict(x, id=f"M-{a}-{b}", scenario="multi",
                         question=x["question"] + " 另外，" + y["question"],
                         want=x["want"] + y["want"]))
    for a, b in (("D01", "D04"), ("D01", "D03"), ("D03", "D06"),
                 ("D04", "D18"), ("D03", "D15")):
        x, y = cases[a], cases[b]
        # Explicitly refer to previous subject but keep the required scope unambiguous.
        q = y["question"].replace("贵州茅台（600519）", "刚才那家公司")
        rows.append(dict(y, id=f"F-{a}-{b}", scenario="followup",
                         question="接着刚才的问题，" + q, prior=x))
    assert len(rows) == 20
    return rows


async def evaluate(args):
    sys.path[:0] = [str(args.checkout / "services/agent-service"),
                    str(args.checkout / "services/api-service"), str(args.checkout)]
    if args.akshare_site:
        sys.path.append(str(args.akshare_site))
    for line in args.model_env.read_text("utf-8-sig").splitlines():
        key, sep, value = line.strip().partition("=")
        if sep and re.fullmatch(r"LLM_[A-Z_]+", key.strip()):
            os.environ[key.strip()] = value.strip().strip(chr(34) + chr(39))
    os.environ.update(INVESTMENT_DATA_MCP_ENABLED="true",
                      INVESTMENT_DATA_DYNAMIC_TOOLS_ENABLED="true",
                      INVESTMENT_DATA_MCP_URL=f"http://127.0.0.1:{args.port}/mcp",
                      INVESTMENT_DATA_MCP_TOKEN="", AKTOOLS_MCP_ENABLED="false",
                      WEB_SEARCH_ENABLED="false", OBSERVABILITY_ENABLED="false",
                      MEMORY_SERVICE_URL="")
    from agent_service.agents.agentscope_runtime import AgentScopeRunner
    from agent_service.agents.chat_context import ChatContext
    from agent_service.tools.akshare.official import discover, official_registry
    import akshare as ak
    definitions, _ = official_registry()
    sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=args.checkout,
                                  text=True).strip()
    rows = [row for row in matrix() if not args.scenario or row["scenario"] == args.scenario]
    if args.extra_followup:
        cases = {r["id"]: r for r in common.read_jsonl(common.CASES)}
        rows = [dict(cases["D08"], id="X-D23-D08", scenario="followup_missing",
                     question="再补充一个指标，" + cases["D08"]["question"], prior=cases["D23"])]
    if args.out.exists():
        raise ValueError("Use a new output path; do not overwrite evidence")
    lock = asyncio.Lock()
    limit = asyncio.Semaphore(args.jobs)

    async def run_one(case, chat, conversation, user):
        maker = AgentScopeRunner()
        maker.settings = replace(maker.settings, memory_service_url="", user_profile_enabled=False)
        if not maker.settings.llm_api_key:
            raise RuntimeError("Real model credentials unavailable")
        model = maker._model()
        original = model._call_api
        rounds, calls, delivered, timeline = [], [], [], []
        async def measured(model_name, messages, tools=None, tool_choice=None, **kw):
            schemas = tools or []
            rounds.append({"tool_names": [s.get("function", {}).get("name") or s.get("name")
                                          for s in schemas],
                           "schema_count": len(schemas)})
            return await original(model_name, messages, tools=tools, tool_choice=tool_choice, **kw)
        object.__setattr__(model, "_call_api", measured)
        maker._model = lambda: model
        run = SimpleNamespace(question=case["question"], run_type="chat", conversation_id=conversation,
                              message_id=uuid4(), request_id=uuid4(), run_id=uuid4(), user_id=user)
        async def deliver(result):
            delivered.append(result)
            return False
        start = time.monotonic()
        initial = discover(case["question"], definitions, ak.search, 6)[0]
        result = {"initial_predicted": initial, "want": [w["name"] for w in case["want"]],
                  "model": maker.settings.llm_model}
        try:
            async with asyncio.timeout(args.timeout):
                async for event, data in maker.stream(run, chat=chat, deliver_result=deliver):
                    if event == "tool_start":
                        calls.append(data["tool"])
                        timeline.append({"tool": data["tool"], "model_round": len(rounds),
                                         "elapsed_ms": round((time.monotonic()-start)*1000)})
            result.update(common.score(case, delivered[-1], calls, rounds))
        except Exception as exc:
            result.update(status="benchmark_error", error_type=type(exc).__name__,
                          elapsed_ms=round((time.monotonic()-start)*1000), rounds=rounds,
                          model_rounds=len(rounds), tool_functions=calls)
        result["tool_timeline"] = timeline
        return result

    async def task(case):
        async with limit:
            conversation, user = uuid4(), uuid4()
            chat = ChatContext(history_source="benchmark", history_complete=True)
            prior = None
            if "prior" in case:
                prior = await run_one(case["prior"], chat, conversation, user)
                # Preserve real prior Run response, never invent history when it fails.
                if prior.get("answer"):
                    chat.recent_turns = [{"turn": 1, "question": case["prior"]["question"],
                                          "answer": prior["answer"]}]
            result = await run_one(case, chat, conversation, user)
            result.update(id=case["id"], scenario=case["scenario"], arm=args.arm, commit=sha,
                          prior_run=prior)
            async with lock:
                with args.out.open("a", encoding="utf-8") as file:
                    file.write(common.dump(result) + "\n")
                print(case["id"], result["status"], result.get("answer_score"),
                      result.get("tool_functions"), flush=True)
    await asyncio.gather(*(task(case) for case in rows))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--checkout", type=Path, required=True)
    p.add_argument("--akshare-site", type=Path)
    p.add_argument("--model-env", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--arm", choices=("baseline", "treatment"), required=True)
    p.add_argument("--port", type=int, default=18935)
    p.add_argument("--timeout", type=float, default=90)
    p.add_argument("--jobs", type=int, default=2)
    p.add_argument("--scenario", choices=("covered", "multi", "followup"))
    p.add_argument("--extra-followup", action="store_true", help="Additional initially missing follow-up; not in original 20")
    asyncio.run(evaluate(p.parse_args()))


if __name__ == "__main__":
    main()
