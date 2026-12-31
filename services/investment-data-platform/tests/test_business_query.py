from pathlib import Path
from types import SimpleNamespace
from datetime import date,timedelta
import json
import pandas as pd
import pytest

from app.data import Catalog,DataService,AKShareProvider,Cache,DataError
from app.documents import DocumentService
from app.business.contracts import FAMILIES,ROUTES,client_manifest,request_type
from app.business.query import execute
from app.business.documents import search_documents

CAT=Path(__file__).resolve().parents[1]/"app/providers/catalog.json"
def service(tmp_path,**functions):
    return DataService(Catalog(CAT),AKShareProvider(SimpleNamespace(**functions)),Cache(tmp_path))
def query(data,endpoint,view,**args):
    opts=args.pop("_options",{})
    return execute(data,endpoint,FAMILIES[endpoint][view].spec,args,**opts)

def test_contract_inventory_retains_all_raw_apis():
    cat=Catalog(CAT)
    assert len(cat.entries)==392 and len(FAMILIES)==26
    assert len(ROUTES)==46
    assert len({(r.skill,r.spec.name) for r in ROUTES})==46
    assert all(r.spec.interfaces<=cat.entries.keys() for r in ROUTES)
    for r in ROUTES:
        assert all(cat.entries[n]["status"]=="source_verified" for n in r.spec.interfaces)
    for endpoint in FAMILIES:request_type(endpoint)
    assert len(client_manifest())==46

def test_report_range_projection_cache_refresh_wrong_subject(tmp_path):
    calls=[]
    def profit(symbol:str="SH600519"):
        calls.append(symbol)
        return pd.DataFrame([
          {"SECURITY_CODE":"001270","REPORT_DATE":"2026-09-30","TOTAL_OPERATE_INCOME":314,"PARENT_NETPROFIT":42,"huge_extra":"X"*12000},
          {"SECURITY_CODE":"600519","REPORT_DATE":"2025-09-30","TOTAL_OPERATE_INCOME":999,"PARENT_NETPROFIT":999},
          {"SECURITY_CODE":"001270","REPORT_DATE":"2025-06-30","TOTAL_OPERATE_INCOME":210,"PARENT_NETPROFIT":32}])
    data=service(tmp_path,stock_profit_sheet_by_report_em=profit)
    a=query(data,"get_financial_statements","company_history",symbol="001270",statement="income",end_date="20250930",fields=["total_operating_revenue"])
    b=query(data,"get_financial_statements","company_history",symbol="001270.SZ",statement="income",start_date="20260930",fields=["net_profit_parent"])
    assert calls==["SZ001270"]
    assert a["result"]["records"][0]["values"]=={"TOTAL_OPERATE_INCOME":210}
    assert b["result"]["records"][0]["values"]=={"PARENT_NETPROFIT":42}
    ea,eb=[x["parts"][0]["envelope"] for x in (a,b)]
    assert ea["meta"]["snapshot_id"]==eb["meta"]["snapshot_id"] and eb["meta"]["cache"]["hit"]
    assert ea["data"]["source_row_indices"]==[2] and eb["data"]["source_row_indices"]==[0]
    assert "huge_extra" not in json.dumps(a)
    assert "999" not in json.dumps(a["result"]["records"])
    query(data,"get_financial_statements","company_history",symbol="001270",statement="income",start_date="20260930",_options={"refresh":True})
    assert calls==["SZ001270","SZ001270"]
    with pytest.raises(DataError):
        query(data,"get_financial_statements","company_history",symbol="001270",statement="income",name="stock_value_em")

def test_financial_missing_field_is_not_success(tmp_path):
    def profit(symbol:str="SH600519"):
        return pd.DataFrame([{"SECURITY_CODE":"001270","REPORT_DATE":"2026-09-30","NET_PROFIT":42}])
    data=service(tmp_path,stock_profit_sheet_by_report_em=profit)
    out=query(data,"get_financial_statements","company_history",symbol="001270",statement="income",fields=["net_profit_parent"])
    assert out["result"]["status"]!="ok" and "requested_fields_missing" in out["result"]["issues"]

def test_filter_before_pagination_and_distinct_source_projections(tmp_path):
    calls=[]
    def income(date:str="20240331"):
        calls.append(date)
        rows=[{"股票代码":f"{i:06}","净利润":1} for i in range(1001)]+[{"股票代码":"600519","净利润":999}]
        # Populate declared fields to make the pinned field contract valid.
        names=[f["name"] for f in Catalog(CAT).get("stock_lrb_em")["response_fields"]]
        return pd.DataFrame([{**{k:0 for k in names},**r} for r in rows])
    svc=service(tmp_path,stock_lrb_em=income)
    out=query(svc,"get_financial_statements","period_snapshot",symbol="600519",date="20240331",statement="income",fields=["净利润"])
    assert calls==["20240331"] and out["result"]["records"][0]["values"]["净利润"]==999
    assert out["result"]["source_rows_examined"]==1002
    assert out["parts"][0]["envelope"]["data"]["source_row_indices"]==[1001]
    assert len(out["parts"][0]["envelope"]["data"]["rows"])==1

