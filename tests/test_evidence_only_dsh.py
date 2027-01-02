import json
import time
import os
import sys
import subprocess
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest

from agent_service.agents.evidence_collector import EvidenceCollector, public_evidence_payload
from agent_service.agents.calculation_receipt import EvidenceInputs, create_receipt, verify_receipt, CalculationError
from tests.offline_claim_guard import guard_answer
from agent_eval.self_verification.claim_checker import check_claims
from agent_service.tools.mcp.middleware import MCPGovernance
from agent_service.infrastructure.events.persist import _evidence_row
from api_service.api.routes.conversations import _evidence_payload
from agent_eval.self_verification.fixture import ref


def test_original_dsh_projection_and_receipt_recompute(tmp_path, monkeypatch):
    platform = Path(__file__).resolve().parents[1] / "services/investment-data-platform"
    env = dict(os.environ, PYTHONUTF8="1",
               PYTHONPATH=str(platform)+os.pathsep+os.environ.get("PYTHONPATH",""))
    result = subprocess.run([sys.executable, "-c", 'import pandas as pd, json, sys\nfrom pathlib import Path\nfrom types import SimpleNamespace\nfrom app.data import Catalog, DataService, AKShareProvider, Cache\nfrom app.business.contracts import FAMILIES\nfrom app.business.query import execute\ncatalog=Catalog(Path("app/providers/catalog.json"))\ncolumns=[f["name"] for f in catalog.get("stock_lrb_em")["response_fields"]]\ndef income(date:str="20240331"):\n    value=30 if date=="20241231" else 20\n    return pd.DataFrame([{**{k:0 for k in columns},"股票代码":"000001","股票简称":"其他","净利润":999},\n                         {**{k:0 for k in columns},"股票代码":"600519","股票简称":"贵州茅台","净利润":value}])\nservice=DataService(catalog,AKShareProvider(SimpleNamespace(stock_lrb_em=income)),Cache(Path(sys.argv[1])))\nout=[]\nfor period in ("20241231","20231231"):\n    query={"symbol":"600519","date":period,"statement":"income","fields":["净利润"]}\n    out.append(execute(service,"get_financial_statements",FAMILIES["get_financial_statements"]["period_snapshot"].spec,query))\nprint(json.dumps(out,ensure_ascii=False))\n', str(tmp_path)],
                          cwd=platform, env=env, capture_output=True, text=True, encoding="utf8", check=True)
    payloads = json.loads(result.stdout)
    run_id = uuid4()
    collector = EvidenceCollector(1, run_id)
    mw = MCPGovernance(SimpleNamespace(collector=collector))
    endpoint = "get_financial_statements"
    name = "mcp__investment_data__" + endpoint
    policy = {"server":"investment_data","tool":endpoint,"result_policy":"investment_data"}
    for result in payloads:
        query = result["request"]
        part = result["parts"][0]["envelope"]
        assert part["meta"]["numeric_schema"]["fields"]["净利润"] == {"metric":"归母净利润","unit":"元","kind":"source_value"}
        assert part["data"]["source_row_indices"] == [1]
        args = {"request":{"view":"period_snapshot",**query}}
        chunk = mw._business_result(name, policy, args, json.dumps(result, ensure_ascii=False), 32000, time.monotonic())
        bound = json.loads(chunk.content[0].text)
        assert bound["records"][0]["source_row_index"] == 1 and bound["numeric_schemas"]
    ds = collector.public_evidences(); audits = collector.audits()
    assert len(ds)==2 and all("facts" not in e for e in ds)
    assert json.loads(ds[0]["source_raw_json"])["data"]["rows"][0]["净利润"] == 30
    idx=EvidenceInputs(run_id, ds, audits)
    refs=[ref(row,"净利润",1) for row in ds]
    receipt=create_receipt(idx,"percentage_change",refs)
    assert receipt["output"]=="50" and verify_receipt(receipt,idx)
    with pytest.raises(CalculationError):
        create_receipt(idx,"percentage_change",[{**refs[0],"row_index":0},refs[1]])
    guarded=guard_answer("贵州茅台2024年归母净利润为30元[E1-1]。",ds,run_id=run_id)
    assert check_claims(guarded.claims,ds,tool_audits=audits,run_id=run_id)[0]["status"]=="sourced"
    stored=_evidence_row(uuid4(),uuid4(),uuid4(),ds[0])
    live=public_evidence_payload(ds[0]);history=_evidence_payload(stored,1)
    assert live["citation_id"]==history["citation_id"]
    assert live["presentation"]==history["presentation"]
    assert "source_raw_json" not in live and "source_raw_json" not in history
    assert stored.payload["source_raw_json"]==ds[0]["source_raw_json"]


