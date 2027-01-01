"""Genuine-model evaluation of business Script runtime; unchanged paired upstream rows.

Run the same immutable cases and model env on the two actual Git checkouts.
The only synthetic inputs are the frozen upstream financial rows, not the model
or its decisions. Keep prior-turn answers as actually produced by each arm.
"""
from __future__ import annotations

import argparse
import asyncio
from collections import Counter
from contextvars import ContextVar
from dataclasses import replace
import json
import math
import os
from pathlib import Path
import re
import statistics
import subprocess
import sys
import time
from types import SimpleNamespace
from uuid import uuid4

HERE = Path(__file__).resolve().parents[2]
CASE_PATH = HERE / "agent_eval/cases/dynamic_akshare/skill_workflow_v1.jsonl"
SOURCE_PATH = HERE / "agent_eval/cases/dynamic_akshare/cases_v1.jsonl"
CATALOG = HERE / "services/investment-data-platform/app/providers/catalog.json"
EXPECTED_SCRIPTS = {'stock_bid_ask_em': 'order_book', 'stock_lrb_em': 'period_statement', 'stock_zcfz_em': 'period_statement', 'stock_a_gxl_lg': 'market_dividend_yield', 'stock_jgdy_tj_em': 'institution_research', 'stock_dxsyl_em': 'ipo_return', 'stock_zh_a_hist_em': 'historical_quote', 'stock_yysj_em': 'disclosure_schedule', 'stock_sy_jz_em': 'goodwill', 'stock_hsgt_stock_statistics_em': 'connect_holdings', 'stock_hk_indicator_eniu': 'historical_valuation', 'stock_board_concept_index_ths': 'board_history', 'stock_board_concept_info_ths': 'concept_snapshot', 'stock_sector_spot': 'industry_quote', 'stock_hsgt_hist_em': 'connect_flow', 'stock_analyst_rank_em': 'analyst_rank', 'stock_sgt_reference_exchange_rate_szse': 'exchange_rate', 'stock_rank_cxg_ths': 'technical_breakout'}
SKILLS = dict(zip(("stock_quote","stock_finance","stock_holder","stock_issue","stock_valuation",
                   "stock_flow","stock_board","stock_research","stock_other"),
                  ("quote","financial","holder","issuance","valuation","flow","board","research","other")))


def load(path):
    return [json.loads(l) for l in Path(path).read_text("utf-8").splitlines() if l.strip()]


def percentile_reference_diagnostic(case, evidences, answer):
    """Recompute from the fixed-case raw rows; a cited snapshot must cover
    the entire expected sample, not merely contain the latest day's PE."""
    from decimal import Decimal, InvalidOperation
    from packages.citations import CITATION_RE, mask_code
    from agent_eval.dynamic_tools import benchmark as common

    def usable(row):
        try:
            d=row["数据日期"]; value=Decimal(str(row["PE(TTM)"]))
            if isinstance(d,str) and value.is_finite() and value>0:
                return d,value
        except (KeyError,TypeError,InvalidOperation):
            pass
        return None

    required={v[0] for row in case["fixture_rows"] if (v:=usable(row))}
    aggregate={};sources={}
    for e in evidences:
        if e.get("source_interface")!=case["fixture_interface"] or not e.get("source_raw_json"):
            continue
        try:
            payload=json.loads(e["source_raw_json"])
            meta=payload["meta"]; params=meta["parameters"]
            if meta["interface"]!=case["fixture_interface"] or any(params.get(k)!=v for k,v in case["fixture_params"].items()):
                continue
            columns=payload["data"].get("columns",[])
            rows=payload["data"]["rows"]
            values={}
            for row in rows:
                if isinstance(row,list) and len(row)==len(columns):row=dict(zip(columns,row))
                v=usable(row)
                if not v or v[0] not in required:continue
                d,value=v
                if d in aggregate and aggregate[d]!=value:
                    return {"value":None,"cited_complete":False,"issues":["conflicting_sample"],"evidence_ids":[]}
                aggregate[d]=value;values[d]=value
            if e.get("id") and values:sources[e["id"]]=values
        except (KeyError,ValueError,TypeError,AttributeError):
            continue
    if not required or set(aggregate)!=required:
        return {"value":None,"cited_complete":False,"issues":["incomplete_sample"],"evidence_ids":[]}
    last=aggregate[max(aggregate)]
    rank=str((Decimal(sum(v<=last for v in aggregate.values()))*100/Decimal(len(aggregate))).quantize(Decimal("0.01")))
    for clause in common.SEP.split(mask_code(answer or "")):
        if not common.has_value(clause,case["derived_percentile"]):continue
        ids=set(CITATION_RE.findall(clause)) & sources.keys()
        cited={d:v for i in ids for d,v in sources[i].items()}
        if cited==aggregate:
            return {"value":rank,"cited_complete":True,"issues":[],"evidence_ids":sorted(ids)}
    return {"value":rank,"cited_complete":False,"issues":["incomplete_or_absent_derived_citation"],"evidence_ids":[]}


