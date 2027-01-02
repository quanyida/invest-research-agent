"""Same business request across providers, with exact source evidence and scope."""
import hashlib
import json

import pytest
from pydantic import ValidationError
from app.business.contracts import FAMILIES,native_request_type
from app.business.query import execute
from app.data import DataError

class Data:
    def __init__(self, rows):
        self.rows=rows;self.calls=[]
    def snapshot(self,name,params,mode):
        self.calls.append((name,params,mode))
        if name not in self.rows:raise DataError("UPSTREAM_FAILURE","fixture source failed")
        rows=self.rows[name]
        return {"meta":{"cache":{"hit":False},"snapshot_id":hashlib.sha256(json.dumps(rows,sort_keys=True).encode()).hexdigest(),
                        "parameters":params,"interface":name,"retrieved_at":"2027-01-01T00:00:00Z"},
                "source":{"interface":name},"quality":{"status":"valid","warnings":[]},"data":{"type":"table","rows":rows}}

def invoke(data,endpoint,view,query,**options):
    model=native_request_type(endpoint).model_validate({"view":view,**query})
    args=model.model_dump(exclude_unset=True);args.pop("view")
    return execute(data,endpoint,FAMILIES[endpoint][view].spec,args,**options)

@pytest.mark.parametrize("source,interface,column,symbol,period",[
    ("auto","stock_zh_a_hist_em","收盘","600519",True),
    ("sina","stock_zh_a_hist_sina","close","sh600519",True),
    ("tencent","stock_zh_a_hist_tx","close","sh600519",False)])
def test_same_daily_contract_maps_exact_source(source,interface,column,symbol,period):
    rows=[{"日期":"2024-09-29",column:99},{"日期":"2024-09-30",column:42},{"日期":"2024-10-01",column:98}]
    data=Data({interface:rows})
    q={"symbol":"600519","market":"A","source":source,"start_date":"20240930","end_date":"20240930",
       "frequency":"day","adjustment":"forward","fields":["close"]}
    got=invoke(data,"get_quotes","history",q)
    params={"symbol":symbol,"start_date":"20240930","end_date":"20240930","adjust":"qfq"}
    if period:params["period"]="daily"
    assert data.calls==[(interface,params,"normal")]
    assert got["result"]["records"][0]["values"]=={column:42}
    assert got["parts"][0]["envelope"]["data"]["source_row_indices"]==[1]

def test_explicit_source_failure_is_not_hidden_by_different_provider():
    data=Data({"stock_zh_a_hist_em":[{"日期":"2024-09-30","收盘":42}]})
    q={"symbol":"600519","source":"sina","start_date":"20240930","fields":["close"]}
    got=invoke(data,"get_quotes","history",q)
    assert [c[0] for c in data.calls]==["stock_zh_a_hist_sina"]
    assert got["result"]["status"]=="failed" and not got["parts"]

@pytest.mark.parametrize("source,interface,column",[
    ("eastmoney","stock_board_concept_hist_em","收盘"),("ths","stock_board_concept_index_ths","收盘价")])
def test_same_board_history_contract(source,interface,column):
    data=Data({interface:[{"日期":"2024-09-30",column:42},{"日期":"2024-10-01",column:99}]})
    got=invoke(data,"get_board_quotes","history",{"kind":"concept","board":"绿色电力","source":source,
                 "start_date":"20240930","frequency":"day","fields":["close"]})
    assert data.calls[0][0]==interface
    assert got["result"]["records"][0]["values"]=={column:42}
    assert got["result"]["page"]["total_rows"]==1

@pytest.mark.parametrize("source,interface,timefield,valuefield",[
    ("eastmoney","stock_zh_a_hist_min_em","时间","收盘"),
    ("sina","stock_zh_a_hist_min_sina","day","close")])
def test_minute_time_and_security_filter_precedes_pagination(source,interface,timefield,valuefield):
    rows=[{timefield:"2024-09-30T10:05:00",valuefield:43},{"股票代码":"001270",timefield:"2024-09-30T10:01:00",valuefield:999},
          {timefield:"2024-09-30 09:59:00",valuefield:99},{timefield:"2024-09-30T10:00:00",valuefield:42},
          {timefield:"2024-10-01 10:00:00",valuefield:98},{valuefield:97}]
    data=Data({interface:rows})
    q={"symbol":"600519","source":source,"start_at":"2024-09-30 10:00:00","end_at":"2024-09-30 10:05:00",
       "frequency":"5","adjustment":"none","fields":["close"]}
    first=invoke(data,"get_quotes","minute_bars",q,limit=1)
    assert first["result"]["records"][0]["values"]=={valuefield:42}
    assert first["result"]["page"]["total_rows"]==2 and first["result"]["page"]["next_offset"]==1
    assert first["parts"][0]["envelope"]["data"]["source_row_indices"]==[3]
    second=invoke(data,"get_quotes","minute_bars",q,offset=1,limit=1)
    assert second["result"]["records"][0]["values"]=={valuefield:43}

