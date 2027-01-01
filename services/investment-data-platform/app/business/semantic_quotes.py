"""Semantic quote and trade-detail contracts, independent of AKShare arguments.

The exact provider routes remain deployment-owned. A source override never
changes the requested granularity, adjustment, security or time window.
Returned cells and units remain the original provider evidence.
"""
from . import quote, consolidated
from .common import *
from ..data import DataError

def _variants(endpoint,view):
    return {v.interface:v for g,vs in consolidated.GROUPS.items() if g[1:3]==(endpoint,view) for v in vs}

BARS=_variants("get_quotes","alternative_bars")
TRADES=_variants("get_trade_ticks","intraday_trades")
# Explicit compatibility table, not a fuzzy provider match/fallback.
BAR_ROUTE={
    ("A","sina","stock"):"stock_zh_a_hist_sina",
    ("A","tencent","stock"):"stock_zh_a_hist_tx",
    ("STAR","sina","stock"):"stock_zh_kcb_hist_sina",
    ("STAR","sina","cdr"):"stock_zh_a_cdr_hist_sina",
    ("B","sina","stock"):"stock_zh_b_hist_sina",
    ("AH","tencent","stock"):"stock_zh_ah_daily_tx",
    ("US","sina","stock"):"stock_us_hist_sina",
    ("HK","sina","stock"):"stock_hk_hist_sina",
}
FREQ={"day":"daily","week":"weekly","month":"monthly"}
ADJUST={"none":"","forward":"qfq","backward":"hfq","forward_factor":"qfq-factor","backward_factor":"hfq-factor"}
AUTO_SOURCE={"A":"eastmoney","HK":"eastmoney","US":"eastmoney","STAR":"sina","B":"sina","AH":"tencent"}
DATE_LABELS=("date","日期","交易日期","交易日","datetime","时间")
FIELDS={"type":"array","minItems":1,"maxItems":12,"uniqueItems":True,
        "items":text("业务指标或真实原始字段名",120),
        "description":"优先 open/high/low/close/volume/amount/turnover；保留原始值和单位，不混合复权或成交量口径"}

def _invalid(detail):raise DataError("INVALID_ARGUMENTS",detail)

def history_plan(symbol,start_date,end_date=None,market="A",source="auto",frequency="day",
                 adjustment="none",instrument="stock",fields=None):
    a,b=interval(start_date,end_date)
    if instrument=="cdr" and market=="A":market="STAR"
    if market=="STAR":
        code=ticker(symbol)
        if not code.startswith(("688","689")):_invalid("STAR requires a STAR/CDR security code")
        if instrument=="cdr" and not code.startswith("689"):_invalid("CDR requires a CDR security code")
    elif instrument!="stock":_invalid("CDR is supported only in the STAR market")
    source=("sina" if adjustment.endswith("_factor") and market in {"A","B","HK","STAR"} else AUTO_SOURCE[market]) if source=="auto" else source
    if source=="eastmoney" and market in quote.HIST and instrument=="stock":
        if adjustment not in {"none","forward","backward"}:_invalid("Eastmoney does not expose adjustment factors")
        # The existing strict single-security query resolves US market IDs.
        ticker(symbol,market)
        return source,market,a,b,None,None
    name=BAR_ROUTE.get((market,source,instrument))
    if not name:_invalid("Selected provider does not support this market/instrument")
    v=BARS[name]
    keys={binding.key for binding in v.bindings}
    if "frequency" not in keys and frequency!="day":_invalid("Selected provider only supports daily bars")
    if "adjustment" not in keys and adjustment!="none":_invalid("Selected provider cannot apply this adjustment")
    # Pinned US Sina docs expose unadjusted and forward-adjusted prices only.
    if name=="stock_us_hist_sina" and adjustment not in {"none","forward"}:
        _invalid("US Sina supports unadjusted or forward-adjusted bars only")
    if adjustment.endswith("_factor") and frequency!="day":_invalid("Adjustment factor series must use daily frequency")
    if adjustment.endswith("_factor") and fields and any(f in quote.QUOTE_FIELDS or f in quote.A_FIELDS for f in fields):
        _invalid("Adjustment factor series is not an OHLC price series")
    inputs={"symbol":symbol,"start_date":a,"end_date":b,"frequency":frequency,"adjustment":adjustment,
            "year_from":a[:4],"year_to":b[:4]}
    q={"kind":v.kind,"source":v.source,"market":v.market,**{k:inputs[k] for k in keys if k}}
    # Reuse the pinned route's real argument transformations and strict enums.
    params=consolidated._request(v,q)
    return source,market,a,b,v,params