def generate_cases():
    source={v["id"]:v for v in load(SOURCE_PATH)}
    # One independently specified synthetic row covers the official "other"
    # page (none of the original 28 distinct endpoints were from this page).
    # Do not modify the historical Gold: this is a new case-specific fixture.
    source["K-OTHER"]={"question":"查询同花顺创月新高技术选股列表中贵州茅台（600519）的前期高点，单位元，附引用。",
                       "want":[{"name":"stock_rank_cxg_ths","params":{"symbol":"创月新高"},
                                "field":"前期高点","value":87.65,"labels":{"股票代码":"600519"}}]}
    definitions={v["name"]:Path(v["doc_file"]).stem for v in json.loads(CATALOG.read_text("utf8"))["interfaces"]}
    def natural(k):
        return re.sub(r"（指定接口 [a-zA-Z0-9_]+）", "", source[k]["question"])
    def skills(wants):
        return sorted({"akshare-stock-" + SKILLS[definitions[w["name"]]] for w in wants})
    rows=[]
    def add(kind, keys, question=None, prior=None):
        want=[w for key in keys for w in source[key]["want"]]
        r={"id":f"K{len(rows)+1:02d}","scenario":kind,
           "question":question or " ".join(natural(k) for k in keys), "want":want,
           "source_case_ids":list(keys),"expected_skills":skills(want)}
        if prior:
            r["prior"]={"id":r["id"]+"-prior","question":natural(prior),
                        "want":source[prior]["want"],"source_case_ids":[prior],
                        "expected_skills":skills(source[prior]["want"])}
        rows.append(r)
    for key in ("D02","D04","D08","D18","D26"):
        add("single",(key,))
    for keys in (("D01","D03"),("D03","D04","D15"),("D04","D18"),
                 ("D01","D04","D18"),("D03","D04","D15","D18")):
        add("company",keys,"研究贵州茅台的下列具体投资信息，逐项核对口径并附对应来源引用。"+" ".join(natural(k) for k in keys))
    for prev,next_,question in (
        ("D03","D04","那同一家公司同一报告期东方财富沪深A股利润表的净利润呢？单位元，附来源引用。"),
        ("D04","D06","再查它2025年底东方财富个股商誉减值明细中的商誉金额，单位元，附来源引用。"),
        ("D01","D18","再看它从2026年11月1日起东方财富机构调研统计中的接待机构数量，单位家，附来源引用。"),
        ("D07","D12","再查该公司2026年11月12日东方财富沪深港通南向个股持股统计的当日收盘价，单位港元，附引用。"),
        ("D19","D14","那同一概念板块的同花顺板块指数2025年3月21日开盘点位呢？单位点，附来源引用。"),
    ):
        add("followup",(next_,),question,prior=prev)
    for keys in (("D07","D12","D18"),("D13","D14","D08"),("D09","D17","D26"),
                 ("D01","D04","D08"),("D24","D17","K-OTHER")):
        add("cross_domain",keys,"逐项核验以下不同市场或领域的数据，给出原值和对应引用，不以不同标的或口径替代。"+" ".join(natural(k) for k in keys))
    assert Counter(r["scenario"] for r in rows)=={"single":5,"company":5,"followup":5,"cross_domain":5}
    return rows


def select_checkout(path):
    root=Path(path).resolve()
    sys.path[:0]=[str(root),str(root/"services/agent-service"),str(root/"services/api-service")]
    return root


