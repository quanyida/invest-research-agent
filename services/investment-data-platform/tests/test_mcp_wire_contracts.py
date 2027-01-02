"""Round-trip contract coverage: every public tool and pinned upstream.

No network/live data is claimed. The tests execute real DSH dispatch, validate
the actual installed AKShare function signature, and exercise tools/list
rather than an invented tool schema.
"""
import asyncio
import hashlib
import json

import httpx2 as httpx
import pytest
from jsonschema import Draft202012Validator as V
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from pydantic import ValidationError

from app.business import financial, flow, valuation
from app.business.common import catalog
from app.business.contracts import FAMILIES, ROUTES, native_request_type, public_request_schema
from app.business.documents import MAPPING, search_documents
from app.business.query import execute
from app.data import AKShareProvider, DataError
from app.server import build_app
from test_consolidated_routes import CASES, public_case

D="20240930"
E="20241231"
SY="600519"
# The remaining raw routes not in consolidated_routes.txt have explicit
# parameter expectations, including local-only filters and source defaults.
DIRECT=[]
def add(endpoint,view,interface,q,params):
    DIRECT.append((endpoint,view,interface,q,params))
def simple(e,v,n,q,p):
    add(e,v,n,q,p)
simple("get_order_book","level","stock_bid_ask_em",{"symbol":SY},{"symbol":SY})
for m,n,s in [("A","stock_zh_a_spot_em",SY),("HK","stock_hk_spot_em","00700"),("US","stock_us_spot_em","105.MSFT")]:
    add("get_quotes","latest",n,{"symbol":s,"market":m},{})
for m,src,n,s,measure in [
    ("A","eastmoney","stock_value_em",SY,"PE"),
    ("A","baidu","stock_zh_valuation_baidu",SY,"PE"),
    ("HK","baidu","stock_hk_valuation_baidu","00700","PE"),
    ("US","baidu","stock_us_valuation_baidu","MSFT","PE"),
    ("HK","eniu","stock_hk_indicator_eniu","00700","PE")]:
    q={"symbol":s,"market":m,"source":src,"measures":[measure]}
    p=({"symbol":s} if src=="eastmoney" else {"symbol":"hk"+s,"indicator":"市盈率"} if src=="eniu" else
       {"symbol":s,"indicator":"市盈率(TTM)","period":"近一年"})
    add("get_valuation","latest",n,q,p)
    for v in ("history","percentile"):
        dates={"start_date":D,"end_date":E}
        expected={**p}
        if src=="baidu":expected["period"]=valuation.baidu_period(m,D)
        add("get_valuation",v,n,{**q,**dates},expected)
add("get_market_valuation","industry","stock_industry_pe_ratio_cninfo",{"industry":"食品饮料","date":D},{"symbol":"证监会行业分类","date":D})
add("get_market_valuation","market_dividend_yield","stock_a_gxl_lg",{"market":"STAR","start_date":D},{"symbol":"科创板"})
for measure,n in [("PE","stock_market_pe_lg"),("PB","stock_market_pb_lg")]:
    add("get_market_valuation","market",n,{"market":"STAR","start_date":D,"measure":measure},{"symbol":"科创版"})
    add("get_market_valuation","market",n,{"market":"上证","start_date":D,"measure":measure},{"symbol":"上证"})
for statement,n in financial.TABLES.items():
    add("get_financial_statements","period_snapshot",n,{"symbol":SY,"statement":statement,"date":D},{"date":D})
add("get_financial_statements","period_snapshot","stock_zcfz_bj_em",{"symbol":"920001","statement":"balance","market":"BJ","date":D},{"date":D})
add("get_financial_indicators","goodwill","stock_sy_jz_em",{"symbol":SY,"date":E},{"date":E})
add("get_market_calendar","schedule","stock_yysj_em",{"symbol":SY,"date":E},{"symbol":"沪深A股","date":E})
add("get_connect_holdings","holdings","stock_hsgt_stock_statistics_em",{"symbol":SY,"direction":"north","start_date":D},{"symbol":"北向持股","start_date":D,"end_date":D})
add("get_capital_flow","connect","stock_hsgt_hist_em",{"direction":"north","start_date":D},{"symbol":"北向资金"})
for (exchange,rate),name in flow.RATES.items():
    add("get_exchange_rates","rates",name,{"exchange":exchange,"rate_type":rate},{})
