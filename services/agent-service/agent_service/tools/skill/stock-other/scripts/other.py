from agent_service.tools.financial_scripts.common import *
async def technical_breakout(c,symbol,window="创月新高",fields=None):
    code=ticker(symbol)
    return display(await collect(c,"stock_rank_cxg_ths",{"symbol":window},[by_code(code)],fields or (),stop_exact=True),fields=fields)
SCRIPTS=(script("technical_breakout","同花顺技术选股创新高名单：前期高点/日期，指定月、半年、一年或历史新高",{"symbol":text("A股代码"),"window":choice("创月新高","半年新高","一年新高","历史新高",default="创月新高"),"fields":metrics("前期高点","前期高点日期","最新价","换手率","涨跌幅")},["symbol"],["stock_rank_cxg_ths"],technical_breakout),)
