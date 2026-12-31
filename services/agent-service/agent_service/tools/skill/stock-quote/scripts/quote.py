from agent_service.tools.financial_scripts.common import *
HIST={"A":"stock_zh_a_hist_em","HK":"stock_hk_hist_em","US":"stock_us_hist_em"}
A_FIELDS=("开盘","收盘","最高","最低","成交量","成交额","涨跌幅","涨跌额","振幅","换手率")
MARKET=choice("A","HK","US",default="A",desc="A股/港股/美股")
SYM=text("证券代码；美股东方财富历史需市场ID.代码，例如105.MSFT")
async def historical_quote(c,symbol,start_date,end_date=None,market="A",period="daily",adjust="",fields=None):
    code=ticker(symbol,market);start,end=interval(start_date,end_date)
    if market=="US" and "." not in code:raise ValueError("us_market_id_required")
    filters=[by_date(start,end,bind=start==end)]
    if market=="A":filters.append(by_code(code,bind=True))
    d=await collect(c,HIST[market],{"symbol":code,"start_date":start,"end_date":end,"period":period,"adjust":adjust},
                    filters,fields or (),stop_exact=start==end)
    return display(d,fields=fields)
async def order_book(c,symbol,side="sell",level=1,measure="price"):
    code=ticker(symbol);label=f"{side}_{level}"+("_vol" if measure=="volume" else "")
    d=await collect(c,"stock_bid_ask_em",{"symbol":code},[Filter(("item",),label)],("item","value"),stop_exact=True)
    out=display(d,fields=["item","value"]);out["units"]={"value":"元" if measure=="price" else "unknown"};return out
async def current_quote(c,symbol,fields=None):
    code=ticker(symbol);d=await collect(c,"stock_zh_a_spot_em",{},[by_code(code)],fields or (),stop_exact=True)
    return display(d,fields=fields)
SCRIPTS=(
 script("historical_quote","指定证券日/周/月历史行情；单日只传同一天；明确复权",{"symbol":SYM,"start_date":day(),"end_date":day(),"market":MARKET,"period":choice("daily","weekly","monthly",default="daily"),"adjust":choice("","qfq","hfq",default="",desc="空=不复权、qfq前、hfq后"),"fields":metrics(*A_FIELDS)},["symbol","start_date"],HIST.values(),historical_quote),
 script("order_book","A股五档盘口的买卖价格或数量，例如卖一价格 side=sell,level=1",{"symbol":SYM,"side":choice("buy","sell",default="sell"),"level":{"type":"integer","minimum":1,"maximum":5,"default":1},"measure":choice("price","volume",default="price")},["symbol"],["stock_bid_ask_em"],order_book),
 script("current_quote","A股实时快照最新价、成交量、市值等，按股票代码过滤",{"symbol":SYM,"fields":metrics("最新价","涨跌幅","涨跌额","今开","昨收","成交量","成交额","总市值","流通市值","市盈率-动态","市净率","最高","最低")},["symbol"],["stock_zh_a_spot_em"],current_quote))