add("get_capital_flow","individual","stock_fund_flow_individual_hist_em",{"symbol":SY,"start_date":D},{"symbol":SY,"market":"sh"})
add("get_shareholders","count","stock_zh_a_gdhs",{"symbol":SY,"date":D},{"symbol":D})
add("get_shareholders","holding_statistics","stock_gdfx_holding_statistics_em",{"date":D},{"date":D})
add("get_boards","concept_profile","stock_board_concept_info_ths",{"board":"绿色电力"},{"symbol":"绿色电力"})
add("get_board_quotes","industry_latest","stock_sector_spot",{"board":"酿酒"},{"indicator":"新浪行业"})
add("get_research_activity","institution_visit","stock_jgdy_tj_em",{"symbol":SY,"start_date":D},{"date":D})
add("get_research_activity","analyst_rank","stock_analyst_rank_em",{"year":"2024"},{"year":"2024"})
add("get_issuance","ipo_return","stock_dxsyl_em",{"symbol":SY},{})
add("get_issuance","ipo_subscription","stock_ipo_ths",{"symbol":SY},{"symbol":"全部A股"})
add("get_market_signals","technical_breakout","stock_rank_cxg_ths",{"symbol":SY},{"symbol":"创月新高"})
add("search_securities","match","stock_info_a_code_name",{"keyword":"茅台"},{})
add("get_company_profile","profile","stock_profile_cninfo",{"symbol":SY},{"symbol":SY})
add("get_company_profile","profile","stock_hk_company_profile_em",{"symbol":"00700","market":"HK"},{"symbol":"00700"})
add("get_business_segments","composition","stock_zygc_em",{"symbol":SY,"start_date":D},{"symbol":"SH600519"})
add("get_market_statistics","exchange_summary","stock_summary_sse",{"exchange":"SH"},{})
add("get_market_statistics","exchange_summary","stock_summary_szse",{"exchange":"SZ","date":D},{"date":D})
for basis,indicator in [("reported","按报告期"),("annual","按报告期"),("single_quarter","按单季度")]:
    add("get_financial_indicators","indicators","stock_financial_analysis_indicator_em",{"symbol":SY,"start_date":D,"period_basis":basis},{"symbol":"600519.SH","indicator":indicator})
for kind,n in [("forecast","stock_yjyg_em"),("flash","stock_yjkb_em")]:
    add("get_earnings_updates","announcement",n,{"symbol":SY,"date":D,"kind":kind},{"date":D})
for code,ex in [(SY,"sse"),("000001","szse"),("920001","bse")]:
    add("get_margin_financing","security","stock_margin_detail_"+ex,{"symbol":code,"date":D},{"date":D})
add("get_dragon_tiger","security_events","stock_lhb_detail_em",{"symbol":SY,"start_date":D,"end_date":E},{"start_date":D,"end_date":E})
add("get_block_trades","security_events","stock_dzjy_detail_em",{"symbol":SY,"start_date":D,"end_date":E},{"symbol":SY})
for kind,n in [("all","stock_gdfx_top_10_em"),("free_float","stock_gdfx_free_top_10_em")]:
    add("get_shareholders","top_holders",n,{"symbol":SY,"date":D,"kind":kind},{"symbol":"sh600519","date":D})
add("get_share_pledges","ownership","stock_gpzy_individual_pledge_ratio_detail_em",{"symbol":SY,"start_date":D,"end_date":E},{"symbol":SY})
add("get_restricted_share_unlocks","ownership","stock_restricted_release_queue_em",{"symbol":SY,"start_date":D,"end_date":E},{"symbol":SY})
for kind in ("concept","industry"):
    add("get_boards","list",f"stock_board_{kind}_name_em",{"kind":kind},{})
    add("get_board_members","members",f"stock_board_{kind}_cons_em",{"kind":kind,"board":"绿色电力"},{"symbol":"绿色电力"})
