from agent_service.tools.financial_scripts.common import *
async def shareholder_count(c,symbol,date):
    code=ticker(symbol);d=require_day(date)
    return display(await collect(c,"stock_zh_a_gdhs",{"symbol":d},[by_code(code)],stop_exact=True))
async def holder_statistics(c,date,holder=None):
    d=require_day(date);fl=[Filter(("股东名称",),holder)] if holder else []
    return display(await collect(c,"stock_gdfx_holding_statistics_em",{"date":d},fl,stop_exact=bool(holder)))
SCRIPTS=(
 script("shareholder_count","查询指定日期股东户数及变化",{"symbol":text("A股代码"),"date":day()},["symbol","date"],["stock_zh_a_gdhs"],shareholder_count),
 script("holder_statistics","指定报告期十大股东持股统计，不混同沪深港通个股持股",{"date":day(),"holder":text("股东名称，可选")},["date"],["stock_gdfx_holding_statistics_em"],holder_statistics))
