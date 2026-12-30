"""Run-local scope validation must not confuse schema fit with obtained data."""
import json
from types import SimpleNamespace

import pandas as pd
import pytest

from agent_service.tools.akshare.coverage import _active_fits, recall_by_need
from agent_service.tools.akshare.official import official_registry


PROFIT="stock_lrb_em"
ALTERNATIVE="stock_profit_sheet_by_report_em"
HISTORY="stock_zh_a_hist_em"
FIELD="净利润"
REQUEST="贵州茅台（600519）2024Q1 净利润"
ROW={"股票代码":"600519","股票简称":"贵州茅台","报告期":"2024-03-31","净利润":109.48}


@pytest.fixture(scope="module")
def allowed():
    return official_registry()[0]


def record(name=PROFIT,args=None,rows=None,*,status="ok",raw_rows=True):
    args={"date":"20240331"} if args is None else args
    rows=[ROW] if rows is None else rows
    data={"columns":list(ROW),"rows":rows}
    evidence={"source_interface":name,"source_raw_json":json.dumps({"meta":{"interface":name},"data":data},ensure_ascii=False)}
    if not raw_rows:
        evidence.pop("source_raw_json")
    return SimpleNamespace(tool=name,status=status,args=args,evidence=evidence)


def fits(allowed,rec,query=REQUEST,name=PROFIT,fields=(FIELD,)):
    return _active_fits(name,query,set(fields),None,[],allowed,[rec])


@pytest.mark.parametrize("args,rows",[
    ({"date":"20241231"},[ROW]),                              # actual parameter mismatch, even if data claims right date
    ({"date":"20240331"},[{**ROW,"股票代码":"000001"}]),
    ({"date":"20240331"},[{**ROW,"证券代码":"000001"}]),       # row subject mismatch
    ({"date":"20240331"},[{**ROW,"股票简称":"平安银行"}]),      # conflicting named subject
    ({"date":"20240331"},[{**ROW,"报告期":"2024-12-31"}]),      # row date mismatch despite right argument
    ({},[ROW]),                                                 # missing actual date param
    ({"date":"20240331"},[{k:v for k,v in ROW.items() if k!="股票代码"}]),
    ({"date":"20240331"},[{k:v for k,v in ROW.items() if k!="报告期"}]),
    ({"date":"20240331"},[{**ROW,"报告期":None,"公告日期":"2024-03-31"}]), # announcement isn't period
    ({"date":"20240331"},[{**ROW,"净利润":None}]),
    ({"date":"20240331"},[{**ROW,"净利润":None},{**ROW,"股票代码":"000001"}]),
    ({"date":"20240331"},[{**ROW,"净利润":"--"}]),
    ({"date":"20240331"},[]),
])
def test_scope_mismatch_allows_replacement(allowed,args,rows):
    r=record(args=args,rows=rows)
    assert not fits(allowed,r)
    def lookup(*a,**k):return pd.DataFrame({"接口名":[PROFIT,ALTERNATIVE],"匹配分":[100,90]})
    names,_,active,_=recall_by_need(REQUEST,allowed,lookup,1,active=[PROFIT],extension=True,records=[r])
    assert names==[ALTERNATIVE] and active==[]


@pytest.mark.parametrize("quarter",["2024Q1","2024年一季度","2024年第一季度","2024-03-31","20240331"])
def test_correct_scope_does_not_discover_again(allowed,quarter):
    q=f"贵州茅台（600519）{quarter} 净利润"
    r=record()
    assert fits(allowed,r,q)
    def lookup(*a,**k):return pd.DataFrame({"接口名":[PROFIT,ALTERNATIVE],"匹配分":[100,90]})
    names,_,active,_=recall_by_need(q,allowed,lookup,1,active=[PROFIT],extension=True,records=[r])
    assert names==[] and active==[PROFIT]


def test_same_interface_different_stock_argument(allowed):
    q="600519 2024年6月3日日线收盘"
    row={"股票代码":"600519","日期":"2024-06-03","收盘":102.37}
    args={"symbol":"600519","period":"daily","start_date":"20240603","end_date":"20240603"}
    # include exact requested fields and point date in a matching row
    assert fits(allowed,record(HISTORY,args,[row]),q,HISTORY,("收盘",))
    assert not fits(allowed,record(HISTORY,{**args,"symbol":"000001"},[row]),q,HISTORY,("收盘",))
    assert not fits(allowed,record(HISTORY,args,[{**row,"股票代码":"000001"}]),q,HISTORY,("收盘",))
    assert not fits(allowed,record(HISTORY,{**args,"start_date":"20240604"},[row]),q,HISTORY,("收盘",))
    assert not fits(allowed,record(HISTORY,args,[{**row,"日期":"2024-06-04"}]),q,HISTORY,("收盘",))


