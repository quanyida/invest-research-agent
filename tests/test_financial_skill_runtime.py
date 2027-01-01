import json
import asyncio,hashlib,sys
from copy import deepcopy
from pathlib import Path
from dataclasses import replace
from types import SimpleNamespace
import pytest
from agentscope.message import TextBlock
from agentscope.model import ChatResponse
from agentscope.mcp import MCPClient
from mcp.types import Tool,ToolAnnotations,TextContent
from agent_service.agents.agentscope_runtime import AgentScopeRunner
from agent_service.tools.financial_scripts.runtime import scripts,SKILL_NAMES,TOOL,HIDDEN
from agent_service.tools.loader import ToolLoader
from tests.test_dynamic_akshare_runtime import Script,call
from tests.test_investment_data_mcp import ctx_for,TOOL_PARAMETERS,envelope
from tests.test_otel_tracing import captured,new_run

# Actual platform business implementation at the native MCP boundary;
# only the raw provider data is fixed.
# The standalone data platform and Trace Viewer both have an "app" package.
# Load the platform under a test-only namespace, never replace sys.modules["app"].
import importlib.util
PLATFORM=Path(__file__).resolve().parents[1]/"services/investment-data-platform/app"
_package=importlib.util.spec_from_file_location("_business_test_platform",PLATFORM/"__init__.py",submodule_search_locations=[str(PLATFORM)])
_module=importlib.util.module_from_spec(_package)
sys.modules["_business_test_platform"]=_module
_package.loader.exec_module(_module)
from _business_test_platform.business.contracts import FAMILIES,ROUTES
from _business_test_platform.business.query import execute as execute_business
from _business_test_platform.data import DataError

@pytest.fixture
def script_bridge(monkeypatch):
    monkeypatch.setenv("INVESTMENT_DATA_MCP_ENABLED","true")
    monkeypatch.setenv("INVESTMENT_DATA_MCP_URL","http://127.0.0.1:8093/mcp")
    monkeypatch.setenv("INVESTMENT_DATA_DYNAMIC_TOOLS_ENABLED","true")
    monkeypatch.setenv("AKTOOLS_MCP_ENABLED","false")
    monkeypatch.setenv("WEB_SEARCH_ENABLED","false")
    import akshare as ak
    def forbidden(*a,**kw):raise AssertionError("runtime AKShare discovery prohibited")
    monkeypatch.setattr(ak,"search",forbidden)
    calls=[]
    class FixtureRows(dict):pass
    datasets=FixtureRows();datasets.business_calls=[]
    cache={}
    class SnapshotData:
        def snapshot(self,interface,params,cache_mode):
            key=(interface,json.dumps(params,sort_keys=True))
            if cache_mode=="normal" and key in cache:
                body=deepcopy(cache[key]);body["meta"]["cache"]["hit"]=True;return body
            arguments={"name":interface,"params":params,"offset":0,"max_rows":100000,"cache_mode":cache_mode}
            calls.append(arguments)
            raw=datasets.get(interface)
            if raw is None:raise DataError("UPSTREAM_FAILURE","fixture failure")
            rows=raw if isinstance(raw,list) else raw(arguments)
            if rows is None:raise DataError("UPSTREAM_FAILURE","fixture failure")
            body=envelope({"type":"table","columns":list(rows[0]) if rows else [],"rows":deepcopy(rows)},interface=interface,status="valid" if rows else "empty")
            body["meta"]["parameters"]=params
            body["meta"]["cache"]["ttl_seconds"]=1800
            body["meta"]["snapshot_id"]=hashlib.sha256(json.dumps([interface,params,rows,len(calls)],ensure_ascii=False,sort_keys=True).encode()).hexdigest()
            if rows and not body["quality"]["warnings"]:cache[key]=deepcopy(body)
            return body
    data=SnapshotData()
    class Client:
        async def __aenter__(self):return self
        async def __aexit__(self,*args):pass
        async def list_tools(self,**kw):
            return SimpleNamespace(tools=[Tool(name=n,description=n,inputSchema={"type":"object","properties":{p:{} for p in props}},
                annotations=ToolAnnotations(readOnlyHint=True)) for n,props in TOOL_PARAMETERS.items()])
        async def call_tool(self,name,*,arguments,**kw):
            assert name in FAMILIES
            datasets.business_calls.append((name,deepcopy(arguments)))
            request=dict(arguments["request"]);view=request.pop("view")
            try:
                body=await asyncio.to_thread(execute_business,data,name,FAMILIES[name][view].spec,request,
                    offset=arguments.get("offset",0),limit=arguments.get("limit",24),refresh=arguments.get("refresh",False))
            except DataError as exc:
                return SimpleNamespace(content=[TextContent(type="text",text=exc.code)],structured_content=None,is_error=True)
            return SimpleNamespace(content=[TextContent(type="text",text=json.dumps(body,ensure_ascii=False))],structured_content=None,is_error=False)
    monkeypatch.setattr(MCPClient,"_create_sdk_client",lambda _:Client())
    return calls,datasets