add("search_news","company","stock_news_em",{"symbol":SY,"start_date":D,"keyword":"电芯"},{"symbol":SY})
add("get_research_forecasts","consensus","stock_profit_forecast_ths",{"symbol":SY,"kind":"profit"},{"symbol":SY,"indicator":"预测年报净利润"})
add("get_investor_relations","investor_qa","stock_irm_cninfo",{"symbol":SY,"start_date":D,"end_date":E},{"symbol":SY})
for kind,n,p in [("contract","stock_zdhtmx_em",{"start_date":D,"end_date":E}),("dividend","stock_fhps_detail_em",{"symbol":SY}),("buyback","stock_repurchase_em",{})]:
    add("get_corporate_events","corporate",n,{"symbol":SY,"start_date":D,"end_date":E,"kind":kind},p)
add("get_esg_ratings","sina_hz","stock_esg_hz_sina",{"symbol":SY,"start_date":D,"end_date":E},{})
for m,n,s in [("A","stock_zh_a_hist_em",SY),("HK","stock_hk_hist_em","00700"),("US","stock_us_hist_em","105.MSFT")]:
    add("get_quotes","history",n,{"symbol":s,"market":m,"start_date":D},{"symbol":s,"start_date":D,"end_date":D,"period":"daily","adjust":""})
add("get_trade_ticks","transactions","stock_zh_a_tick_tx",{"symbol":SY},{"symbol":"sh600519"})
add("get_board_quotes","history","stock_board_concept_index_ths",{"kind":"concept","board":"绿色电力","start_date":D},{"symbol":"绿色电力","start_date":D,"end_date":D})
add("get_board_quotes","history","stock_board_industry_hist_em",{"kind":"industry","board":"酿酒","start_date":D},{"symbol":"酿酒","start_date":D,"end_date":D,"period":"日k","adjust":""})
for basis,table in [("reported",financial.COMPANY),("annual",financial.ANNUAL),("single_quarter",financial.QUARTER)]:
    for statement,n in table.items():
        add("get_financial_statements","company_history",n,{"symbol":SY,"statement":statement,"period_basis":basis},{"symbol":"SH600519"})
add("get_financial_statements","company_history","stock_financial_hk_report_em",{"symbol":"00700","statement":"income","market":"HK"},{"symbol":"00700","indicator":"利润表","period":"报告期"})
add("get_financial_statements","company_history","stock_financial_us_report_em",{"symbol":"MSFT","statement":"income","market":"US","period_basis":"annual"},{"symbol":"MSFT","indicator":"综合损益表","period":"年报"})

DOC_CASES=[
    ("research_report",{"institution":"测试券商"},{"symbol":SY}),
    ("announcement",{"category":"annual_report","keyword":"年报"},{"symbol":SY,"market":"沪深京","start_date":D,"end_date":E,"category":"年报","keyword":"年报"}),
    ("investor_activity",{"keyword":"测试"},{"symbol":SY,"market":"沪深京","start_date":D,"end_date":E}),
]

class Probe:
    def __init__(self,rows=None):
        self.calls=[]; self.rows=rows or {}
    def snapshot(self,interface,params,mode):
        # Check actual installed, pinned upstream callable, not a signature
        # invented by the fixture.
        _,bound,_=AKShareProvider().prepare(catalog()[interface],params)
        self.calls.append((interface,bound))
        rows=self.rows.get(interface,[])
        return {"meta":{"interface":interface,"cache":{"hit":False},"snapshot_id":hashlib.sha256(json.dumps(rows,ensure_ascii=False).encode()).hexdigest()},
                "source":{"interface":interface},"quality":{"status":"valid","warnings":[]},
                "data":{"type":"table","rows":rows}}

@pytest.mark.parametrize("endpoint,view,name,q,params",DIRECT,ids=[f"{e}-{v}-{n}-{i}" for i,(e,v,n,_,_) in enumerate(DIRECT)])
def test_direct_business_schema_and_raw_params(endpoint,view,name,q,params):
    request={"view":view,**q}
    assert V(public_request_schema(endpoint)).is_valid(request)
    typed=native_request_type(endpoint).model_validate(request)
    values=typed.model_dump(exclude_unset=True); values.pop("view")
    probe=Probe()
    execute(probe,endpoint,FAMILIES[endpoint][view].spec,values)
    assert probe.calls==[(name,params)]

@pytest.mark.parametrize("kind,filters,params",DOC_CASES)
def test_document_upstream_args(kind,filters,params):
    probe=Probe()
    search_documents(probe,object(),SY,kind,D,E,**filters)
    assert probe.calls==[(MAPPING[kind][0],params)]