def _history_fields(interface,fields):
    if not fields:return None,{}
    available={f["name"] for f in catalog()[interface].get("response_fields",[])}
    # Resolve known semantic field aliases only if actually declared by that source.
    mapping={}
    reverse={v:k for k,v in quote.QUOTE_FIELDS.items()} | {v+"价":k for k,v in quote.QUOTE_FIELDS.items() if k in {"open","high","low","close"}}
    for f in fields:
        semantic=reverse.get(f,f)
        if semantic in quote.QUOTE_FIELDS:
            candidates=(semantic,quote.QUOTE_FIELDS[semantic],quote.QUOTE_FIELDS[semantic]+"价")
            mapping[f]=next((k for k in candidates if k in available),f)
        else:mapping[f]=f
    return list(dict.fromkeys(mapping.values())),mapping

async def history(c,**query):
    source,market,a,b,v,params=history_plan(**query)
    frequency=query.get("frequency","day");adjustment=query.get("adjustment","none");fields=query.get("fields")
    if v is None:
        result=await quote.historical_quote(c,query["symbol"],a,b,market=market,
                                            period=FREQ[frequency],adjust=ADJUST[adjustment],fields=fields)
    else:
        names,mapping=_history_fields(v.interface,fields)
        # Where dates are not provider inputs (Sina HK/US/STAR and Tencent AH
        # year ranges), enforce the actual date column locally. Never infer a date
        # from a wide/undated response. Exact daily provider query may retain a
        # one-row unverified result under the existing evidence contract.
        bound=("start_date" in params and "end_date" in params and a==b)
        filters=[consolidated.SecurityFilter(query["symbol"],v.market,True),
                 by_date(a,b,DATE_LABELS,bind=bound)]
        data=await collect(c,v.interface,params,filters,names or (),order_by=DATE_LABELS)
        result=display(data,fields=names)
        result["metric_fields"]=mapping
    result.update(provider=source,market=market,frequency=frequency,adjustment=adjustment,
                  query_scope={"symbol":query["symbol"],"start_date":a,"end_date":b,
                               "instrument":query.get("instrument","stock")})
    return result

HISTORY=script("historical_quote",
    "证券历史行情：同一套参数跨东方财富、新浪、腾讯。source缺省由市场和证券类型选择；指定来源不替换。频率day/week/month，adjustment=none/forward/backward；factor仅支持有因子序列的来源，不能当作OHLC。日期范围统一在中台校验和过滤。各来源原始数值及计量单位保留。",
    {"symbol":text("证券代码"),"market":choice(*AUTO_SOURCE,default="A"),"source":choice("auto","eastmoney","sina","tencent",default="auto"),
     "start_date":day(),"end_date":day(),"frequency":choice(*FREQ,default="day"),
     "adjustment":choice(*ADJUST,default="none"),"instrument":choice("stock","cdr",default="stock"),"fields":FIELDS},
    ["symbol","start_date"],[*quote.HIST.values(),quote.SPOT["US"],*BARS],history)