async def execute(actions,question="研究",answer="完成"):
    runner=AgentScopeRunner();runner.settings=replace(runner.settings,memory_service_url="",user_profile_enabled=False)
    class Model(Script):
        async def __call__(self,messages,tools=None,**kw):
            self.wire_names.append({t["function"]["name"] for t in tools or []})
            self.outputs=[str(b.output) for m in messages for b in m.get_content_blocks("tool_result")]
            action=next(self.actions)
            if action:
                calls=action if isinstance(action,list) else [action]
                assert all(name in self.wire_names[-1] for name,_ in calls)
                return ChatResponse(content=[call(n,a) for n,a in calls],is_last=True)
            return ChatResponse(content=[TextBlock(text=answer)],is_last=True)
    model=Model(actions);runner._model=lambda:model
    run=new_run();run.question=question
    results=[]
    async def deliver(r):results.append(r);return True
    chat=SimpleNamespace(scope_messages=lambda:[],history_source="test",history_complete=True,history_pages=0,recent_turns=[])
    async for _ in runner.stream(run,chat=chat,deliver_result=deliver):pass
    assert len(results)==1
    return results[0],model

def req(skill,script,params):return (TOOL,{"requests":[{"skill":skill,"script":script,"params":params}]})

def test_deployment_contracts_no_392_wrapper():
    from agent_service.tools.akshare.official import official_registry
    configured=scripts();assert set(configured)==set(SKILL_NAMES) and len(configured)==9
    assert sum(len(x) for x in configured.values())==93
    endpoints={spec.endpoint for ss in configured.values() for spec in ss.values()}
    assert endpoints==set(FAMILIES) and len(endpoints)==31
    names={n for r in ROUTES for n in r.spec.interfaces}
    # The legacy AKShare Search registry deliberately excludes six raw
    # signatures. The consolidated contract binds each using the pinned
    # provider and validates the real callable signature in 312 new tests.
    assert names-set(official_registry()[0])=={
        "stock_individual_spot_xq","stock_individual_basic_info_xq",
        "stock_individual_basic_info_us_xq","stock_individual_basic_info_hk_xq",
        "stock_dzjy_mrmx","stock_dzjy_mrtj"}

@pytest.mark.asyncio
async def test_native_skill_to_governed_script_and_no_dynamic_tools(script_bridge,captured):
    calls,rows=script_bridge;rows["stock_value_em"]=[{"数据日期":"2026-12-25","PE(TTM)":25.5,"市净率":3.1}]
    q=req("stock-valuation","current_valuation",{"symbol":"600519","measures":["PE_TTM","PB"]})
    result,model=await execute([("Skill",{"skill":"stock-valuation"}),q,None],answer="PE 25.5 倍 [E1-1]；PB 3.1 倍 [E1-1]。")
    assert result.status=="done" and len(calls)==1
    assert all(TOOL in x and not HIDDEN.intersection(x) and "discover_financial_tools" not in x and not any(n.startswith("stock_") for n in x) for x in model.wire_names)
    assert all(x==model.wire_names[0] for x in model.wire_names)
    meta=result.meta["financial_script_runtime"]
    assert meta["activated_skills"]==["stock-valuation"] and meta["dynamic_registrations"]==0
    assert meta["executions"][0]["script"]=="current_valuation"
    assert result.evidences[0]["source_interface"]=="stock_value_em"
    assert meta["executions"][0]["evidence_ids"]==["E1-1"]
    assert result.usage["selector_calls"]==0
    assert "[E1-1]" in result.answer
    assert any("25.5" in x and "3.1" in x for x in model.outputs)
    spans=captured.get_finished_spans()
    by_name={s.attributes.get("gen_ai.operation.name"):s for s in spans}
    assert {"financial_script","financial_script_data"}<=set(by_name)
    assert by_name["financial_script_data"].parent.span_id==by_name["financial_script"].context.span_id