def fixture(args):
    # Existing fixture mechanism, including all actual prior-turn needs.
    select_checkout(args.checkout)
    sys.path.insert(0,str(Path(args.checkout).resolve()/"services/investment-data-platform"))
    from agent_eval.dynamic_tools.selector_eval import serve
    args.root.mkdir(parents=True,exist_ok=True)
    fixture_file=args.root/"skill-fixture-cases.jsonl"
    rows=load(args.cases)
    fixtures=rows+[r["prior"] for r in rows if r.get("prior")]
    fixture_file.write_text("".join(json.dumps(r,ensure_ascii=False)+"\n" for r in fixtures),"utf8")
    if any(r.get("fixture_rows") for r in rows):
        import pandas as pd
        import uvicorn
        from app import data
        from app.server import build_app
        from app.data_contract import assess
        data.Cache.get=lambda *a:None
        data.Cache.put=lambda *a:None
        class Provider:
            def prepare(self,entry,params):
                hit=[r for r in rows if r.get("fixture_rows") and r["fixture_interface"]==entry["name"] and r["fixture_params"]==params]
                if len(hit)!=1:raise data.DataError("FIXTURE_SCOPE_MISMATCH","No unique fixed source table")
                cols=[f["name"] for f in entry["response_fields"]]
                frame=pd.DataFrame([{**{k:None for k in cols},**x} for x in hit[0]["fixture_rows"]])
                assess(entry,frame,params)
                return lambda **_:frame.copy(),params,params
        uvicorn.run(build_app(args.root,provider=Provider()),host="127.0.0.1",port=args.port,workers=1,access_log=False)
    else:
        serve(SimpleNamespace(root=args.root,port=args.port,cases=fixture_file))


def load_model_env(path):
    # Do not print, persist or export any credentials; only the actual model
    # settings from the user-authorized project env are read.
    env={}
    for line in Path(path).read_text("utf-8-sig").splitlines():
        key,sep,value=line.strip().partition("=")
        if sep and re.fullmatch(r"LLM_[A-Z_]+",key.strip()):
            env[key.strip()]=value.strip().strip(chr(34)+chr(39))
    if not env.get("LLM_API_KEY") or not env.get("LLM_MODEL") or not env.get("LLM_BASE_URL"):
        raise ValueError("Project .env must contain the actual model credentials and model name")
    return env



def evaluate_business_facts(case,result,rounds,native=False):
    """Same Gold values, labels, params and inline-citation assertions;
    source parts now carry the actual provider identity independently of the
    business tool name. Only matching persisted raw rows can satisfy Gold.
    """
    from packages.citations import CITATION_RE,mask_code
    from agent_eval.dynamic_tools import benchmark as common
    from agent_eval.dynamic_tools.tool_discovery_eval import returned_fact
    from agent_service.tools.akshare.catalog import load_definitions
    definitions={d.name:d for d in load_definitions()}
    pinned={r["name"]:r for r in json.loads(CATALOG.read_text("utf8"))["interfaces"]}
    text=mask_code(result.answer or "")
    executions=result.meta.get("financial_script_runtime",{}).get("executions",[])
    audited={eid for x in executions for r in x.get("reads",[]) if r.get("status")=="ok"
             for eid in r.get("evidence_ids",[])}
    if native:
        valid={r["step"]:r["tool"] for r in result.tool_audits if r.get("status")=="ok"}
        audited={e.get("id") for e in result.evidences
                 if valid.get(e.get("seq"))==e.get("source_tool") and str(e.get("source_tool","")).startswith("mcp__investment_data__")}
    facts=[]
    for w in case["want"]:
        if w["name"] in definitions:
            defaults={k:v["default"] for k,v in definitions[w["name"]].parameters_schema()["properties"].items() if "default" in v}
        else:
            defaults={p["name"]:p["default"] for p in pinned[w["name"]]["parameters"] if p.get("default_known")}
        matches=[]
        for e in result.evidences:
            eid=e.get("id")
            if eid not in audited or e.get("source_interface")!=w["name"]:continue
            try:meta=json.loads(e["source_raw_json"])["meta"];params=meta["parameters"]
            except (KeyError,TypeError,ValueError):continue
            if meta["interface"]!=w["name"] or any((defaults|params).get(k)!=v for k,v in w["params"].items()):continue
            value=returned_fact(e,w)
            if value is not None:matches.append({"evidence_id":eid,"data":value})
        ids={r["evidence_id"] for r in matches}
        cited=any(common.has_value(clause,w["value"]) and bool(set(CITATION_RE.findall(clause))&ids)
                  for clause in common.SEP.split(text))
        facts.append({"name":w["name"],"params":w["params"],"field":w["field"],
                      "data_satisfied":bool(matches),"matched_rows":matches,"initial":False,"offered":False,
                      "successful":bool(matches),"evidence_ids":sorted(ids),"value_correct":common.has_value(text,w["value"]),
                      "cited_with_value":cited})
    return facts

