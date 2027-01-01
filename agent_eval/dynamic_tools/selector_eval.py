"""Reproducible A/B/C on the real Agent Loop and isolated MCP fixtures.
Do not count selector fallback arms as successful C/B experiments.
"""
from __future__ import annotations

import argparse
import asyncio
from collections import Counter
from dataclasses import replace
import json
import math
import os
from pathlib import Path
import re
import statistics
import time
from types import SimpleNamespace
from uuid import uuid4

from agent_eval.dynamic_tools import benchmark as common

CASES = common.ROOT / "agent_eval/cases/dynamic_akshare/selector_abc.jsonl"


def matrix():
    source = {r["id"]: r for r in common.read_jsonl(common.CASES)}
    rows = []
    for key in ("D01","D03","D04","D05","D07","D09","D11","D13","D15","D18"):
        rows.append(dict(source[key], id="S"+str(len(rows)+1).zfill(2), scenario="single"))
    for keys in (("D01","D03"),("D03","D04"),("D04","D06"),("D01","D18"),
                 ("D03","D15"),("D04","D18"),("D01","D03","D04"),("D03","D06","D15"),
                 ("D04","D06","D18"),("D01","D04","D15","D18")):
        chosen = [source[k] for k in keys]
        rows.append({"id": "S"+str(len(rows)+1).zfill(2), "scenario": "company",
                     "question": "逐项查询贵州茅台不同研究维度，各事实提供原单位和对应引用。" +
                                 " ".join(c["question"] for c in chosen),
                     "want": [w for c in chosen for w in c["want"]]})
    tickers = [("贵州茅台","600519",102.37),("平安银行","000001",11.23),
               ("浦发银行","600000",8.64),("工商银行","601398",5.17),
               ("中国平安","601318",40.18),("招商银行","600036",36.42)]
    for i,j in ((0,1),(1,2),(2,3),(3,4),(4,5)):
        pair = [tickers[i],tickers[j]]
        wants=[]
        for company,symbol,value in pair:
            item = dict(source["D01"]["want"][0])
            item.update(params={**item["params"],"symbol":symbol},value=value)
            wants.append(item)
        rows.append({"id":"S"+str(len(rows)+1).zfill(2),"scenario":"comparison",
                     "question":"比较"+ "和".join(f"{n}({s})" for n,s,_ in pair)+
                             "在2024年6月3日东方财富不复权日线收盘价，分别给出原始数值（元）及各自引用。",
                     "want":wants})
    for keys in (("D13","D14","D20"),("D09","D10","D24"),("D05","D06","D08"),
                 ("D17","D18","D23"),("D07","D12","D24")):
        chosen=[source[k] for k in keys]
        rows.append({"id":"S"+str(len(rows)+1).zfill(2),"scenario":"complex",
                     "question":"研究下面不同市场或行业维度，逐项核对数据、时点和单位，并附独立来源；不需要投资建议。"+
                                 " ".join(c["question"] for c in chosen),
                     "want":[w for c in chosen for w in c["want"]]})
    assert len(rows)==30
    return rows


def serve(args):
    import pandas as pd
    import uvicorn
    from app import data
    from app.server import build_app
    from app.data_contract import assess
    wanted={}
    for case in common.read_jsonl(args.cases):
        for item in case["want"]:
            specs=wanted.setdefault(item["name"],[])
            if item not in specs: specs.append(item)
    data.Cache.get=lambda *a:None
    data.Cache.put=lambda *a:None
    class Provider:
        def prepare(self,entry,params):
            known={p["name"]:p for p in entry["parameters"]}
            if set(params)-known.keys(): raise data.DataError("INVALID_ARGUMENTS","Unexpected parameter")
            effective={k:p["default"] for k,p in known.items() if p["default_known"]}
            effective.update(params)
            hits=[spec for spec in wanted.get(entry["name"],[])
                  if all(effective.get(k)==v for k,v in spec["params"].items())]
            if len(hits)!=1:
                raise data.DataError("FIXTURE_SCOPE_MISMATCH","No unique fixed row for requested scope")
            spec=hits[0]
            cols={f["name"]:None for f in entry["response_fields"]}
            cols.update(spec["labels"])
            cols[spec["field"]]=spec["value"]
            frame=pd.DataFrame([cols])
            assess(entry,frame,effective)
            return lambda **_:frame.copy(),params,effective
    uvicorn.run(build_app(args.root,provider=Provider()),host="127.0.0.1",port=args.port,
                workers=1,access_log=False)