def test_392_distinct_raw_interfaces_are_mapped_and_exercised():
    consolidated={v.interface for _,_,v in CASES}
    direct={n for _,_,n,_,_ in DIRECT}
    docs={v[0] for v in MAPPING.values()}
    assert consolidated|direct|docs==set(catalog())
    assert len(set(catalog()))==392
    assert len(FAMILIES)==37 and len(ROUTES)==93

INVALID=[
    ("get_financial_statements",{"symbol":"605117","statement":"income","start_date":"20230101"}),
    ("get_investor_relations",{"view":"investor_qa","kind":"investor_qa","symbol":"605117","start_date":D,"end_date":E,"fields":["问题"]}),
    ("get_investor_relations",{"view":"investor_interactions","kind":"qa","source":"sse","symbol":"605117","market":"A","start_date":D,"end_date":E}),
    ("search_news",{"view":"market_headlines","kind":"news_feed","market":"global","source":"eastmoney","keyword":"电芯","start_date":D}),
    ("get_investor_relations",{"view":"investor_interactions","kind":"answer","source":"sse","symbol":"605117"}),
    ("search_news",{"view":"market_headlines","kind":"news_feed","market":"global","source":"eastmoney","category":"all"}),
    ("get_market_statistics",{"view":"exchange_summary","exchange":"SZ"}),
    ("get_market_statistics",{"view":"exchange_summary","exchange":"SH","date":D}),
    ("get_financial_statements",{"view":"company_history","symbol":SY,"statement":"balance","period_basis":"single_quarter"}),
    ("get_financial_statements",{"view":"company_history","symbol":"MSFT","statement":"income","market":"US"}),
    ("get_financial_statements",{"view":"company_history","symbol":SY,"statement":"income","source":"sina","quarter":"q1"}),
    ("get_financial_statements",{"view":"period_snapshot","symbol":SY,"statement":"income","date":"20240929"}),
    ("get_financial_statements",{"view":"period_snapshot","symbol":SY,"statement":"income","date":D,"fields":["total_assets"]}),
    ("get_quotes",{"view":"history","symbol":SY,"source":"tencent","start_date":D,"frequency":"week"}),
    ("get_quotes",{"view":"minute_bars","symbol":"MSFT","market":"US","start_at":"2024-09-30 09:30:00","end_at":"2024-09-30 15:00:00","frequency":"5"}),
    ("get_trade_ticks",{"view":"transactions","symbol":SY,"source":"sina"}),
    ("get_trade_ticks",{"view":"transactions","symbol":SY,"source":"eastmoney","trade_date":D}),
    ("get_board_quotes",{"view":"history","kind":"industry","board":"酿酒","source":"ths","start_date":D,"frequency":"week"}),
    ("get_board_quotes",{"view":"history","kind":"industry","board":"酿酒","frequency":"day"}),
    ("get_valuation",{"view":"latest","symbol":"00700","market":"HK","source":"eastmoney"}),
    ("get_valuation",{"view":"latest","symbol":SY,"source":"baidu","measures":["PS"]}),
    ("get_valuation",{"view":"percentile","symbol":"00700","market":"HK","source":"eniu","start_date":D,"end_date":E}),
    ("get_connect_holdings",{"view":"holdings","symbol":SY,"market":"HK","direction":"north","start_date":D}),
    ("get_earnings_updates",{"view":"announcement","symbol":SY,"kind":"forecast","date":"20240929"}),
    ("get_shareholders",{"view":"count","symbol":SY,"date":"20240929"}),
    ("get_shareholders",{"view":"top_holders","symbol":SY,"date":"20240929"}),
    ("get_business_segments",{"view":"composition","symbol":SY,"start_date":D,"fields":["主营收入","主营收入"]}),
]
@pytest.mark.parametrize("name,q",INVALID,ids=[f"{n}-{i}" for i,(n,_) in enumerate(INVALID)])
def test_invalid_combinations_rejected_in_advertised_schema(name,q):
    assert not V(public_request_schema(name)).is_valid(q)
    with pytest.raises(ValidationError):
        native_request_type(name).model_validate(q)