async def run(args):
    root=select_checkout(args.checkout)
    sha=subprocess.check_output(["git","-C",str(root),"rev-parse","HEAD"],text=True).strip()
    os.environ.update(load_model_env(args.model_env))
    os.environ.update(INVESTMENT_DATA_MCP_ENABLED="true",INVESTMENT_DATA_DYNAMIC_TOOLS_ENABLED="false",
        INVESTMENT_DATA_MCP_URL=f"http://127.0.0.1:{args.port}/mcp",INVESTMENT_DATA_MCP_TOKEN="",
        AKTOOLS_MCP_ENABLED="false",WEB_SEARCH_ENABLED="false",OBSERVABILITY_ENABLED="false",
        MEMORY_SERVICE_URL="",SKILL_CONTEXT_ENABLED="true",INVESTMENT_DATA_TOOL_INITIAL_LIMIT="6",
        INVESTMENT_DATA_TOOL_EXTENSION_LIMIT="4",INVESTMENT_DATA_TOOL_MAX_ACTIVE="14",
        INVESTMENT_TOOL_SELECTOR_ENABLED="false",
        INVESTMENT_TOOL_SELECTOR_MODEL="typesafe/jev-latest",INVESTMENT_TOOL_SELECTOR_CANDIDATES="20",
        INVESTMENT_TOOL_SELECTOR_TOP_K="5",INVESTMENT_TOOL_SELECTOR_MIN_SCORE="70",INVESTMENT_TOOL_SELECTOR_TIMEOUT="5",
        INVESTMENT_TOOL_SELECTOR_CATALOG_ENABLED="false" if args.baseline_catalog_mode=="precise" else "true",
        INVESTMENT_TOOL_SELECTOR_CATALOG_MODE=args.baseline_catalog_mode,
        INVESTMENT_TOOL_SELECTOR_CATALOG_TIMEOUT="12",INVESTMENT_TOOL_SELECTOR_CATALOG_FINE_TIMEOUT="8")
    native=args.arm=="native"
    os.environ["INVESTMENT_DATA_NATIVE_MCP_ENABLED"]="true" if native else "false"
    if args.trace_port:
        os.environ.update(OBSERVABILITY_ENABLED="true",OTEL_EXPORTER_OTLP_ENDPOINT=f"http://127.0.0.1:{args.trace_port}",
                          OBSERVABILITY_CAPTURE_INPUT="false",OBSERVABILITY_CAPTURE_OUTPUT="false",
                          OBSERVABILITY_CAPTURE_TOOL_ARGS="false",OBSERVABILITY_CAPTURE_TOOL_RESULTS="false")
    from agent_service.agents.agentscope_runtime import AgentScopeRunner
    from agent_service.agents.chat_context import ChatContext
    from agent_eval.dynamic_tools.selector_eval import evaluate_facts
    import akshare as ak
    search_log=ContextVar("skill_eval_search_log",default=None)
    original_search=ak.search
    def measured_search(q, *a, **kw):
        logs=search_log.get()
        if logs is not None:logs.append(str(q))
        return original_search(q,*a,**kw)
    ak.search=measured_search
    selected=load(args.cases)
    if args.case_id: selected=[r for r in selected if r["id"] in set(args.case_id)]
    if args.limit:selected=selected[:args.limit]
    if not selected:raise ValueError("No cases")
    if args.out.exists():raise ValueError("Do not overwrite previous real-model evidence")
    lock=asyncio.Lock(); semaphore=asyncio.Semaphore(args.jobs)
    async def one_turn(case,conversation,user,history):
        started=time.monotonic();rounds=[];timeline=[];searches=[];results=[]
        tok=search_log.set(searches)
        runner=AgentScopeRunner()
        runner.settings=replace(runner.settings,memory_service_url="",user_profile_enabled=False)
        model=runner._model()
        original=model._call_api
        async def measured(model_name,messages,tools=None,tool_choice=None,**kw):
            rounds.append({"tool_names":[s.get("function",{}).get("name") or s.get("name") for s in tools or []],
                           "serialized_schema_chars":len(json.dumps(tools or [],ensure_ascii=False,separators=(",",":")))})
            return await original(model_name,messages,tools=tools,tool_choice=tool_choice,**kw)
        object.__setattr__(model,"_call_api",measured)
        runner._model=lambda:model
        run=SimpleNamespace(question=case["question"],run_type="chat",conversation_id=conversation,message_id=uuid4(),
                            request_id=uuid4(),run_id=uuid4(),user_id=user,turn=len(history)+1)
        chat=ChatContext(recent_turns=history,history_source="fixture_previous_actual_reply",history_complete=True)
        async def deliver(result):
            results.append(result);return False
        record={"id":case["id"],"run_id":str(run.run_id),"model":runner.settings.llm_model,
                "question":case["question"],"expected_skills":[s.removeprefix("akshare-") for s in case["expected_skills"]],"expected_names":[w["name"] for w in case["want"]],
                "rounds":rounds,"timeline":timeline,"official_searches":searches,
                "target_count":len(case["want"]),"status":"benchmark_error"}
        try:
            async with asyncio.timeout(args.timeout):
                async for event,payload in runner.stream(run,chat=chat,deliver_result=deliver):
                    if event in {"tool_start","tool_end"}:
                        timeline.append({"event":event,"tool":payload.get("tool"),
                                         "tool_call_id":payload.get("tool_call_id"),"status":payload.get("status"),
                                         "round":len(rounds),"ms":round((time.monotonic()-started)*1000)})
            result=results[-1]
            meta=result.meta.get("financial_script_runtime",{})
            costs=meta.get("selector")
            usage=meta.get("provider_token_usage",[])
            main=sum(u["input"]+u["output"] for u in usage) if usage and all(u["status"]=="available" for u in usage) else None
            sel=0
            if native:
                usage=[{"input":u.get("prompt_tokens"),"output":u.get("completion_tokens"),
                        "status":"available" if isinstance(u.get("prompt_tokens"),int) and u.get("prompt_tokens")>0 and isinstance(u.get("completion_tokens"),int) else "unavailable"}
                       for u in result.llm_audits]
                main=sum(u["input"]+u["output"] for u in usage) if usage and all(u["status"]=="available" for u in usage) else None
            facts=evaluate_business_facts(case,result,rounds,native=native)
            expected_scripts=case.get("expected_scripts",sorted(set(EXPECTED_SCRIPTS.get(w["name"],"unknown") for w in case["want"])))
            expected_scripts=[{"exchange_rates_connect_rates":"exchange_rate"}.get(name,name) for name in expected_scripts]
            actual_scripts={ev["script"] for ev in meta.get("executions",[]) if ev.get("script")}
            if native:
                from agent_service.tools.financial_scripts.contracts import scripts
                by_route={(s.endpoint,s.view):s.name for group in scripts().values() for s in group.values()}
                for a in result.tool_audits:
                    tool=a.get("tool","")
                    if tool.startswith("mcp__investment_data__") and a.get("status")=="ok":
                        v=(a.get("args") or {}).get("request") or {}
                        if (name:=by_route.get((tool.removeprefix("mcp__investment_data__"),v.get("view")))):actual_scripts.add(name)
            selected=expected_scripts and set(expected_scripts)<=actual_scripts
            no_finance=not expected_scripts and not meta.get("activations",[]) and not actual_scripts
            if native and case.get("no_finance"):
                no_finance=no_finance and not any(a.get("tool","").startswith("mcp__investment_data__") for a in result.tool_audits)
            strict=bool(facts) and all(f["data_satisfied"] and f["value_correct"] and f["cited_with_value"] for f in facts)
            if case.get("no_finance"):strict=no_finance and result.status=="done"
            derived=None;derived_diagnostic=None;legacy_percentile_strict=None
            if "derived_percentile" in case:
                # Keep the earlier reference-only predicate separately for
                # historical comparisons. It incorrectly rejected valid
                # non-first citations and could accept a last-day-only source.
                from packages.citations import CITATION_RE,mask_code
                from agent_eval.dynamic_tools import benchmark as common
                ids={f["evidence_ids"][0] for f in facts if f["evidence_ids"]}
                old_cited=any(common.has_value(clause,case["derived_percentile"]) and set(CITATION_RE.findall(clause))&ids
                          for clause in common.SEP.split(mask_code(result.answer or "")))
                derived_diagnostic=percentile_reference_diagnostic(case,result.evidences,result.answer)
                derived=derived_diagnostic["value"]
                legacy_percentile_strict=bool(strict and derived==str(case["derived_percentile"]) and selected and old_cited)
                strict=bool(strict and derived==str(case["derived_percentile"]) and selected and derived_diagnostic["cited_complete"])
            record.update(status=result.status,answer=result.answer,facts=facts,expected_scripts=expected_scripts,
                          actual_scripts=sorted(actual_scripts),script_selection=bool(selected or no_finance),
                          independently_derived=derived,derived_diagnostic=derived_diagnostic,legacy_percentile_strict=legacy_percentile_strict,
                          strict=strict,
                          old_strict=bool(facts) and all(f["value_correct"] and f["cited_with_value"] for f in facts),
                          evidence=result.evidences,tool_audits=result.tool_audits,
                          discovery_events=[],skill_audit={"activated_skills":meta.get("activated_skills",[])},script_runtime=meta,
                          stage_payload_rounds=meta.get("model_requests",[]),

                          selector=costs,selector_calls=0,
                          selector_tokens=sel,main_tokens=main,total_tokens=None if main is None or sel is None else main+sel,
                          real_usage=usage,selector_ms=0)
        except Exception as err:
            record.update(error_type=type(err).__name__,strict=False,old_strict=False)
        finally:
            search_log.reset(tok)
        record["elapsed_ms"]=round((time.monotonic()-started)*1000)
        return record
    async def one(case):
        async with semaphore:
            conv,user=uuid4(),uuid4();history=[];prior=None
            if case.get("prior"):
                prior=await one_turn(case["prior"],conv,user,history)
                if prior.get("status")=="done" and prior.get("answer"):
                    history=[{"turn":1,"question":case["prior"]["question"],"answer":prior["answer"]}]
            # Include prior failures rather than fabricating an answer for context.
            if case.get("prior") and not history:
                row={"id":case["id"],"status":"prior_run_failed","target_count":len(case["want"]),"strict":False,
                     "old_strict":False,"expected_names":[w["name"] for w in case["want"]],
                     "expected_skills":case["expected_skills"]}
            else:
                row=await one_turn(case,conv,user,history)
            row.update(scenario=case["scenario"],arm=args.arm,commit=sha,prior=prior)
            async with lock:
                with args.out.open("a",encoding="utf8") as f:f.write(json.dumps(row,ensure_ascii=False,default=str)+"\n")
                print(row["id"],row["status"],"strict",row.get("strict"),flush=True)
    try:
        await asyncio.gather(*(one(c) for c in selected))
    finally:
        ak.search=original_search
        if args.trace_port:
            from opentelemetry import trace
            p=trace.get_tracer_provider()
            if hasattr(p,"force_flush"): p.force_flush()