def evaluate_facts(case,result,rounds):
    from packages.citations import CITATION_RE, mask_code
    from agent_service.tools.akshare.catalog import load_definitions
    direct={d.name:d for d in load_definitions()}
    records={r["step"]:r for r in result.meta.get("financial_script_runtime",result.meta.get("dynamic_tool_groups",{})).get("tool_calls",[])}
    by_id={str(e.get("citation_id") or e.get("id")):e for e in result.evidences if not e.get("empty_result")}
    ev_ids=set(by_id)
    first=set(rounds[0]["tool_names"]) if rounds else set()
    offered={n for row in rounds for n in row["tool_names"]}
    text=mask_code(result.answer or "")
    facts=[]
    for w in case["want"]:
        defaults={k:v["default"] for k,v in direct[w["name"]].parameters_schema()["properties"].items()
                  if "default" in v}
        matched=[]
        for audit in result.tool_audits:
            name,params=common.selected_interface(audit)
            if name==w["name"] and audit["status"]=="ok" and all(
                (defaults|params).get(k)==v for k,v in w["params"].items()
            ): matched.append(audit)
        ids={str(e) for audit in matched for e in records.get(audit["step"],{}).get("evidence_ids",[])} & ev_ids
        cited=any(common.has_value(clause,w["value"]) and bool(set(CITATION_RE.findall(clause)) & ids)
                  for clause in common.SEP.split(text))
        from agent_eval.dynamic_tools.tool_discovery_eval import returned_fact
        matching_rows=[{"evidence_id":e, "data": returned_fact(by_id[e],w)} for e in sorted(ids)]
        facts.append({"name":w["name"],"params":w["params"], "field":w["field"],
                      "data_satisfied":any(item["data"] is not None for item in matching_rows),
                      "matched_rows":matching_rows,"initial":w["name"] in first,
                      "offered":w["name"] in offered,"successful":bool(matched),"evidence_ids":sorted(ids),
                      "value_correct":common.has_value(text,w["value"]),"cited_with_value":cited})
    return facts