def test_market_parameter_and_market_row_must_match(allowed):
    name="stock_yysj_em"
    q="沪深A股 600519 2021年年报 首次预约时间"
    row={"股票代码":"600519","报告期":"2021-12-31","首次预约时间":"2022-04-17","交易市场":"沪市"}
    args={"symbol":"沪深A股","date":"20211231"}
    assert fits(allowed,record(name,args,[row]),q,name,("首次预约时间",))
    assert not fits(allowed,record(name,{**args,"symbol":"京市A股"},[row]),q,name,("首次预约时间",))
    assert not fits(allowed,record(name,args,[{**row,"交易市场":"港股"}]),q,name,("首次预约时间",))
    missing={k:v for k,v in args.items() if k!="symbol"}
    # raw row market does not cure a missing market selector where schema has one
    assert not fits(allowed,record(name,missing,[row]),q,name,("首次预约时间",))


def test_name_only_entity_with_period(allowed):
    assert fits(allowed,record(),"贵州茅台2024Q1净利润")
    assert not fits(allowed,record(rows=[{**ROW,"股票简称":"平安银行"}]),"贵州茅台2024Q1净利润")
    assert not fits(allowed,record(rows=[{**ROW,"股票简称":None}]),"贵州茅台2024Q1净利润")
    assert not fits(allowed,record(),"贵州茅台子公司2024Q1净利润")
    assert not fits(allowed,record(),"东方财富2024Q1净利润")
    assert fits(allowed,record(rows=[{**ROW,"股票简称":"东方财富","股票代码":"300059"}]),"东方财富2024Q1净利润")


def test_no_record_or_raw_evidence_for_scoped_request_is_not_coverage(allowed):
    assert not _active_fits(PROFIT,REQUEST,{FIELD},None,[],allowed,[])
    assert not fits(allowed,record(raw_rows=False))
    assert not fits(allowed,record(status="error"))
    assert not fits(allowed,record(),"600519 2024Q1和2024Q4净利润")
    assert _active_fits(PROFIT,PROFIT,set(),None,[PROFIT],allowed,[]) # previous schema-only behavior


def test_zero_is_nonempty_and_list_rows_supported(allowed):
    r=record(rows=[["600519","贵州茅台","2024-03-31",0]])
    assert fits(allowed,r)
    assert not fits(allowed,record(rows=[["600519","贵州茅台","2024-12-31",0]]))

def test_market_code_not_equivalent_by_just_integer_value():
    from agent_service.tools.akshare.active_scope import _ticker,_same_ticker
    assert _same_ticker(_ticker("00700"),_ticker("0700.HK"))
    assert not _same_ticker(_ticker("000700"),_ticker("0700.HK"))
    assert not _same_ticker(_ticker("SZ600519"),_ticker("SH600519"))

def test_explicit_nonnumeric_code_and_unrecognized_scope(allowed):
    # Checking an explicit symbol against arguments alone is insufficient.
    q="symbol=AAPL 2024年6月3日日线收盘"
    a={"symbol":"AAPL","period":"daily","start_date":"20240603","end_date":"20240603"}
    r={"股票代码":"AAPL","日期":"2024-06-03","收盘":102.37}
    assert fits(allowed,record(HISTORY,a,[r]),q,HISTORY,("收盘",))
    assert not fits(allowed,record(HISTORY,a,[{**r,"股票代码":"MSFT"}]),q,HISTORY,("收盘",))
    assert not fits(allowed,record(HISTORY,{**a,"symbol":"其他主体"},[r]),"symbol=其他主体 收盘",HISTORY,("收盘",))


def test_name_only_query_cannot_ignore_actual_symbol(allowed):
    a={"symbol":"600519","period":"daily","start_date":"20240603","end_date":"20240603"}
    r={"股票代码":"600519","股票简称":"贵州茅台","日期":"2024-06-03","收盘":102.37}
    q="贵州茅台2024年6月3日日线收盘"
    assert fits(allowed,record(HISTORY,a,[r]),q,HISTORY,("收盘",))
    assert not fits(allowed,record(HISTORY,{**a,"symbol":"000001"},[r]),q,HISTORY,("收盘",))