def test_annual_financial_indicator_not_quarterly():
    probe=Probe({"stock_financial_analysis_indicator_em":[
        {"SECURITY_CODE":SY,"REPORT_DATE":"2024-09-30","PARENTNETPROFIT":42},
        {"SECURITY_CODE":SY,"REPORT_DATE":"2024-12-31","PARENTNETPROFIT":100},
    ]})
    q={"symbol":SY,"start_date":"20240101","end_date":E,"period_basis":"annual","fields":["PARENTNETPROFIT"]}
    result=execute(probe,"get_financial_indicators",FAMILIES["get_financial_indicators"]["indicators"].spec,q)
    assert probe.calls==[("stock_financial_analysis_indicator_em",{"symbol":"600519.SH","indicator":"按报告期"})]
    assert [r["values"]["PARENTNETPROFIT"] for r in result["result"]["records"]]==[100]

def test_hk_document_provider_not_advertised_or_called():
    probe=Probe()
    for kind,_,_ in DOC_CASES:
        with pytest.raises(DataError):
            search_documents(probe,object(),"00700",kind,D,E,market="HK")
    assert not probe.calls

def test_real_http_tool_list_matches_all_upstream_route_examples(tmp_path):
    class NoProvider:
        def prepare(self,*args,**kwargs):
            pytest.fail("Invalid or discovery-only MCP call unexpectedly reached AKShare")
    app=build_app(tmp_path,provider=NoProvider())
    async def run():
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url="http://127.0.0.1:8093") as http:
                async with streamable_http_client("http://127.0.0.1:8093/mcp",http_client=http) as streams:
                    async with ClientSession(streams[0],streams[1]) as session:
                        await session.initialize()
                        tools={t.name:t.input_schema for t in (await session.list_tools()).tools}
                        assert set(tools)==set(FAMILIES)|{"search_documents","download_document","grep_document","read_document"}
                        validators={name:V(schema) for name,schema in tools.items()}
                        seen=set()
                        for e,v,n,q,_ in DIRECT:
                            assert validators[e].is_valid({"request":{"view":v,**q}}),(e,v,n,q)
                            seen.add((e,v))
                        for e,v,variant in CASES:
                            endpoint,view,q,_,_=public_case(e,v,variant)
                            assert validators[endpoint].is_valid({"request":{"view":view,**q}}),variant.interface
                            seen.add((endpoint,view))
                        assert seen=={(r.endpoint,r.view) for r in ROUTES}
                        for name,q in INVALID:
                            assert not validators[name].is_valid({"request":q})
                        base={"symbol":SY,"published_from":D,"published_to":E}
                        for kind,filters,_ in DOC_CASES:
                            assert validators["search_documents"].is_valid({**base,"kind":kind,**filters})
                        invalid_docs=[
                            ("search_documents",{**base,"kind":"research_report","category":"annual_report"}),
                            ("search_documents",{**base,"kind":"announcement","institution":"测试"}),
                            ("search_documents",{**base,"kind":"investor_activity","market":"HK"}),
                            ("download_document",{"reference_id":"https://example.com/test.pdf"}),
                            ("grep_document",{"document_id":"doc_"+"a"*64,"query":"  "}),
                            ("read_document",{"document_id":"ref_"+"a"*64}),
                        ]
                        extra=[("get_order_book",{"request":{"view":"level","symbol":SY},"offset":10001}),
                               ("get_order_book",{"request":{"view":"level","symbol":SY},"unexpected":True}),
                               ("get_valuation",{"request":{"view":"percentile","symbol":SY,"start_date":D,"end_date":E},"offset":1})]
                        for name,args in [*invalid_docs,*extra,*[(e,{"request":q}) for e,q in INVALID[:4]]]:
                            assert not validators[name].is_valid(args),(name,args)
                            got=await session.call_tool(name,args)
                            assert got.is_error
                        # Document IDs and range contracts reflect DocumentService.
                        assert validators["download_document"].is_valid({"reference_id":"ref_"+"a"*64})
                        assert validators["grep_document"].is_valid({"document_id":"doc_"+"a"*64,"query":"电芯"})
                        assert validators["read_document"].is_valid({"document_id":"doc_"+"a"*64,"start":2,"end":4})
    asyncio.run(run())