async def evaluate(args):
    for line in args.model_env.read_text("utf-8-sig").splitlines():
        key,sep,value=line.strip().partition("=")
        if sep and re.fullmatch(r"LLM_[A-Z_]+",key.strip()):
            os.environ[key.strip()]=value.strip().strip(chr(34)+chr(39))
    os.environ.update(INVESTMENT_DATA_MCP_ENABLED="true",INVESTMENT_DATA_DYNAMIC_TOOLS_ENABLED="true",
        INVESTMENT_DATA_MCP_URL=f"http://127.0.0.1:{args.port}/mcp",INVESTMENT_DATA_MCP_TOKEN="",
        AKTOOLS_MCP_ENABLED="false", WEB_SEARCH_ENABLED="false", OBSERVABILITY_ENABLED="false",
        MEMORY_SERVICE_URL="", INVESTMENT_DATA_TOOL_INITIAL_LIMIT="6",INVESTMENT_DATA_TOOL_MAX_ACTIVE="14",
        INVESTMENT_TOOL_SELECTOR_ENABLED=str(args.arm!="A").lower(),INVESTMENT_TOOL_SELECTOR_MODEL="typesafe/jev-latest",
        INVESTMENT_TOOL_SELECTOR_TOP_K=str(args.selector_top_k), INVESTMENT_TOOL_SELECTOR_CANDIDATES="20",
        INVESTMENT_TOOL_SELECTOR_TIMEOUT="5", INVESTMENT_TOOL_SELECTOR_MIN_SCORE="70")
    if args.trace_port:
        os.environ.update(OBSERVABILITY_ENABLED="true", OTEL_EXPORTER_OTLP_ENDPOINT=f"http://127.0.0.1:{args.trace_port}")
    from agent_service.agents.agentscope_runtime import AgentScopeRunner
    from agent_service.tools.loader import ToolLoader
    from agent_service.tools.akshare.official import official_registry
    from agent_service.tools.akshare.selector import select
    from agent_service.agents.budget import Budget
    if args.out.exists(): raise ValueError("Do not overwrite the evidence")
    if args.arm!="A":
        settings=AgentScopeRunner().settings
        definitions,_=official_registry()
        if args.verified_catalog_probe:
            info=json.loads(args.verified_catalog_probe.read_text("utf8"))
            if not (info.get("model")==settings.investment_tool_selector_model
                    and info.get("selection_success") is True and 0 < info.get("scored_tool_count",0)<=20
                    and info.get("protocol")=="decisions"):
                raise ValueError("The provided catalog probe does not establish Decisions readiness")
            names=info.get("selected",[])
            print("reusing successful candidate preflight, actual per-Run selector remains live",flush=True)
        else:
            from agent_service.tools.akshare.coverage import recall_by_need
            import akshare as ak
            question=common.read_jsonl(args.cases)[1]["question"]
            candidates,groups,_,_=await asyncio.to_thread(recall_by_need,question,definitions,ak.search,20)
            names,info=await select(SimpleNamespace(settings=settings,run=SimpleNamespace(question=question),
                                                   budget=Budget(120),selector_history=()),definitions,5,candidates,need_groups=groups)
        print("selector preflight",json.dumps({k:info.get(k) for k in
                 ("selection_success","fallback_reason","http_status","total_tokens","duration_ms")}),flush=True)
        if not names:
            print("Selector preflight fallback; per-case failures remain included", flush=True)
    discoveries={}
    search_traces={}
    from contextlib import aclosing
    from contextvars import ContextVar
    from agentscope.event import ToolResultEndEvent
    from agentscope.tool import Toolkit
    from agent_service.domain.events import EventBridge
    from agent_service.tools.akshare.toolkit import RunFinancialTools

    # Eval-only instrumentation. Native tool completions may drain several
    # governance records at once, so use their actual collector steps instead
    # of assigning the triggering native event's ID to every drained record.
    native_call_id = ContextVar("selector_eval_native_call_id", default=None)
    original_call = Toolkit.call_tool
    async def identified_call(self, tool_call, *a, **kw):
        async with aclosing(original_call(self,tool_call,*a,**kw)) as stream:
            while True:
                token=native_call_id.set(tool_call.id)
                try:
                    value=await anext(stream)
                except StopAsyncIteration:
                    return
                finally:
                    native_call_id.reset(token)
                yield value
    Toolkit.call_tool = identified_call

    original_handle = EventBridge.handle
    def identified_events(self,event):
        pending = [r for r in self.collector.records if not r.emitted and r.is_primary] if isinstance(event,ToolResultEndEvent) else []
        result = original_handle(self,event)
        if isinstance(event,ToolResultEndEvent):
            completions = [data for kind,data in result if kind=="tool_end"]
            if pending and len(pending)==len(completions) and all(
                (r.tool,r.status)==(data.get("tool"),data.get("status")) for r,data in zip(pending,completions)
            ):
                for record,data in zip(pending,completions):
                    data.update(step=record.seq,args=record.args)
            elif not pending and len(completions)==1:
                completions[0]["tool_call_id"] = event.tool_call_id
        return result
    EventBridge.handle = identified_events
    original_activate=RunFinancialTools.activate
    async def tracked_activate(self,query,initial=False):
        # Eval-only recording of raw synthetic test queries. Production tracing
        # continues to emit only safe candidate names and counts.
        run_id=str(self.ctx.run.run_id)
        entry={"query":query, "phase":"initial" if initial else "extension",
               "tool_call_id":native_call_id.get() if not initial else None,
               "active_before":list(self.active),"official_lookups":[]}
        search_traces.setdefault(run_id,[]).append(entry)
        original_lookup=self.lookup
        def traced(q,**kw):
            frame=original_lookup(q,**kw)
            entry["official_lookups"].append({"query":q,"rows":[{
                "name":n,"score":float(score)} for n,score in zip(frame["接口名"],frame["匹配分"])]})
            return frame
        self.lookup=traced
        try:
            names,capped=await original_activate(self,query,initial)
            entry.update(added=names,capped=capped)
            return names,capped
        finally:
            self.lookup=original_lookup
            entry["active_after"]=list(self.active)
    RunFinancialTools.activate=tracked_activate
    original=ToolLoader.toolkit
    async def instrumented(self,ctx):
        tk=await original(self,ctx)
        discoveries[str(ctx.run.run_id)] = getattr(tk,"financial_discovery",None)
        if args.arm=="B":
            await tk.remove_tool(["discover_financial_tools","mcp__investment_data__get_data",
                                  "mcp__investment_data__search_interfaces","mcp__investment_data__describe_interface"])
            ctx.allowed_tools[:]=[n for n in ctx.allowed_tools if n not in {
                "discover_financial_tools","mcp__investment_data__get_data",
                "mcp__investment_data__search_interfaces","mcp__investment_data__describe_interface"}]
        return tk
    ToolLoader.toolkit=instrumented
    limit=asyncio.Semaphore(args.jobs)
    lock=asyncio.Lock()
    rows=common.read_jsonl(args.cases)
    if args.case_id: rows=[r for r in rows if r["id"] in args.case_id]
    if args.limit: rows=rows[:args.limit]
    if not rows: raise ValueError("No matching case")
    if args.allow_fallback_smoke and len(rows)>1: raise ValueError("Fallback smoke must be a single case")
    async def one(case):
        async with limit:
            start=time.monotonic()
            runner=AgentScopeRunner()
            runner.settings=replace(runner.settings,memory_service_url="",user_profile_enabled=False)
            real=runner._model()
            original=real._call_api
            rounds=[]; timeline=[]; delivered=[]
            async def measured(model_name,messages,tools=None,tool_choice=None,**kw):
                rounds.append({"tool_names":[s.get("function",{}).get("name") or s.get("name") for s in tools or []]})
                return await original(model_name,messages,tools=tools,tool_choice=tool_choice,**kw)
            object.__setattr__(real,"_call_api",measured)
            runner._model=lambda:real
            run=SimpleNamespace(question=case["question"],run_type="chat",conversation_id=uuid4(),message_id=uuid4(),
                                request_id=uuid4(),run_id=uuid4(),user_id=uuid4())
            chat=SimpleNamespace(scope_messages=lambda:[],history_source="benchmark",history_complete=True,
                                 history_pages=0,recent_turns=[])
            async def deliver(result):
                delivered.append(result)
                return False
            row={"id":case["id"],"scenario":case["scenario"],"arm":args.arm,"model":runner.settings.llm_model,
                 "run_id":str(run.run_id),"selector_top_k":args.selector_top_k,"target_count":len(case["want"]),"expected_names":[w["name"] for w in case["want"]],
                 "rounds":rounds,"timeline":timeline}
            try:
                async with asyncio.timeout(args.timeout):
                    async for event,payload in runner.stream(run,chat=chat,deliver_result=deliver):
                        if event in {"tool_start","tool_end"}:
                            timeline.append({"event":event,"tool":payload.get("tool"),"ms":round((time.monotonic()-start)*1000),
                                             "round":len(rounds),"status":payload.get("status"),
                                             **{k:payload[k] for k in ("step","tool_call_id","args") if k in payload}})
                result=delivered[-1]
                meta=result.meta.get("dynamic_tool_groups",{})
                costs=meta.get("selector")
                provider_usage=meta.get("provider_token_usage",[])
                evidence_by_step={r["step"]:r.get("evidence_ids",[]) for r in meta.get("tool_calls",[])}
                main_tokens=(sum(u["input"]+u["output"] for u in provider_usage)
                             if provider_usage and all(u["status"]=="available" for u in provider_usage) else None)
                selector_tokens=costs.get("total_tokens") if costs is not None else (0 if args.arm=="A" else None)
                row.update(status=result.status,answer=result.answer,facts=evaluate_facts(case,result,rounds),
                           selector=costs,valid_arm=(args.arm=="A" or bool(costs and costs["selection_success"])),
                           main_tokens=main_tokens,selector_tokens=selector_tokens,
                           total_tokens=main_tokens+selector_tokens if main_tokens is not None and selector_tokens is not None else None,
                           audits=[{**{k:r.get(k) for k in ("step","tool","args","status","latency_ms","error_code")},
                                    **({"evidence_ids":evidence_by_step[r["step"]]} if r["step"] in evidence_by_step else {})}
                                   for r in result.tool_audits],
                           discovery_events=meta.get("discovery_events"))
            except Exception as e:
                row.update(status="benchmark_error",error_type=type(e).__name__,valid_arm=False)
            discovery=discoveries.pop(str(run.run_id),None)
            if discovery is not None and "selector" not in row:
                row.update(selector=discovery.selector,discovery_events=discovery.events,
                           selector_tokens=discovery.selector.get("total_tokens") if discovery.selector else None)
            row["discovery_trace"]=search_traces.pop(str(run.run_id),[])
            actual=[x["ms"] for x in timeline if x["event"]=="tool_end" and x.get("status")=="ok"
                    and (str(x["tool"]).startswith(("stock_","index_")) or x["tool"]=="mcp__investment_data__get_data")]
            row["first_actual_data_ms"]=min(actual) if actual else None
            row["elapsed_ms"]=round((time.monotonic()-start)*1000)
            async with lock:
                with args.out.open("a",encoding="utf8") as f: f.write(common.dump(row)+"\n")
                print(row["id"],row["status"],row.get("valid_arm"),flush=True)
    await asyncio.gather(*(one(case) for case in rows))
    if args.trace_port:
        from opentelemetry import trace
        provider=trace.get_tracer_provider()
        if hasattr(provider,"force_flush"): provider.force_flush()


