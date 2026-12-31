import json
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

@pytest.fixture
def script_bridge(monkeypatch):
    monkeypatch.setenv("INVESTMENT_DATA_MCP_ENABLED","true")
    monkeypatch.setenv("INVESTMENT_DATA_MCP_URL","http://127.0.0.1:8093/mcp")
    monkeypatch.setenv("INVESTMENT_DATA_DYNAMIC_TOOLS_ENABLED","true") # retired setting cannot revive old path
    monkeypatch.setenv("AKTOOLS_MCP_ENABLED","false")
    monkeypatch.setenv("WEB_SEARCH_ENABLED","false")
    import akshare as ak
    def forbidden(*a,**kw):raise AssertionError("runtime AKShare discovery prohibited")
    monkeypatch.setattr(ak,"search",forbidden)
    calls=[]
    datasets={}
    class Client:
        async def __aenter__(self):return self
        async def __aexit__(self,*args):pass
        async def list_tools(self,**kw):
            return SimpleNamespace(tools=[Tool(name=n,description=n,inputSchema={"type":"object","properties":{p:{} for p in props}},
                annotations=ToolAnnotations(readOnlyHint=True)) for n,props in TOOL_PARAMETERS.items()])
        async def call_tool(self,name,*,arguments,**kw):
            assert name=="get_data"
            calls.append(arguments)
            interface=arguments["name"];raw=datasets.get(interface)
            if raw is None:
                return SimpleNamespace(content=[TextContent(type="text",text="upstream failed")],structured_content=None,is_error=True)
            rows=raw if isinstance(raw,list) else raw(arguments)
            offset=arguments.get("offset",0);selected=rows[offset:offset+arguments["max_rows"]]
            body=envelope({"type":"table","columns":list(rows[0]) if rows else [],"rows":selected,
                "page":{"total_rows":len(rows),"returned_rows":len(selected),"offset":offset,"truncated":offset+len(selected)<len(rows)}},interface=interface)
            body["meta"]["parameters"]=arguments["params"]
            body["meta"]["cache"]["ttl_seconds"]=1800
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
    assert sum(len(x) for x in configured.values())==28
    endpoints={n for ss in configured.values() for spec in ss.values() for n in spec.interfaces}
    allowed,_=official_registry()
    assert endpoints<=set(allowed) and len(endpoints)<50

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
    result,model=await execute([("Skill",{"skill":"stock-financial"}),req("stock-financial","period_statement",{"symbol":"600519","date":"20240331","statement":"income","fields":["净利润"]}),None],answer="净利润 999 元 [E1-2]。")
    assert len(calls)==2 and calls[1]["offset"]==500
    assert "[E1-2]" in result.answer
    assert any('"净利润": 999' in x and "E1-2" in x for x in model.outputs)
    assert result.meta["financial_script_runtime"]["executions"][0]["evidence_ids"]==["E1-1","E1-2"]

@pytest.mark.asyncio
async def test_historical_valuation_and_percentile(script_bridge):
    calls,rows=script_bridge
    rows["stock_value_em"]=[{"数据日期":"2024-06-03","PE(TTM)":10},{"数据日期":"2024-06-04","PE(TTM)":30},{"数据日期":"2024-06-05","PE(TTM)":20}]
    result,model=await execute([("Skill",{"skill":"stock-valuation"}),req("stock-valuation","historical_valuation",{"symbol":"600519","start_date":"20240603","measures":["PE_TTM"]}),
        req("stock-valuation","valuation_percentile",{"symbol":"600519","start_date":"20240603","end_date":"20240605","measures":["PE_TTM"]}),None],answer="历史PE 10 倍 [E1-1]；分位66.67%。")
    assert len(calls)==1
    assert result.meta["financial_script_runtime"]["executions"][1]["reads"][0]["reused"] is True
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
    from agent_service.tools.financial_scripts.common import ticker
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
    assert len(calls)==1 and x["evidence_ids"]==y["evidence_ids"]==["E1-1"]
    assert x["reads"][0]["upstream_executed"] is True
    assert y["reads"][0]["reused"] is True and y["reads"][0]["upstream_executed"] is False
    assert y["reads"][0]["steps"]==x["reads"][0]["steps"]
    assert len(result.evidences)==1

@pytest.mark.asyncio
async def test_explicit_refresh_and_realtime_not_memoized(script_bridge):
    calls,rows=script_bridge
    rows["stock_zh_a_hist_em"]=[{"日期":"2024-06-03","股票代码":"600519","收盘":42}]
    rows["stock_bid_ask_em"]=[{"item":"sell_1","value":42}]
    q=req("stock-quote","historical_quote",{"symbol":"600519","start_date":"20240603"})
    refresh=(TOOL,{"requests":[{**q[1]["requests"][0],"refresh":True}]})
    live=req("stock-quote","order_book",{"symbol":"600519"})
    result,_=await execute([("Skill",{"skill":"stock-quote"}),q,refresh,live,live,None])
    assert [x["name"] for x in calls]==["stock_zh_a_hist_em","stock_zh_a_hist_em","stock_bid_ask_em","stock_bid_ask_em"]
    assert calls[1]["cache_mode"]=="refresh"
    assert all(not rd.get("reused") for ex in result.meta["financial_script_runtime"]["executions"] for rd in ex["reads"])

@pytest.mark.asyncio
async def test_percentile_rejects_missing_requested_history_boundary(script_bridge):
    calls,rows=script_bridge
    rows["stock_value_em"]=[{"数据日期":"2024-06-03","PE(TTM)":10},{"数据日期":"2024-06-05","PE(TTM)":20}]
    result,model=await execute([("Skill",{"skill":"stock-valuation"}),
        req("stock-valuation","valuation_percentile",{"symbol":"600519","start_date":"20230101","end_date":"20240605"}),None])
    assert len(calls)==1
    assert result.meta["financial_script_runtime"]["executions"][0]["status"]=="insufficient"
    assert any("historical_coverage_boundary_unproven" in x for x in model.outputs)