def ticks_plan(symbol,source="auto",trade_date=None,fields=None):
    code=a_prefixed(symbol)
    if source=="auto":source="sina" if trade_date else "tencent"
    if source=="sina":
        if not trade_date:_invalid("Sina trade detail requires trade_date")
        d=require_day(trade_date)
        return source,"stock_intraday_sina",{"symbol":code.lower(),"date":d},d
    if trade_date:_invalid("Selected source is latest-session only; use Sina for a specified trade_date")
    if source=="eastmoney":return source,"stock_intraday_em",{"symbol":code[2:]},None
    if source=="tencent":return source,"stock_zh_a_tick_tx",{"symbol":code.lower()},None
    _invalid("Unsupported trade detail source")

async def ticks(c,**query):
    source,name,params,d=ticks_plan(**query)
    code=query["symbol"]
    filters=[consolidated.SecurityFilter(code,"A",True)]
    if d:filters.append(BoundDate(("交易日","交易日期","date","日期"),(d,d),"date"))
    fields=query.get("fields")
    result=display(await collect(c,name,params,filters,fields or (),identity_fields=("成交时间","时间","ticktime","name")),fields=fields)
    result.update(provider=source,business_kind="trade_detail",
                  detail_granularity="provider_trade_records_not_minute_bars",
                  query_scope={"symbol":code,"trade_date":d or "latest_session"})
    return result

TICKS=script("trade_ticks",
    "A股逐笔/分时成交记录，非分钟K线。指定trade_date默认新浪；不指定日期默认腾讯最近交易日，也可明确东方财富最近交易日。保留各来源的成交时间、价格、手数/股数及方向原始口径。",
    {"symbol":text("A股代码"),"trade_date":day(),"source":choice("auto","sina","tencent","eastmoney",default="auto"),"fields":consolidated.FIELDS},
    ["symbol"],["stock_zh_a_tick_tx",*TRADES],ticks)

# Board bars use the same semantic frequency/adjustment vocabulary. Unlike
# stock trades, index points never imply a share price. Minute board providers
# only expose recent data; an optional requested date range is filtered locally.
BOARD_VARIANTS=_variants("get_board_quotes","board_series")
BOARD_DAILY={("concept","ths"):"stock_board_concept_index_ths",
             ("industry","ths"):"stock_board_industry_index_ths",
             ("concept","eastmoney"):"stock_board_concept_hist_em",
             ("industry","eastmoney"):"stock_board_industry_hist_em"}
BOARD_MINUTE={"concept":"stock_board_concept_hist_min_em","industry":"stock_board_industry_hist_min_em"}
MIN_FREQ=("1","5","15","30","60")
BOARD_DATE_LABELS=(*DATE_LABELS,"日期时间")

def board_plan(kind,board,start_date=None,end_date=None,frequency="day",adjustment="none",source="auto",fields=None):
    minute=frequency in MIN_FREQ
    if source=="auto":
        source="ths" if kind=="concept" and frequency=="day" and adjustment=="none" else "eastmoney"
    if end_date and not start_date:_invalid("end_date requires start_date")
    a,b=interval(start_date,end_date) if start_date else (None,None)
    if minute:
        if source!="eastmoney" or adjustment!="none":_invalid("Board minute series is Eastmoney recent unadjusted data")
        return source,BOARD_MINUTE[kind],{"symbol":board,"period":frequency},a,b
    if not a:_invalid("Historical board bars require start_date")
    if source=="ths":
        if frequency!="day" or adjustment!="none":_invalid("THS board series is daily and does not expose adjustments")
        raw={"symbol":board,"start_date":a,"end_date":b}
    else:
        raw={"symbol":board,"start_date":a,"end_date":b,
             "period":FREQ[frequency] if kind=="concept" else {"day":"日k","week":"周k","month":"月k"}[frequency],
             "adjust":ADJUST[adjustment]}
    return source,BOARD_DAILY[(kind,source)],raw,a,b