def summarize(args):
    for path in args.files:
        rows=common.read_jsonl(path)
        facts=[f for r in rows for f in r.get("facts",[])]
        targets=sum(r["target_count"] for r in rows)
        def avg(key):
            v=[r[key] for r in rows if r.get(key) is not None]
            return {"mean":statistics.mean(v) if v else None,"observed":len(v)}
        valid=sum(bool(r.get("valid_arm")) for r in rows)
        elapsed=sorted(r["elapsed_ms"] for r in rows)
        start_calls=[x for r in rows for x in r["timeline"] if x["event"]=="tool_start"]
        discovered_cases=0; missing_count=0; recalled=0; offered=0; duplicate=0; registered=0
        data_calls=0; data_latency=0; selector_times=[]
        for r in rows:
            calls=[x["tool"] for x in r["timeline"] if x["event"]=="tool_start"]
            discovered_cases += "discover_financial_tools" in calls
            names=r.get("expected_names") or [f["name"] for f in r.get("facts",[])]
            first=set(r["rounds"][0]["tool_names"]) if r["rounds"] else set()
            whole={n for rr in r["rounds"] for n in rr["tool_names"]}
            offered+=sum(n in first for n in names)
            missing=[n for n in names if n not in first]
            missing_count+=len(missing); recalled+=sum(n in whole for n in missing)
            adds=[n for event in r.get("discovery_events") or [] for n in event["added"]]
            registered+=len(adds); duplicate+=len(adds)-len(set(adds))
            for audit in r.get("audits",[]):
                if str(audit["tool"]).startswith(("stock_","index_")) or audit["tool"]=="mcp__investment_data__get_data":
                    data_calls+=1; data_latency+=audit.get("latency_ms") or 0
            if r.get("selector") and r["selector"].get("duration_ms") is not None:
                selector_times.append(r["selector"]["duration_ms"])
        print(common.dump({"arm":rows[0]["arm"],"cases":len(rows),"valid_arm":valid,
            "completed":sum(r["status"]=="done" for r in rows),"strict":sum(
                bool(r.get("facts")) and all(f["value_correct"] and f["cited_with_value"] for f in r["facts"]) for r in rows),
            "coverage":[offered,targets],"evidence":[sum(bool(f["evidence_ids"]) for f in facts),targets],
            "missing_target_recall":[recalled,missing_count],"duplicate_registrations":[duplicate,registered],
            "discover_calls":sum(x["tool"]=="discover_financial_tools" for x in start_calls),
            "discover_cases":[discovered_cases,len(rows)],"financial_calls":data_calls,"financial_latency_ms":data_latency,
            "main_model_rounds":sum(len(r["rounds"]) for r in rows),
            "selector_ms":{"mean":statistics.mean(selector_times) if selector_times else None,"observed":len(selector_times)},
            "search_ms":{"mean":statistics.mean([e["search_ms"] for r in rows for e in r.get("discovery_events") or [] if e["phase"]=="initial"]) if any(e["phase"]=="initial" for r in rows for e in r.get("discovery_events") or []) else None},
            "first_actual_data_ms":avg("first_actual_data_ms"),
            "total_tokens":avg("total_tokens"),"selector_tokens":avg("selector_tokens"),"main_tokens":avg("main_tokens"),
            "p50_ms":statistics.median(elapsed),"p95_ms":elapsed[max(0,math.ceil(.95*len(elapsed))-1)],
            "comparable":valid==len(rows) and len(rows)==30}))