@pytest.mark.asyncio
async def test_explicit_skill_activation_and_wrong_script_params(script_bridge):
    calls,_=script_bridge
    result,_=await execute([req("stock-valuation","current_valuation",{"symbol":"600519"}),
                    ("Skill",{"skill":"stock-valuation"}),req("stock-valuation","../../bad",{"symbol":"600519"}),
                    req("stock-valuation","current_valuation",{"symbol":"600519","extra":"arbitrary"}),None])
    assert not calls
    assert result.meta["financial_script_runtime"]["executions"][0]["status"]=="failed"

@pytest.mark.asyncio
async def test_same_round_activation_and_script_serial(script_bridge):
    calls,rows=script_bridge;rows["stock_zh_a_hist_em"]=[{"日期":"2024-06-03","股票代码":"600519","收盘":123.4}]
    result,_=await execute([[("Skill",{"skill":"stock-quote"}),req("stock-quote","historical_quote",{"symbol":"600519","start_date":"20240603","fields":["收盘"]})],None],answer="收盘 123.4 元 [E1-1]。")
    assert len(calls)==1 and result.evidences
    assert result.meta["financial_script_runtime"]["executions"][0]["status"]=="ok"

@pytest.mark.asyncio
async def test_pagination_filters_and_source_conflict(script_bridge):
    calls,rows=script_bridge
    rows["stock_lrb_em"]=[{"股票代码":f"{i:06}","净利润":1} for i in range(500)]+[{"股票代码":"600519","净利润":999}]
    result,model=await execute([("Skill",{"skill":"stock-financial"}),req("stock-financial","period_statement",{"symbol":"600519","date":"20240331","statement":"income","fields":["净利润"]}),None],answer="净利润 999 元 [E1-1]。")
    assert len(calls)==1
    assert "[E1-1]" in result.answer
    assert any('"净利润": 999' in x and "E1-1" in x for x in model.outputs)
    assert result.meta["financial_script_runtime"]["executions"][0]["evidence_ids"]==["E1-1"]
    evidence=json.loads(result.evidences[0]["source_raw_json"])
    assert evidence["data"]["source_row_indices"]==[500] and len(evidence["data"]["rows"])==1

@pytest.mark.asyncio
async def test_historical_valuation_and_percentile(script_bridge):
    calls,rows=script_bridge
    rows["stock_value_em"]=[{"数据日期":"2024-06-03","PE(TTM)":10},{"数据日期":"2024-06-04","PE(TTM)":30},{"数据日期":"2024-06-05","PE(TTM)":20}]
    result,model=await execute([("Skill",{"skill":"stock-valuation"}),req("stock-valuation","historical_valuation",{"symbol":"600519","start_date":"20240603","measures":["PE_TTM"]}),
        req("stock-valuation","valuation_percentile",{"symbol":"600519","start_date":"20240603","end_date":"20240605","measures":["PE_TTM"]}),None],answer="历史PE 10 倍 [E1-1]；分位66.67%。")
    assert len(calls)==1
    assert result.meta["financial_script_runtime"]["executions"][1]["reads"][0]["cache_hit"] is True
    assert any("66.67" in x and "not a Calculation Receipt" in x for x in model.outputs)