async def board_history(c,**q):
    source,name,params,a,b=board_plan(**q)
    fields=q.get("fields");names,mapping=_history_fields(name,fields)
    filters=[by_date(a,b,BOARD_DATE_LABELS,bind=(a==b and "start_date" in params))] if a else []
    data=await collect(c,name,params,filters,names or (),order_key=lambda row:next((str(row[k]) for k in BOARD_DATE_LABELS if present(row.get(k))),""))
    result=display(data,fields=names)
    result.update(provider=source,business_kind=q["kind"],frequency=q.get("frequency","day"),
                  adjustment=q.get("adjustment","none"),metric_fields=mapping,
                  query_scope={"board":q["board"],"start_date":a,"end_date":b,"recent_only":q.get("frequency","day") in MIN_FREQ})
    return result

BOARD_HISTORY=script("board_history",
    "概念/行业板块指数历史行情，统一board/kind/frequency/adjustment。日/周/月线必须指定日期范围；THS仅日线且无复权选择，东方财富支持日/周/月。1/5/15/30/60分钟仅东方财富近期未复权数据，可限定日期并过滤；不可当作个股价格。source=auto按已支持能力选择，指定供应商不替换。",
    {"kind":choice("concept","industry"),"board":text("板块名称或供应商已确认的板块代码"),"source":choice("auto","eastmoney","ths",default="auto"),
     "start_date":day(),"end_date":day(),"frequency":choice(*FREQ,*MIN_FREQ,default="day"),
     "adjustment":choice("none","forward","backward",default="none"),"fields":FIELDS},
    ["kind","board"],[*BOARD_DAILY.values(),*BOARD_MINUTE.values()],board_history)

MIN_VARIANTS=_variants("get_quotes","minute_bars")
MINUTES_ROUTE={("A","eastmoney"):"stock_zh_a_hist_min_em",("A","sina"):"stock_zh_a_hist_min_sina",
               ("B","sina"):"stock_zh_b_hist_min_sina",("HK","eastmoney"):"stock_hk_hist_min_em",
               ("US","eastmoney"):"stock_us_hist_min_em"}
TIMESTAMP_LABELS=("时间","日期时间","day","datetime","date")

def _timestamp(text_value):
    # Provider normalization may serialize pandas timestamps using ISO T.
    val=str(text_value)
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?",val):
        raise ValueError("Expected exchange-local timestamp")
    return datetime.fromisoformat(val)

@dataclass(frozen=True)
class TimestampRange:
    a:str
    b:str
    keys:tuple=TIMESTAMP_LABELS
    kind:str="timestamp"
    def match(self,row):
        vals=[row[k] for k in self.keys if present(row.get(k))]
        if not vals:return False
        try:
            parsed=[];dates=[]
            for val in vals:
                if re.fullmatch(r"\d{4}-\d{2}-\d{2}|\d{8}",str(val)):
                    dates.append(date_key(val))
                else:parsed.append(_timestamp(val))
            return bool(parsed) and all(_timestamp(self.a)<=t<=_timestamp(self.b) for t in parsed) and all(
                d==t.strftime("%Y%m%d") for d in dates for t in parsed)
        except ValueError:return False

def minute_plan(symbol,start_at,end_at,frequency="1",adjustment="none",market="A",source="auto",fields=None):
    a,b=_timestamp(start_at),_timestamp(end_at)
    if a>b:_invalid("Reversed minute range")
    if source=="auto":source="sina" if market=="B" else "eastmoney"
    name=MINUTES_ROUTE.get((market,source))
    if not name:_invalid("Selected source does not supply minute bars for this market")
    if market=="US" and (frequency!="1" or adjustment!="none"):_invalid("US Eastmoney minute series is unadjusted one-minute data")
    if source=="eastmoney" and frequency=="1" and adjustment!="none":_invalid("One-minute Eastmoney data does not support adjusted prices")
    v=MIN_VARIANTS[name]
    inputs={"symbol":symbol,"frequency":frequency,"adjustment":adjustment,"start_at":start_at,"end_at":end_at}
    raw_query={"kind":v.kind,"source":v.source,"market":v.market,
               **{b.key:inputs[b.key] for b in v.bindings if b.key}}
    if market=="US":
        # The real US ticker-to-provider-ID resolution occurs in actual execution.
        ticker(symbol,"US")
    else:consolidated._request(v,raw_query)
    return source,v,raw_query