def main():
    p=argparse.ArgumentParser(description=__doc__)
    sub=p.add_subparsers(required=True)
    m=sub.add_parser("matrix");m.set_defaults(run=lambda a: CASES.write_text(
        "".join(common.dump(r)+"\n" for r in matrix()),encoding="utf8"))
    s=sub.add_parser("fixture");s.add_argument("--root",type=Path,required=True);s.add_argument("--port",type=int,default=19107)
    s.add_argument("--cases",type=Path,default=CASES);s.set_defaults(run=serve)
    r=sub.add_parser("run");r.add_argument("--arm",choices=("A","B","C"),required=True)
    r.add_argument("--model-env",type=Path,required=True);r.add_argument("--out",type=Path,required=True)
    r.add_argument("--port",type=int,default=19107);r.add_argument("--limit",type=int,default=0)
    r.add_argument("--cases",type=Path,default=CASES);r.add_argument("--jobs",type=int,default=2)
    r.add_argument("--timeout",type=float,default=120);r.add_argument("--allow-fallback-smoke",action="store_true")
    r.add_argument("--trace-port",type=int,default=0)
    r.add_argument("--case-id",action="append")
    r.add_argument("--selector-top-k",type=int,choices=range(1,6),default=5,help="Eval-only forced initial gap; default production cap is unchanged.")
    r.add_argument("--verified-catalog-probe",type=Path)
    r.set_defaults(run=lambda a:asyncio.run(evaluate(a)))
    q=sub.add_parser("summarize");q.add_argument("files",nargs="+",type=Path);q.set_defaults(run=summarize)
    args=p.parse_args();args.run(args)


if __name__=="__main__":main()