@pytest.mark.asyncio
async def test_no_financial_need_no_read(script_bridge):
    calls,_=script_bridge
    result,_=await execute([None],question="你好",answer="你好")
    assert not calls and result.meta["financial_script_runtime"]["executions"]==[]


@pytest.mark.asyncio
@pytest.mark.parametrize("skill,name,params,endpoint,raw",[
    ("stock-quote","historical_quote",{"symbol":"600519","start_date":"20240603"},"stock_zh_a_hist_em",{"日期":"2024-06-03","股票代码":"600519","收盘":42}),
    ("stock-financial","company_statement",{"symbol":"600519","statement":"income"},"stock_profit_sheet_by_report_em",{"REPORT_DATE":"2024-03-31","NET_PROFIT":42}),
    ("stock-financial","company_statement",{"symbol":"600519","statement":"cash_flow"},"stock_cash_flow_sheet_by_report_em",{"REPORT_DATE":"2024-03-31","NETCASH_OPERATE":42}),
    ("stock-valuation","historical_valuation",{"symbol":"00700","market":"HK","source":"eniu","start_date":"20240603","measures":["PE"]},"stock_hk_indicator_eniu",{"date":"2024-06-03","pe":42}),
    ("stock-flow","individual_flow",{"symbol":"600519","start_date":"20240603"},"stock_fund_flow_individual_hist_em",{"日期":"2024-06-03","主力净流入-净额":42}),
    ("stock-holder","shareholder_count",{"symbol":"600519","date":"20240331"},"stock_zh_a_gdhs",{"代码":"600519","股东户数-本次":42}),
    ("stock-board","industry_quote",{"industry":"酿酒","fields":["公司家数"]},"stock_sector_spot",{"板块":"酿酒","公司家数":42}),
    ("stock-research","institution_research",{"symbol":"600519","start_date":"20261101"},"stock_jgdy_tj_em",{"代码":"600519","接待机构数量":42}),
    ("stock-issuance","ipo_return",{"symbol":"688123","fields":["发行价"]},"stock_dxsyl_em",{"股票代码":"688123","发行价":42}),
    ("stock-other","technical_breakout",{"symbol":"600519","fields":["前期高点"]},"stock_rank_cxg_ths",{"股票代码":"600519","前期高点":42}),
])
async def test_fixed_business_routes_preserve_raw_data(script_bridge,skill,name,params,endpoint,raw):
    calls,rows=script_bridge;rows[endpoint]=[raw]
    result,model=await execute([("Skill",{"skill":skill}),req(skill,name,params),None],answer="原值42 [E1-1]。")
    assert len(calls)==1 and calls[0]["name"]==endpoint
    assert result.evidences and result.evidences[0]["source_interface"]==endpoint
    assert result.meta["financial_script_runtime"]["executions"][0]["evidence_ids"]==["E1-1"]
    assert any("42" in x and "E1-1" in x for x in model.outputs)


def test_wrong_market():
    from _business_test_platform.business.common import ticker
    for raw in ("SH000001","SZ600519"):
        with pytest.raises(ValueError):ticker(raw)


@pytest.mark.asyncio
async def test_mismatched_subject_is_not_projected(script_bridge):
    calls,rows=script_bridge;rows["stock_lrb_em"]=[{"股票代码":"000001","净利润":999}]
    result,model=await execute([("Skill",{"skill":"stock-financial"}),req("stock-financial","period_statement",{"symbol":"600519","date":"20240331","statement":"income","fields":["净利润"]}),None])
    assert len(calls)==1
    assert result.meta["financial_script_runtime"]["executions"][0]["status"]=="no_match"
    assert all('"净利润": 999' not in x and '\\"净利润\\": 999' not in x for x in model.outputs)
    assert any('"records": []' in x or '\\"records\\": []' in x for x in model.outputs)