def test_cross_run_citation_cannot_bind():
    run=uuid4()
    e={"id":"E1-1","run_id":str(uuid4()),"raw_text":"source"}
    guard=guard_answer("数据来自[E1-1]。",[e],run_id=run)
    assert guard.verify.removed_citation_ids==["E1-1"]
    assert guard.claims[0].verification_status=="invalid_reference"

def test_split_articles_bind_exact_rows_and_preserve_audit():
    from tests.test_investment_data_mcp import business_payload, envelope
    run = uuid4()
    collector=EvidenceCollector(3,run,source_scope=("tenant","user","conv"))
    mw=MCPGovernance(SimpleNamespace(collector=collector))
    endpoint="search_news";params={"kind":"market_headlines"}
    rows=[{"标题":f"新闻{i}","链接":f"https://example.com/article/{i}","内容":f"正文{i}"} for i in range(3)]
    part=envelope({"type":"table","columns":list(rows[0]),"rows":rows},interface="stock_news_fixture")
    payload=business_payload(endpoint,params,part,view="market_headlines")
    policy={"server":"investment_data","tool":endpoint,"result_policy":"investment_data"}
    args={"request":{"view":"market_headlines",**params}}
    chunk=mw._business_result("mcp__investment_data__search_news",policy,args,json.dumps(payload,ensure_ascii=False),32000,time.monotonic())
    bound=json.loads(chunk.content[0].text)
    ds=collector.public_evidences()
    assert [r["evidence_id"] for r in bound["records"]]==[e["id"] for e in ds]==["E3-1","E3-2","E3-3"]
    assert len({e["source_id"] for e in ds})==3
    for idx,e in enumerate(ds):
        assert json.loads(e["source_raw_json"])["data"]["rows"]==[rows[idx]]
        assert public_evidence_payload(e)["source_url"]==rows[idx]["链接"]
    [audit]=collector.audits()
    assert audit["evidence_ids"]==["E3-1","E3-2","E3-3"] and len(audit["evidence_sha256"])==3


