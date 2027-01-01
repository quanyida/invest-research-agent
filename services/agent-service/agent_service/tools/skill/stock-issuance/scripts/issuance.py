from agent_service.tools.financial_scripts.common import *
async def ipo_return(c,symbol,fields=None):
    code=ticker(symbol)
    return display(await collect(c,"stock_dxsyl_em",{},[by_code(code)],fields or (),stop_exact=True),fields=fields)
async def ipo_subscription(c,symbol,market="全部A股"):
    code=ticker(symbol)
    return display(await collect(c,"stock_ipo_ths",{"symbol":market},[by_code(code)],stop_exact=True))
SCRIPTS=(
 script("ipo_return","东方财富打新收益率表：发行价、发行规模、中签率和上市日期",{"symbol":text("股票代码"),"fields":metrics("发行价","最新价","网上-发行中签率","网下-配售中签率","总发行数量","首日涨幅","上市日期")},["symbol"],["stock_dxsyl_em"],ipo_return),
 script("ipo_subscription","同花顺新股申购与中签明细",{"symbol":text(),"market":choice("全部A股","沪市主板","深市主板","创业板","科创板","京市主板",default="全部A股")},["symbol"],["stock_ipo_ths"],ipo_subscription))