@pytest.mark.asyncio
async def test_run_snapshot_reuses_original_evidence_across_projections(script_bridge):
    calls,rows=script_bridge
    rows["stock_lrb_em"]=[{"股票代码":"600519","净利润":25,"营业总收入":100}]
    q={"symbol":"600519","date":"20240331","statement":"income"}
    result,model=await execute([("Skill",{"skill":"stock-financial"}),
        req("stock-financial","period_statement",{**q,"fields":["净利润"]}),
        req("stock-financial","period_statement",{**q,"fields":["营业总收入"]}),None])
    x,y=result.meta["financial_script_runtime"]["executions"]
    assert len(calls)==1 and x["evidence_ids"]==["E1-1"] and y["evidence_ids"]==["E1-2"]
    assert x["reads"][0]["upstream_executed"] and y["reads"][0]["cache_hit"]
    assert len(result.evidences)==2 and result.evidences[0]["source_id"]==result.evidences[1]["source_id"]
    assert len(rows.business_calls)==2

@pytest.mark.asyncio
async def test_explicit_refresh_replaces_snapshot_and_realtime_is_run_snapshot(script_bridge):
    calls,rows=script_bridge
    revisions=[42,43]
    rows["stock_zh_a_hist_em"]=lambda args:[{"日期":"2024-06-03","股票代码":"600519","收盘":revisions.pop(0)}]
    rows["stock_bid_ask_em"]=[{"item":"sell_1","value":42}]
    q=req("stock-quote","historical_quote",{"symbol":"600519","start_date":"20240603"})
    refresh=(TOOL,{"requests":[{**q[1]["requests"][0],"refresh":True}]})
    live=req("stock-quote","order_book",{"symbol":"600519"})
    result,_=await execute([("Skill",{"skill":"stock-quote"}),q,refresh,q,live,live,None],question="最新数据")
    assert [x["name"] for x in calls]==["stock_zh_a_hist_em","stock_zh_a_hist_em","stock_bid_ask_em"]
    assert [x["cache_mode"] for x in calls]==["normal","refresh","normal"]
    ex=result.meta["financial_script_runtime"]["executions"]
    assert ex[0]["evidence_ids"]!=ex[1]["evidence_ids"]==ex[2]["evidence_ids"]
    assert ex[3]["evidence_ids"]==ex[4]["evidence_ids"]
    assert [e["reads"][0]["reused"] for e in ex]==[False,False,True,False,True]
    assert not revisions

@pytest.mark.asyncio
async def test_percentile_rejects_missing_requested_history_boundary(script_bridge):
    calls,rows=script_bridge
    rows["stock_value_em"]=[{"数据日期":"2024-06-03","PE(TTM)":10},{"数据日期":"2024-06-05","PE(TTM)":20}]
    result,model=await execute([("Skill",{"skill":"stock-valuation"}),
        req("stock-valuation","valuation_percentile",{"symbol":"600519","start_date":"20230101","end_date":"20240605"}),None])
    assert len(calls)==1
    assert result.meta["financial_script_runtime"]["executions"][0]["status"]=="insufficient"
    assert any("historical_coverage_boundary_unproven" in x for x in model.outputs)

@pytest.mark.asyncio
async def test_latest_company_statement_cross_period_snapshot_keeps_evidence(script_bridge,captured):
    # Real trace asked for 最新/最近半年 but each company_statement provider
    # query only has symbol. Different projections must use the same raw page.
    calls,rows=script_bridge
    rows["stock_profit_sheet_by_report_em"]=[
        {"REPORT_DATE":"2026-09-30","SECURITY_CODE":"001270","TOTAL_OPERATE_INCOME":314851791.26},
        {"REPORT_DATE":"2026-06-30","SECURITY_CODE":"001270","TOTAL_OPERATE_INCOME":215967262.08},
        {"REPORT_DATE":"2025-09-30","SECURITY_CODE":"001270","TOTAL_OPERATE_INCOME":306100000},
    ]
    q=lambda d:req("stock-financial","company_statement",{"symbol":"001270","statement":"income","start_date":d,"fields":["TOTAL_OPERATE_INCOME"]})
    result,model=await execute([("Skill",{"skill":"stock-financial"}),q("20260930"),q("20260630"),q("20250930"),None],
        question="综合铖昌科技最新或者最近半年的财报，并比较上年同期")
    assert len(calls)==1 and calls[0]["params"]=={"symbol":"SZ001270"}
    ex=result.meta["financial_script_runtime"]["executions"]
    assert [e["evidence_ids"] for e in ex]==[["E1-1"],["E1-2"],["E1-3"]]
    assert [e["reads"][0]["cache_hit"] for e in ex]==[False,True,True]
    assert all(e["status"]=="ok" for e in ex) and len(result.evidences)==3
    assert len({e["source_id"] for e in result.evidences})==1
    assert any("314851791.26" in x for x in model.outputs)
    assert any("215967262.08" in x for x in model.outputs)
    assert any("306100000" in x for x in model.outputs)
    traces=[s for s in captured.get_finished_spans() if s.attributes.get("gen_ai.operation.name")=="financial_script_data"]
    assert len(traces)==3 and len(rows.business_calls)==3