def test_freshness_and_valuation_latest_vs_sample(tmp_path):
    calls=[]
    def valuation(symbol:str="002044"):
        calls.append(symbol)
        names=[f["name"] for f in Catalog(CAT).get("stock_value_em")["response_fields"]]
        return pd.DataFrame([{**{k:0 for k in names},"数据日期":(date(2024,6,3)+timedelta(days=i)).isoformat(),
                              "PE(TTM)":v,"市净率":v/10} for i,v in enumerate((10,30,20))])
    svc=service(tmp_path,stock_value_em=valuation)
    a=query(svc,"get_valuation","latest",symbol="600519",measures=["PE_TTM","PB"])
    b=query(svc,"get_valuation","percentile",symbol="600519",start_date="20240603",end_date="20240605",measures=["PE_TTM"])
    assert calls==["600519"]
    assert a["result"]["records"][0]["normalized"]=={"PE_TTM":20,"PB":2}
    assert len(a["parts"][0]["envelope"]["data"]["rows"])==1
    assert b["result"]["records"][0]["percentile"]=="66.67"
    assert len(b["parts"][0]["envelope"]["data"]["rows"])==3
    assert "not a Calculation Receipt" in b["result"]["records"][0]["verification"]

def test_reports_sorted_filtered_dedup_then_limited(tmp_path):
    calls=[]
    def reports(symbol:str="000001"):
        calls.append(symbol)
        rows=[{"股票代码":symbol,"股票简称":"目标","日期":(date(2026,1,1)+timedelta(days=i)).isoformat(),
               "报告名称":f"old{i}","机构":"券商","报告PDF链接":f"https://pdf.dfcfw.com/pdf/H3_old{i}.pdf"} for i in range(50)]
        rows += [{"股票代码":symbol,"股票简称":"目标","日期":f"2026-12-{i:02}",
                  "报告名称":f"new{i}","机构":"券商","报告PDF链接":f"https://pdf.dfcfw.com/pdf/H3_new{i}.pdf"} for i in range(1,10)]
        rows += [dict(rows[-1]),{**rows[-1],"股票代码":"600519","报告名称":"wrong"}]
        fields=Catalog(CAT).get("stock_research_report_em")["field_contract"]["fields"]
        fields=[f for f in fields if "-盈利预测-" not in f]+[f"{y}-{suffix}" for y in (2026,2027,2028) for suffix in ("盈利预测-收益","盈利预测-市盈率")]
        return pd.DataFrame([{**{k:0 for k in fields},**r} for r in rows])
    svc=service(tmp_path,stock_research_report_em=reports)
    docs=DocumentService(tmp_path/"docs")
    result=search_documents(svc,docs,"001270","research_report","2026-07-01","2026-12-31",limit=5)
    assert calls==["001270"]
    assert [r["title"] for r in result["data"]["references"]]==["new9","new8","new7","new6","new5"]
    assert result["data"]["page"]["total_rows"]==9
    assert result["data"]["source_rows_examined"]==61
    next_page=search_documents(svc,docs,"001270","research_report","20260701","20261231",offset=5,limit=5)
    assert calls==["001270"] and len(next_page["data"]["references"])==4

def test_same_statement_business_endpoint_market_and_period_basis(tmp_path):
    calls=[]
    def annual(symbol:str="SH600519"):
        calls.append(("A",symbol))
        return pd.DataFrame([{"SECURITY_CODE":"001270","REPORT_DATE":"2025-12-31","PARENT_NETPROFIT":42}])
    def us_report(symbol:str="TSLA",indicator:str="资产负债表",period:str="年报"):
        calls.append(("US",symbol,indicator,period))
        return pd.DataFrame([{"证券代码":"MSFT.O","股票代码":"MSFT","股票简称":"Microsoft","报告期":"2026-09-30",
                             "报告类型":"单季报","报告期名称":"Q1","项目代码":"rev","项目名称":"Total Revenue","金额":42}])
    svc=service(tmp_path,stock_profit_sheet_by_yearly_em=annual,stock_financial_us_report_em=us_report)
    a=query(svc,"get_financial_statements","company_history",symbol="001270",statement="income",period_basis="annual",
            start_date="20251231",fields=["net_profit_parent"])
    b=query(svc,"get_financial_statements","company_history",symbol="MSFT",market="US",statement="income",
            period_basis="single_quarter",start_date="20260930",metric_name="Total Revenue")
    assert calls==[("A","SZ001270"),("US","MSFT","综合损益表","单季报")]
    assert a["result"]["records"][0]["values"]["PARENT_NETPROFIT"]==42
    assert b["result"]["records"][0]["values"]["金额"]==42
    with pytest.raises(DataError):
        query(svc,"get_financial_statements","company_history",symbol="MSFT",market="US",statement="income",
              start_date="20260930")
    with pytest.raises(DataError):
        query(svc,"get_financial_statements","company_history",symbol="001270",statement="income",report_scope="parent")
    assert len(calls)==2