def test_trade_date_selects_trade_detail_not_minute_bars():
    data=Data({"stock_intraday_sina":[{"symbol":"sh600519","ticktime":"10:01:00","price":42}],
               "stock_zh_a_tick_tx":[{"成交时间":"10:01:00","成交价格":43}]})
    q={"symbol":"600519","trade_date":"20240930","fields":["price"]}
    got=invoke(data,"get_trade_ticks","transactions",q)
    assert data.calls==[("stock_intraday_sina",{"symbol":"sh600519","date":"20240930"},"normal")]
    assert got["result"]["records"][0]["values"]=={"price":42}
    got=invoke(data,"get_trade_ticks","transactions",{"symbol":"600519","fields":["成交价格"]})
    assert data.calls[-1][0]=="stock_zh_a_tick_tx"
    assert got["result"]["records"][0]["values"]=={"成交价格":43}

def test_same_company_statement_contract_preserves_scope_and_raw_metric():
    data=Data({"stock_profit_sheet_by_report_em":[{"SECURITY_CODE":"600519","REPORT_DATE":"2024-09-30","PARENT_NETPROFIT":42}],
               "stock_profit_sheet_ths":[{"report_date":"2024-09-30","metric_name":"净利润","value":99},
                                        {"report_date":"2023-09-30","metric_name":"归母净利润","value":98},
                                        {"report_date":"2024-09-30","metric_name":"归母净利润","value":43}]})
    q={"symbol":"600519","statement":"income","start_date":"20240930"}
    normal=invoke(data,"get_financial_statements","company_history",{**q,"fields":["net_profit_parent"]})
    other=invoke(data,"get_financial_statements","company_history",{**q,"source":"ths","metric_name":"归母净利润","fields":["value"]})
    assert normal["result"]["records"][0]["values"]=={"PARENT_NETPROFIT":42}
    assert other["result"]["records"][0]["values"]=={"value":43}
    assert other["parts"][0]["envelope"]["data"]["source_row_indices"]==[2]
    assert data.calls==[("stock_profit_sheet_by_report_em",{"symbol":"SH600519"},"normal"),
                        ("stock_profit_sheet_ths",{"symbol":"600519","indicator":"按报告期"},"normal")]

@pytest.mark.parametrize("endpoint,query",[
 ("get_quotes",{"view":"history","symbol":"600519","source":"tencent","start_date":"20240930","frequency":"week"}),
 ("get_quotes",{"view":"history","symbol":"MSFT","market":"US","source":"sina","start_date":"20240930","adjustment":"backward"}),
 ("get_quotes",{"view":"history","symbol":"600519","source":"sina","start_date":"20240930","adjustment":"forward_factor","fields":["close"]}),
 ("get_quotes",{"view":"minute_bars","symbol":"600519","start_at":"2024-09-30 10:00:00","end_at":"2024-09-30 10:05:00","frequency":"1","adjustment":"forward"}),
 ("get_quotes",{"view":"minute_bars","symbol":"MSFT","market":"US","start_at":"2024-09-30 10:00:00","end_at":"2024-09-30 10:05:00","frequency":"5"}),
 ("get_board_quotes",{"view":"history","kind":"industry","board":"酿酒","source":"ths","start_date":"20240930","frequency":"week"}),
 ("get_trade_ticks",{"view":"transactions","symbol":"600519","source":"eastmoney","trade_date":"20240930"}),
 ("get_financial_statements",{"view":"company_history","symbol":"600519","statement":"income","source":"ths","period_basis":"single_quarter"}),
 ("get_financial_statements",{"view":"company_history","symbol":"600519","statement":"income","report_scope":"parent"}),
 ("get_financial_statements",{"view":"company_history","symbol":"600519","statement":"income","source":"sina","listing_status":"delisted"})
])
def test_incompatible_semantic_request_rejected_before_provider(endpoint,query):
    with pytest.raises(ValidationError):native_request_type(endpoint).model_validate(query)