def summarize_rows(rows):
    facts=[f for r in rows for f in r.get("facts",[])]
    denom=sum(r["target_count"] for r in rows)
    exp=sum(len(r.get("expected_skills",[])) for r in rows)
    actual=[set(r.get("skill_audit",{}).get("activated_skills",[]) if r.get("skill_audit") else []) for r in rows]
    hit=sum(len(a.intersection(r.get("expected_skills",[]))) for a,r in zip(actual,rows))
    discovered=[n for r in rows for event in r.get("discovery_events",[]) for n in event.get("added",[])]
    discovery_targets=sum(len(set(r.get("expected_names",[])).intersection(
        {n for event in r.get("discovery_events",[]) for n in event.get("added",[])})) for r in rows)
    duplicate_searches=sum(len(r.get("official_searches",[]))-len(set(r.get("official_searches",[]))) for r in rows)
    def avg(key):
        v=[r[key] for r in rows if isinstance(r.get(key),(float,int))]
        return {"observed":len(v),"mean":statistics.mean(v) if v else None}
    times=sorted(r["elapsed_ms"] for r in rows if isinstance(r.get("elapsed_ms"),(float,int)))
    all_work=[x for r in rows for x in [r,r.get("prior")] if x]
    measured_work=[x["total_tokens"] for x in all_work if x.get("total_tokens") is not None]
    return {"cases":len(rows),"completed":sum(r.get("status")=="done" for r in rows),
            "strict":sum(bool(r.get("strict")) for r in rows),"old_strict":sum(bool(r.get("old_strict")) for r in rows),
            "target_facts":denom,"target_data_satisfied":sum(f["data_satisfied"] for f in facts),
            "evidence_with_value_cited":sum(f["cited_with_value"] for f in facts),
            "target_registered":discovery_targets,"target_offered":sum(f["offered"] for f in facts),
            "script_selection_pass":sum(bool(r.get("script_selection")) for r in rows),"script_calls":sum(len(r.get("script_runtime",{}).get("executions",[])) for r in rows),
            "registered_count":len(discovered),"duplicate_registrations":sum(
                len(ns)-len(set(ns)) for r in rows for ns in [[n for e in r.get("discovery_events",[]) for n in e.get("added",[])]]),
            "official_search_calls":sum(len(r.get("official_searches",[])) for r in rows),"duplicate_searches":duplicate_searches,
            "skill_precision":([hit,sum(map(len,actual))] if rows[0]["arm"]=="scripts" else None),
            "skill_recall":([hit,exp] if rows[0]["arm"]=="scripts" else None),
            "main_rounds":sum(len(r.get("rounds",[])) for r in rows),
            "main_tokens":avg("main_tokens"),"selector_tokens":avg("selector_tokens"),
            "total_tokens":avg("total_tokens"),"selector_ms":avg("selector_ms"),
            "p50_ms":statistics.median(times) if times else None,
            "p95_ms":times[math.ceil(.95*len(times))-1] if times else None,
            "workflows_including_prior":{"actual_runs":len(all_work),"usage_available":len(measured_work),
                "total_observed_tokens":sum(measured_work) if measured_work else None},
            "failed_ids":[r["id"] for r in rows if not r.get("strict")]}


