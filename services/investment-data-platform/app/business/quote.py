from .common import *
HIST={"A":"stock_zh_a_hist_em","HK":"stock_hk_hist_em","US":"stock_us_hist_em"}
SPOT={"A":"stock_zh_a_spot_em","HK":"stock_hk_spot_em","US":"stock_us_spot_em"}
QUOTE_FIELDS={"open":"开盘","close":"收盘","high":"最高","low":"最低","volume":"成交量","amount":"成交额","change_pct":"涨跌幅","turnover":"换手率"}
def business_fields(fields,mapping):
    return list(dict.fromkeys(mapping.get(k,k) for k in fields)) if fields else None

A_FIELDS=("开盘","收盘","最高","最低","成交量","成交额","涨跌幅","涨跌额","振幅","换手率")
MARKET=choice("A","HK","US",default="A",desc="A股/港股/美股")
SYM=text("证券代码；美股 ticker 自动解析供应商标识，亦可传已知市场ID.代码")
def us_symbol_matches(raw,code):
    s=str(raw).strip().upper()
    if re.match(r"^\d+\.",code):return s==code
    if re.match(r"^\d+\.",s):s=s.split(".",1)[1]
    return s==code

@dataclass(frozen=True)
class USCode:
    wanted:str
    keys:tuple=("代码","股票代码","证券代码")
    kind:str="text"
    required:bool=True
    def match(self,row):
        values=[row[k] for k in self.keys if present(row.get(k))]
        return all(us_symbol_matches(v,self.wanted) for v in values) if values else not self.required

async def resolve_us_symbol(c,code):
    if re.match(r"^\d+\.",code):return code
    page=await c.read("stock_us_spot_em",{})
    if page.error or not page.metadata_verified:raise ValueError("us_symbol_resolution_failed")
    candidates={str(row["代码"]) for row,_ in page.rows if row.get("代码") and us_symbol_matches(row["代码"],code)}
    if len(candidates)!=1:raise ValueError("us_symbol_unresolved_or_ambiguous")
    return next(iter(candidates))

async def historical_quote(c,symbol,start_date,end_date=None,market="A",period="daily",adjust="",fields=None,source="eastmoney"):
    code=ticker(symbol,market);start,end=interval(start_date,end_date)
    if market=="US":code=await resolve_us_symbol(c,code)
    filters=[by_date(start,end,bind=start==end)]
    if market=="A":filters.append(by_code(code,bind=True))
    elif market=="HK":filters.append(bound_code(code))
    else:filters.append(USCode(code,required=False))
    names=business_fields(fields,QUOTE_FIELDS)
    d=await collect(c,HIST[market],{"symbol":code,"start_date":start,"end_date":end,"period":period,"adjust":adjust},
                    filters,names or (),order_by=("日期","date","交易日期"))
    result=display(d,fields=names);result["metric_fields"]={m:QUOTE_FIELDS.get(m,m) for m in (fields or [])};return result
async def order_book(c,symbol,side="sell",level=1,measure="price"):
    code=ticker(symbol);label=f"{side}_{level}"+("_vol" if measure=="volume" else "")
    d=await collect(c,"stock_bid_ask_em",{"symbol":code},[Filter(("item",),label)],("item","value"))
    out=display(d,fields=["item","value"]);out["units"]={"value":"元" if measure=="price" else "unknown"};return out
async def current_quote(c,symbol,fields=None,market="A",source="eastmoney"):
    code=ticker(symbol,market);mapping={"last_price":"最新价","volume":"成交量","amount":"成交额","change_pct":"涨跌幅",
      "open":"开盘价" if market=="US" else "今开","high":"最高价" if market=="US" else "最高",
      "low":"最低价" if market=="US" else "最低","previous_close":"昨收价" if market=="US" else "昨收"}
    names=business_fields(fields,mapping)
    if market=="US":code=await resolve_us_symbol(c,code);fl=USCode(code)
    else:fl=by_code(code)
    d=await collect(c,SPOT[market],{},[fl],names or ())
    result=display(d,fields=names);result["metric_fields"]={m:mapping.get(m,m) for m in fields or []};return result
SCRIPTS=(
 script("historical_quote","东方财富证券日/周/月历史行情；单日传同一天；收盘字段close或收盘，标识日期自动返回，明确复权",{"symbol":SYM,"start_date":day(),"end_date":day(),"market":MARKET,"source":choice("eastmoney",default="eastmoney"),"period":choice("daily","weekly","monthly",default="daily"),"adjust":choice("","qfq","hfq",default="",desc="空=不复权、qfq前、hfq后"),"fields":metrics(*A_FIELDS,*QUOTE_FIELDS)},["symbol","start_date"],[*HIST.values(),SPOT["US"]],historical_quote),
 script("order_book","A股五档盘口的买卖价格或数量，例如卖一价格 side=sell,level=1",{"symbol":SYM,"side":choice("buy","sell",default="sell"),"level":{"type":"integer","minimum":1,"maximum":5,"default":1},"measure":choice("price","volume",default="price")},["symbol"],["stock_bid_ask_em"],order_book),
 script("current_quote","A/H/美股最新可得行情快照，按证券代码过滤；可能有交易所延迟",{"symbol":SYM,"market":MARKET,"source":choice("eastmoney",default="eastmoney"),"fields":metrics("last_price","open","high","low","previous_close","volume","amount","change_pct","最新价","涨跌幅","涨跌额","今开","昨收","成交量","成交额","总市值","流通市值","市盈率-动态","市净率","最高","最低")},["symbol"],SPOT.values(),current_quote))