@pytest.mark.asyncio
async def test_current_valuation_and_percentile_share_all_pages_no_terminal_empty(script_bridge):
    # Reproduce the trace's exact 500+500+113 row boundaries. The actual
    # platform sets truncated=True even on the last nonzero-offset page.
    from datetime import date,timedelta
    calls,rows=script_bridge
    start=date(2023,1,1)
    days=[start+timedelta(days=i) for i in range(1113)]
    rows["stock_value_em"]=[{"数据日期":str(d),"PE(TTM)":i+1,"市净率":i+2} for i,d in enumerate(days)]
    base={"symbol":"001270","measures":["PE_TTM","PB"]}
    result,model=await execute([("Skill",{"skill":"stock-valuation"}),
        req("stock-valuation","current_valuation",base),
        req("stock-valuation","valuation_percentile",{**base,"start_date":days[0].strftime("%Y%m%d"),"end_date":days[-1].strftime("%Y%m%d")}),None],
        question="最新估值以及历史PE/PB分位")
    assert [x["offset"] for x in calls]==[0] and len(rows.business_calls)==2
    ex=result.meta["financial_script_runtime"]["executions"]
    assert [e["status"] for e in ex]==["ok","ok"]
    assert ex[0]["evidence_ids"]==["E1-1"] and ex[1]["evidence_ids"]==["E1-2"]
    assert len(result.evidences)==2
    assert len(json.loads(result.evidences[0]["source_raw_json"])["data"]["rows"])==1
    assert len(json.loads(result.evidences[1]["source_raw_json"])["data"]["rows"])==1113
    assert all(rd["cache_hit"] for rd in ex[1]["reads"])
    assert any('"sample_size": 1113' in x or '\\"sample_size\\": 1113' in x for x in model.outputs)


@pytest.mark.asyncio
async def test_failed_and_empty_snapshot_retry_until_valid(script_bridge):
    calls,rows=script_bridge
    sequence=[None,[],[{"REPORT_DATE":"2026-09-30","SECURITY_CODE":"001270","TOTAL_OPERATE_INCOME":123}]]
    rows["stock_profit_sheet_by_report_em"]=lambda args:sequence.pop(0)
    q=req("stock-financial","company_statement",{"symbol":"001270","statement":"income","start_date":"20260930"})
    result,_=await execute([("Skill",{"skill":"stock-financial"}),q,q,q,q,None],question="最新报告")
    ex=result.meta["financial_script_runtime"]["executions"]
    assert len(calls)==3 and not sequence
    assert [e["status"] for e in ex]==["failed","no_match","ok","ok"]
    assert not any(e["reads"][0]["reused"] for e in ex[:3])
    assert ex[3]["reads"][0]["reused"] and ex[2]["evidence_ids"]==ex[3]["evidence_ids"]