def summarize(args):
    all_rows=[load(p) for p in args.files]
    result={rows[0]["arm"]:{"overall":summarize_rows(rows),"scenarios":{
        s:summarize_rows([r for r in rows if r["scenario"]==s]) for s in sorted({r["scenario"] for r in rows})}}
        for rows in all_rows if rows}
    if len(all_rows)==2:
        a={r["id"]:r for r in all_rows[0]};b={r["id"]:r for r in all_rows[1]}
        comparable=[k for k in a.keys()&b.keys() if a[k].get("total_tokens") is not None and b[k].get("total_tokens") is not None]
        result["paired_usage"]={"complete_pairs":len(comparable),
            "first_mean":statistics.mean(a[k]["total_tokens"] for k in comparable) if comparable else None,
            "second_mean":statistics.mean(b[k]["total_tokens"] for k in comparable) if comparable else None}
    text=json.dumps(result,ensure_ascii=False,indent=2)
    if args.out:
        if args.out.exists():raise ValueError("Do not overwrite evaluation report")
        args.out.write_text(text+"\n","utf8")
    print(text)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    sub=p.add_subparsers(dest="command",required=True)
    m=sub.add_parser("matrix");m.set_defaults(fn=lambda a:CASE_PATH.write_text("".join(json.dumps(r,ensure_ascii=False)+"\n" for r in generate_cases()),"utf8"))
    f=sub.add_parser("fixture");f.add_argument("--checkout",type=Path,default=HERE)
    f.add_argument("--root",type=Path,required=True); f.add_argument("--port",type=int,default=19108)
    f.add_argument("--cases",type=Path,default=CASE_PATH);f.set_defaults(fn=fixture)
    r=sub.add_parser("run");r.add_argument("--checkout",type=Path,required=True);r.add_argument("--arm",choices=("scripts","native"),default="scripts")
    r.add_argument("--model-env",type=Path,required=True);r.add_argument("--out",type=Path,required=True)
    r.add_argument("--port",type=int,default=19108);r.add_argument("--trace-port",type=int,default=0)
    r.add_argument("--cases",type=Path,default=CASE_PATH);r.add_argument("--jobs",type=int,default=2)
    r.add_argument("--timeout",type=float,default=150);r.add_argument("--limit",type=int,default=0);r.add_argument("--case-id",action="append")
    r.add_argument("--baseline-catalog-mode",choices=("precise","research","all"),default="research");r.set_defaults(fn=lambda a:asyncio.run(run(a)))
    s=sub.add_parser("summarize");s.add_argument("files",type=Path,nargs="+");s.add_argument("--out",type=Path);s.set_defaults(fn=summarize)
    args=p.parse_args();args.fn(args)


if __name__=="__main__":
    main()
