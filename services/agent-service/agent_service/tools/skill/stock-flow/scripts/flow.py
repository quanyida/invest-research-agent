from agent_service.tools.financial_scripts.common import *
async def connect_holdings(c,symbol,direction,start_date,end_date=None,fields=None):
    start,end=interval(start_date,end_date);code=ticker(symbol,"HK" if direction=="南向持股" else "A")
    data=await collect(c,"stock_hsgt_stock_statistics_em",{"symbol":direction,"start_date":start,"end_date":end},
                       [by_code(code),by_date(start,end,("持股日期",))],fields or (),stop_exact=start==end)
    return display(data,fields=fields)
async def connect_flow(c,direction,start_date,end_date=None,fields=None):
    start,end=interval(start_date,end_date)
    data=await collect(c,"stock_hsgt_hist_em",{"symbol":direction},[by_date(start,end)],fields or (),stop_exact=start==end)
    return display(data,fields=fields)
async def exchange_rate(c,date,side="buy"):
    day=require_day(date);field="参考汇率买入价" if side=="buy" else "参考汇率卖出价"
    data=await collect(c,"stock_sgt_reference_exchange_rate_szse",{},[by_date(day,day,("适用日期",)),Filter(("货币种类",),"港币")],[field],stop_exact=True)
    return display(data,fields=[field])
async def individual_flow(c,symbol,start_date,end_date=None,fields=None):
    code=a_prefixed(symbol);start,end=interval(start_date,end_date)
    data=await collect(c,"stock_fund_flow_individual_hist_em",{"symbol":code[2:],"market":code[:2].lower()},[by_date(start,end)],fields or (),stop_exact=start==end)
    return display(data,fields=fields)
SCRIPTS=(
 script("connect_holdings","沪深港通每日个股持股统计（南向港股、北向A股），含当日收盘价",{"symbol":text("证券代码"),"direction":choice("南向持股","北向持股","沪股通持股","深股通持股"),"start_date":day(),"end_date":day(),"fields":metrics("当日收盘价","当日涨跌幅","持股数量","持股市值","持股数量占发行股百分比")},["symbol","direction","start_date"],["stock_hsgt_stock_statistics_em"],connect_holdings),
 script("connect_flow","沪深港通历史成交净买额和资金流向（方向严格区分）",{"direction":choice("北向资金","沪股通","深股通","南向资金","港股通沪","港股通深"),"start_date":day(),"end_date":day(),"fields":metrics("当日成交净买额","买入成交额","卖出成交额","当日资金流入","当日余额","历史累计净买额","持股市值")},["direction","start_date"],["stock_hsgt_hist_em"],connect_flow),
 script("exchange_rate","深交所深港通港股通参考汇率，指定适用日及买/卖方向",{"date":day(),"side":choice("buy","sell",default="buy")},["date"],["stock_sgt_reference_exchange_rate_szse"],exchange_rate),
 script("individual_flow","A股个股历史资金流，按日期筛选",{"symbol":text("A股代码"),"start_date":day(),"end_date":day(),"fields":{"type":"array","maxItems":12,"items":text("实际资金流字段")}},["symbol","start_date"],["stock_fund_flow_individual_hist_em"],individual_flow))