def test_public_view_boundaries_have_no_old_umbrella_routes():
    assert "get_trade_events" not in FAMILIES
    assert {"get_dragon_tiger","get_block_trades","get_share_pledges","get_restricted_share_unlocks",
            "get_board_quotes","get_investor_relations","get_market_valuation"}<=set(FAMILIES)
    assert "alternative_bars" not in FAMILIES["get_quotes"]
    assert "statement_alternatives" not in FAMILIES["get_financial_statements"]
    assert "board_series" not in FAMILIES["get_board_quotes"]
    assert "ipo_subscription" in FAMILIES["get_issuance"] and "ipo_subscription" not in FAMILIES["get_corporate_events"]
    assert "schedule" in FAMILIES["get_market_calendar"] and "schedule" not in FAMILIES["get_earnings_updates"]


@pytest.mark.parametrize("exchange,rate_type,name,field",[
 ("SH","reference","stock_sgt_reference_exchange_rate_sse","参考汇率买入价"),
 ("SZ","reference","stock_sgt_reference_exchange_rate_szse","参考汇率买入价"),
 ("SH","settlement","stock_sgt_settlement_exchange_rate_sse","买入结算汇兑比率"),
 ("SZ","settlement","stock_sgt_settlement_exchange_rate_szse","买入结算汇兑比率")])
def test_exchange_rate_same_contract_no_reference_settlement_or_currency_mix(exchange,rate_type,name,field):
    data=Data({name:[{"适用日期":"2024-06-03","货币种类":"港币",field:0.91},
                     {"适用日期":"2024-06-03","货币种类":"美元",field:7.2},
                     {"适用日期":"2024-06-04","货币种类":"港币",field:0.92}]})
    result=invoke(data,"get_exchange_rates","rates",{"exchange":exchange,"rate_type":rate_type,
                   "date":"20240603","side":"buy"})
    assert data.calls==[(name,{},"normal")]
    assert result["result"]["records"][0]["values"]=={field:0.91}
    assert result["result"]["page"]["total_rows"]==1
    assert result["parts"][0]["envelope"]["data"]["source_row_indices"]==[0]

def test_canonical_direction_and_market_translate_without_provider_parameter_exposure():
    data=Data({"stock_hsgt_hist_em":[{"日期":"2024-06-03","当日成交净买额":42}],
               "stock_a_gxl_lg":[{"日期":"2024-06-03","股息率":43}]})
    result=invoke(data,"get_capital_flow","connect",{"direction":"north","market":"AH","source":"eastmoney",
                  "start_date":"20240603","fields":["当日成交净买额"]})
    assert data.calls[0]==("stock_hsgt_hist_em",{"symbol":"北向资金"},"normal")
    assert result["result"]["records"][0]["values"]=={"当日成交净买额":42}
    result=invoke(data,"get_market_valuation","market_dividend_yield",{"market":"SH","start_date":"20240603"})
    assert data.calls[1]==("stock_a_gxl_lg",{"symbol":"上证A股"},"normal")
    assert result["result"]["records"][0]["values"]["股息率"]==43


@pytest.mark.parametrize("direction,symbol,raw,market",[("south","00700","南向持股","HK"),("north","600519","北向持股","A")])
def test_connect_holdings_canonical_schema_and_provider_direction_agree(direction,symbol,raw,market):
    data=Data({"stock_hsgt_stock_statistics_em":[{"股票代码":symbol,"持股日期":"2026-11-12","当日收盘价":128.44}]})
    q={"symbol":symbol,"direction":direction,"market":market,"source":"eastmoney",
       "start_date":"20261112","fields":["当日收盘价"]}
    result=invoke(data,"get_connect_holdings","holdings",q)
    assert data.calls==[("stock_hsgt_stock_statistics_em",{"symbol":raw,"start_date":"20261112","end_date":"20261112"},"normal")]
    assert result["result"]["records"][0]["values"]=={"当日收盘价":128.44}
    assert result["parts"][0]["envelope"]["data"]["rows"][0]["股票代码"]==symbol
    inconsistent={**q,"market":"A" if market=="HK" else "HK"}
    # The same illegal combination is now rejected by the wire model
    # before calling the provider, while the direct execution still rejects it.
    with pytest.raises(ValidationError):invoke(data,"get_connect_holdings","holdings",inconsistent)
    with pytest.raises(DataError):execute(data,"get_connect_holdings",FAMILIES["get_connect_holdings"]["holdings"].spec,inconsistent)
    assert len(data.calls)==1