def test_bare_us_ticker_resolved_server_side(tmp_path):
    calls=[]
    def spot():
        calls.append("spot")
        names=[f["name"] for f in Catalog(CAT).get("stock_us_spot_em")["response_fields"]]
        return pd.DataFrame([{**{k:0 for k in names},"代码":"105.MSFT","最新价":99}])
    def hist(symbol:str="105.MSFT",period:str="daily",start_date:str="19700101",end_date:str="22220101",adjust:str=""):
        calls.append(("hist",symbol,start_date,end_date))
        names=[f["name"] for f in Catalog(CAT).get("stock_us_hist_em")["response_fields"]]
        return pd.DataFrame([{**{k:0 for k in names},"日期":"2026-12-25","收盘":98}])
    svc=service(tmp_path,stock_us_spot_em=spot,stock_us_hist_em=hist)
    got=query(svc,"get_quotes","history",symbol="MSFT",market="US",start_date="20261225",fields=["close"])
    assert calls==["spot",("hist","105.MSFT","20261225","20261225")]
    assert got["result"]["records"][0]["values"]["收盘"]==98
    assert len(got["parts"])==1 and got["parts"][0]["envelope"]["meta"]["interface"]=="stock_us_hist_em"
    assert got["reads"][0]["interface"]=="stock_us_spot_em"
    latest=query(svc,"get_quotes","latest",symbol="MSFT",market="US",fields=["last_price"])
    assert latest["result"]["records"][0]["values"]["最新价"]==99 and len(calls)==2

def test_sort_financial_periods_before_pagination(tmp_path):
    def profit(symbol:str="SH600519"):
        return pd.DataFrame([{"REPORT_DATE":d,"SECURITY_CODE":"001270","TOTAL_OPERATE_INCOME":i}
                             for i,d in enumerate(("2024-12-31","2026-09-30","2025-12-31"))])
    svc=service(tmp_path,stock_profit_sheet_by_report_em=profit)
    got=query(svc,"get_financial_statements","company_history",symbol="001270",statement="income",
              fields=["total_operating_revenue"],_options={"limit":1})
    assert got["result"]["records"][0]["labels"]["REPORT_DATE"]=="2026-09-30"
    assert got["result"]["page"]["total_rows"]==3
    assert got["parts"][0]["envelope"]["data"]["source_row_indices"]==[1]

def test_hk_historical_rows_cannot_override_requested_subject(tmp_path):
    def hist(symbol:str="00700",period:str="daily",start_date:str="19700101",end_date:str="22220101",adjust:str=""):
        names=[f["name"] for f in Catalog(CAT).get("stock_hk_hist_em")["response_fields"]]
        return pd.DataFrame([{**{k:0 for k in names},"日期":"2026-06-01","股票代码":"00593","收盘":99}])
    svc=service(tmp_path,stock_hk_hist_em=hist)
    result=query(svc,"get_quotes","history",symbol="00700",market="HK",start_date="20260601",fields=["close"])
    assert result["result"]["status"]=="no_match" and not result["parts"]

def test_standard_announcement_category_routes_and_unknown_rejected(tmp_path):
    calls=[]
    def disclosure(symbol:str="000001",market:str="沪深京",keyword:str="",category:str="",
                   start_date:str="20230618",end_date:str="20231219"):
        calls.append(category)
        return pd.DataFrame([{"代码":symbol,"简称":"目标","公告标题":"年度报告","公告时间":"2026-04-30",
                              "公告链接":"https://static.cninfo.com.cn/finalpage/2026-04-30/1234567890.PDF"}])
    svc=service(tmp_path,stock_zh_a_disclosure_report_cninfo=disclosure)
    docs=DocumentService(tmp_path/"docs")
    result=search_documents(svc,docs,"001270","announcement","20260101","20260501",category="annual_report")
    assert calls==["年报"] and len(result["data"]["references"])==1
    with pytest.raises(DataError):
        search_documents(svc,docs,"001270","announcement","20260101","20260501",category="unknown")
    assert calls==["年报"]