async def minutes(c,**q):
    source,v,raw_query=minute_plan(**q)
    if v.market=="US":
        raw_query["symbol"]=await quote.resolve_us_symbol(c,ticker(q["symbol"],"US"))
    params=consolidated._request(v,raw_query)
    names,mapping=_history_fields(v.interface,q.get("fields"))
    filters=[consolidated.SecurityFilter(raw_query["symbol"],v.market,True),TimestampRange(q["start_at"],q["end_at"])]
    data=await collect(c,v.interface,params,filters,names or (),order_key=lambda row:next((str(row[k]).replace("T"," ") for k in TIMESTAMP_LABELS if present(row.get(k)) and len(str(row[k]))>=19),""))
    result=display(data,fields=names)
    result.update(provider=source,market=v.market,frequency=q.get("frequency","1"),adjustment=q.get("adjustment","none"),
                  metric_fields=mapping,query_scope={k:q[k] for k in ("symbol","start_at","end_at")})
    return result

TS=text("交易所当地时间 YYYY-MM-DD HH:MM:SS",19)
TS["pattern"]=r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$"
MINUTES=script("minute_bars",
    "证券分钟K线：统一起止交易所当地时间、frequency=1/5/15/30/60与adjustment；源支持不同，不支持时拒绝。东方财富1分钟不复权，美国东方财富仅1分钟。新浪为近期数据，不支持远期历史保证，返回后严格按时间过滤。逐笔成交另用get_trade_ticks。",
    {"symbol":text("证券代码（美股ticker自动解析）"),"market":choice("A","B","HK","US",default="A"),
     "source":choice("auto","eastmoney","sina",default="auto"),"start_at":TS,"end_at":TS,
     "frequency":choice(*MIN_FREQ,default="1"),"adjustment":choice("none","forward","backward",default="none"),"fields":FIELDS},
    ["symbol","start_at","end_at"],[*MINUTES_ROUTE.values(),quote.SPOT["US"]],minutes)

@dataclass(frozen=True)
class ClockRange:
    a:str
    b:str
    keys:tuple=("时间","日期时间")
    kind:str="clock"
    def match(self,row):
        vals=[str(row[k]) for k in self.keys if present(row.get(k))]
        if not vals:return False
        try:
            times=[_timestamp(v).strftime("%H:%M:%S") if len(v)>=19 else datetime.strptime(v,"%H:%M:%S").strftime("%H:%M:%S") for v in vals]
            return all(self.a<=v<=self.b for v in times)
        except ValueError:return False

async def premarket(c,symbol,time_from,time_to,fields=None):
    v=MIN_VARIANTS["stock_zh_a_hist_pre_min_em"]
    q={"kind":"pre_market","source":"eastmoney","market":"A","symbol":symbol,
       "time_from":time_from,"time_to":time_to}
    params=consolidated._request(v,q)
    names,mapping=_history_fields(v.interface,fields)
    data=await collect(c,v.interface,params,[consolidated.SecurityFilter(symbol,"A",True),ClockRange(time_from,time_to)],names or ())
    result=display(data,fields=names)
    result.update(provider="eastmoney",business_kind="latest_pre_market",metric_fields=mapping,
                  query_scope={"symbol":symbol,"time_from":time_from,"time_to":time_to,"trade_date":"latest_available"})
    return result

CLOCK=text("最新交易日时刻 HH:MM:SS",8)
CLOCK["pattern"]=r"^\d{2}:\d{2}:\d{2}$"
PREMARKET=script("premarket_bars","A股最新可用交易日盘前分时，使用时刻范围，不能指定历史日期。",
                 {"symbol":text("A股代码"),"time_from":CLOCK,"time_to":CLOCK,"fields":FIELDS},
                 ["symbol","time_from","time_to"],["stock_zh_a_hist_pre_min_em"],premarket)