def test_yearly_company_history_source_fields_recompute(tmp_path):
    platform = Path(__file__).resolve().parents[1] / "services/investment-data-platform"
    env = dict(os.environ, PYTHONUTF8="1",
               PYTHONPATH=str(platform)+os.pathsep+os.environ.get("PYTHONPATH",""))
    fixture = """
import pandas as pd, json, sys
from pathlib import Path
from types import SimpleNamespace
from app.data import Catalog, DataService, AKShareProvider, Cache
from app.business.contracts import FAMILIES
from app.business.query import execute
catalog=Catalog(Path("app/providers/catalog.json"))
def annual(symbol:str="SZ000858"):
    return pd.DataFrame([{
        "SECURITY_CODE":"000858","SECUCODE":"000858.SZ","SECURITY_NAME_ABBR":"示例股份",
        "REPORT_DATE":f"{year}-12-31 00:00:00","REPORT_DATE_NAME":f"{year}年报",
        "REPORT_TYPE":"年报","CURRENCY":"CNY","PARENT_NETPROFIT":value,"NETPROFIT":value+1
    } for year,value in [(2025,40),(2024,30),(2023,20)]])
service=DataService(catalog,AKShareProvider(SimpleNamespace(stock_profit_sheet_by_yearly_em=annual)),Cache(Path(sys.argv[1])))
query={"symbol":"000858","statement":"income","market":"A","period_basis":"annual",
       "report_scope":"as_reported","start_date":"20231231","end_date":"20241231",
       "fields":["PARENT_NETPROFIT","NETPROFIT"]}
print(json.dumps(execute(service,"get_financial_statements",FAMILIES["get_financial_statements"]["company_history"].spec,query),ensure_ascii=False))
"""
    result = subprocess.run([sys.executable, "-c", fixture, str(tmp_path)], cwd=platform, env=env,
                            capture_output=True, text=True, encoding="utf8", check=True)
    payload = json.loads(result.stdout)
    p = payload["parts"][0]["envelope"]
    assert p["data"]["source_row_indices"] == [1,2]
    assert p["meta"]["numeric_schema"]["fields"]["PARENT_NETPROFIT"]["unit"]=="元"
    run_id = uuid4()
    collector = EvidenceCollector(1,run_id)
    mw = MCPGovernance(SimpleNamespace(collector=collector))
    endpoint = "get_financial_statements"
    policy = {"server":"investment_data","tool":endpoint,"result_policy":"investment_data"}
    chunk = mw._business_result("mcp__investment_data__"+endpoint,policy,
                                {"request":{"view":"company_history",**payload["request"]}},
                                json.dumps(payload,ensure_ascii=False),32000,time.monotonic())
    bound = json.loads(chunk.content[0].text)
    assert bound["calculation_eligible_evidence_ids"] == ["E1-1"]
    assert [record["source_row_index"] for record in bound["records"]]==[1,2]
    evs=collector.public_evidences(); audits=collector.audits()
    idx=EvidenceInputs(run_id,evs,audits)
    receipt=create_receipt(idx,"percentage_change",[ref(evs[0],"PARENT_NETPROFIT",1),ref(evs[0],"PARENT_NETPROFIT",2)])
    assert receipt["output"]=="50" and verify_receipt(receipt,idx)
    assert [item["period"] for item in receipt["inputs"]]==["2024年","2023年"]
    assert receipt["scope"]["claim_prefix"]=="示例股份2024年归母净利润同比变动为"
    guarded=guard_answer("示例股份2024年归母净利润为30元[E1-1]。",evs,run_id=run_id)
    assert check_claims(guarded.claims,evs,tool_audits=audits,run_id=run_id)[0]["status"]=="sourced"
    with pytest.raises(CalculationError):
        create_receipt(idx,"percentage_change",[ref(evs[0],"PARENT_NETPROFIT",0),ref(evs[0],"PARENT_NETPROFIT",2)])