@pytest.mark.asyncio
async def test_snapshot_no_eviction_and_no_cross_run_reuse(script_bridge):
    calls,rows=script_bridge
    rows["stock_profit_sheet_by_report_em"]=lambda args:[{"REPORT_DATE":"2024-03-31","SECURITY_CODE":args["params"]["symbol"][2:],"TOTAL_OPERATE_INCOME":42}]
    params=lambda i:{"skill":"stock-financial","script":"company_statement","params":{"symbol":str(600000+i),"statement":"income","start_date":"20240331","fields":["TOTAL_OPERATE_INCOME"]}}
    first=[params(i) for i in range(8)]
    second=[params(i) for i in range(8,16)]
    result,_=await execute([("Skill",{"skill":"stock-financial"}),(TOOL,{"requests":first}),
        (TOOL,{"requests":second}),(TOOL,{"requests":[params(16)]}),
        (TOOL,{"requests":[params(0)]}),None])
    ex=result.meta["financial_script_runtime"]["executions"]
    assert len(ex)==18 and len(calls)==17
    assert ex[-1]["reads"][0]["reused"] and ex[-1]["evidence_ids"]==ex[0]["evidence_ids"]
    assert len({json.dumps(x["params"],sort_keys=True) for x in calls})==17
    next_run,_=await execute([("Skill",{"skill":"stock-financial"}),(TOOL,{"requests":[params(0)]}),None])
    assert len(calls)==17 and len(rows.business_calls)==18
    assert not next_run.meta["financial_script_runtime"]["executions"][0]["reads"][0]["reused"]

@pytest.mark.asyncio
async def test_refresh_replaces_all_pages_for_same_provider_query(script_bridge):
    from datetime import date,timedelta
    calls,rows=script_bridge
    start=date(2024,1,1)
    days=[start+timedelta(days=i) for i in range(501)]
    revision=0
    def source(args):
        nonlocal revision
        if args["cache_mode"]=="refresh":revision+=1
        return [{"数据日期":str(d),"PE(TTM)":i+1+revision} for i,d in enumerate(days)]
    rows["stock_value_em"]=source
    q=req("stock-valuation","current_valuation",{"symbol":"001270","measures":["PE_TTM"]})
    refreshed=(TOOL,{"requests":[{**q[1]["requests"][0],"refresh":True}]})
    percentile=req("stock-valuation","valuation_percentile",{"symbol":"001270","measures":["PE_TTM"],"start_date":days[0].strftime("%Y%m%d"),"end_date":days[-1].strftime("%Y%m%d")})
    result,_=await execute([("Skill",{"skill":"stock-valuation"}),q,refreshed,percentile,None],question="最新估值")
    assert [(c["offset"],c["cache_mode"]) for c in calls]==[(0,"normal"),(0,"refresh")]
    x,y,z=result.meta["financial_script_runtime"]["executions"]
    assert x["evidence_ids"]!=y["evidence_ids"]!=z["evidence_ids"]
    assert len(y["evidence_ids"])==1 and all(rd["cache_hit"] for rd in z["reads"])
    assert y["reads"][0]["snapshot_id"]==z["reads"][0]["snapshot_id"]


@pytest.mark.asyncio
async def test_unverified_snapshot_is_not_cached(script_bridge,monkeypatch):
    calls,rows=script_bridge
    rows["stock_profit_sheet_by_report_em"]=[{"REPORT_DATE":"2026-09-30","SECURITY_CODE":"001270","TOTAL_OPERATE_INCOME":123}]
    global envelope
    original=envelope
    warned=0
    def with_quality(*args,**kwargs):
        nonlocal warned
        d=original(*args,**kwargs)
        if not warned:
            d["quality"]["warnings"]=["UNVERIFIED_CONTRACT"]
            warned+=1
        return d
    monkeypatch.setattr(__import__(__name__,fromlist=["envelope"]),"envelope",with_quality)
    q=req("stock-financial","company_statement",{"symbol":"001270","statement":"income","start_date":"20260930"})
    result,_=await execute([("Skill",{"skill":"stock-financial"}),q,q,q,None])
    x,y,z=result.meta["financial_script_runtime"]["executions"]
    assert len(calls)==2 and x["status"] in {"no_match","partial"}
    assert not x["reads"][0]["reused"] and not y["reads"][0]["reused"] and z["reads"][0]["reused"]
    assert y["evidence_ids"]==z["evidence_ids"]