@pytest.mark.asyncio
@pytest.mark.parametrize("basis", ["reported", "single_quarter"])
async def test_income_history_real_value_regression_and_quarter_scope(tmp_path, basis):
    """Reproduce observed 2024Q1/2025Q1 amounts with a fixed provider table.

    Extra rows are synthetic fillers only to preserve original row positions.
    No user conversation identifiers, live upstream, or LLM calls.
    """
    from agentscope.message import ToolResultState
    from agent_service.tools.tool.calculation import calculate
    platform=Path(__file__).resolve().parents[1]/"services/investment-data-platform"
    env=dict(os.environ,PYTHONUTF8="1",PYTHONPATH=str(platform)+os.pathsep+os.environ.get("PYTHONPATH",""))
    fixture="""
import pandas as pd, json, sys
from pathlib import Path
from types import SimpleNamespace
from app.data import Catalog, DataService, AKShareProvider, Cache
from app.business.contracts import FAMILIES
from app.business.query import execute
basis=sys.argv[2]
reported=["一季报","中报","三季报","年报"]
single=["一季度","二季度","三季度","四季度"]
labels=single if basis=="single_quarter" else reported
def history(symbol:str="SZ002594"):
    rows=[]
    for year,quarter in [(2026,3),(2026,2),(2026,1),(2025,4),(2025,3),(2025,2),(2025,1),(2024,4),(2024,3),(2024,2),(2024,1)]:
        date=f"{year}-{['03-31','06-30','09-30','12-31'][quarter-1]}"
        label=labels[quarter-1]
        revenue,profit={(2025,1):(170360448000,9154985000),(2024,1):(124944397000,4568793000)}.get((year,quarter),(100,20))
        rows.append({"SECURITY_CODE":"002594","SECUCODE":"002594.SZ","SECURITY_NAME_ABBR":"比亚迪",
                     "REPORT_DATE":date+" 00:00:00","REPORT_TYPE":label,"REPORT_DATE_NAME":str(year)+label,"CURRENCY":"CNY",
                     "TOTAL_OPERATE_INCOME":float(revenue),"OPERATE_INCOME":revenue,"PARENT_NETPROFIT":profit})
    return pd.DataFrame(rows)
catalog=Catalog(Path("app/providers/catalog.json"))
provider=AKShareProvider(SimpleNamespace(stock_profit_sheet_by_report_em=history,stock_profit_sheet_by_quarterly_em=history))
service=DataService(catalog,provider,Cache(Path(sys.argv[1])))
out=[]
for year in (2024,2025):
    query={"symbol":"002594","market":"A","statement":"income","period_basis":basis,"start_date":str(year)+"0101","end_date":str(year)+"0331"}
    out.append(execute(service,"get_financial_statements",FAMILIES["get_financial_statements"]["company_history"].spec,query))
if basis=="single_quarter":
    query={"symbol":"002594","market":"A","statement":"income","period_basis":basis,"start_date":"20250401","end_date":"20250630"}
    out.append(execute(service,"get_financial_statements",FAMILIES["get_financial_statements"]["company_history"].spec,query))
print(json.dumps(out,ensure_ascii=False))
"""
    res=subprocess.run([sys.executable,"-c",fixture,str(tmp_path),basis],cwd=platform,env=env,
                       capture_output=True,text=True,encoding="utf8",check=True)
    payloads=json.loads(res.stdout)
    run=uuid4();collector=EvidenceCollector(2,run)
    ctx=SimpleNamespace(run=SimpleNamespace(run_id=run),collector=collector)
    mw=MCPGovernance(ctx)
    endpoint="get_financial_statements";policy={"server":"investment_data","tool":endpoint,"result_policy":"investment_data"}
    for i,payload in enumerate(payloads):
        part=payload["parts"][0]["envelope"]
        assert part["data"]["source_row_indices"]==[[10],[6],[5]][i]
        assert part["meta"]["numeric_schema"]["scope"]["basis"]==("reported_to_date" if basis=="reported" else "single_quarter")
        chunk=mw._business_result("mcp__investment_data__"+endpoint,policy,
                                  {"request":{"view":"company_history",**payload["request"]}},
                                  json.dumps(payload,ensure_ascii=False),32000,time.monotonic())
        bound=json.loads(chunk.content[0].text)
        assert bound["calculation_eligible_evidence_ids"]==[f"E2-{i+1}"]
    for field,expected in [("TOTAL_OPERATE_INCOME","36.34900971"),("PARENT_NETPROFIT","100.38082268")]:
        # Same short field paths and raw indices as the observed failed calls.
        refs=[{"evidence_id":"E2-2","field_path":field,"row_index":6},{"evidence_id":"E2-1","field_path":field,"row_index":10}]
        chunk=await calculate(ctx,"percentage_change",refs)
        assert chunk.state==ToolResultState.SUCCESS
        receipt=collector.public_evidences()[-1]["calculation_receipt"]
        assert receipt["output"]==expected
        assert [x["field_path"] for x in receipt["inputs"]]==["data.rows."+field]*2
        expected_periods=["2025-03-31","2024-03-31"] if basis=="reported" else ["2025Q1","2024Q1"]
        assert [x["period"] for x in receipt["inputs"]]==expected_periods
        assert verify_receipt(receipt,EvidenceInputs(run,collector.public_evidences(),collector.audits()))
    if basis=="single_quarter":
        refs=[{"evidence_id":"E2-3","field_path":"PARENT_NETPROFIT","row_index":5},{"evidence_id":"E2-2","field_path":"PARENT_NETPROFIT","row_index":6}]
        chunk=await calculate(ctx,"percentage_change",refs,comparison="quarter_over_quarter")
        assert chunk.state==ToolResultState.SUCCESS
        r=collector.public_evidences()[-1]["calculation_receipt"]
        assert [x["period"] for x in r["inputs"]]==["2025Q2","2025Q1"]
        assert verify_receipt(r,EvidenceInputs(run,collector.public_evidences(),collector.audits()))
