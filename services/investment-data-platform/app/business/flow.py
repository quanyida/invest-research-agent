from .common import *
HOLD_DIRECTIONS={"north":"北向持股","sh":"沪股通持股","sz":"深股通持股","south":"南向持股"}
FLOW_DIRECTIONS={"north":"北向资金","sh":"沪股通","sz":"深股通","south":"南向资金","hk_sh":"港股通沪","hk_sz":"港股通深"}

async def connect_holdings(c,symbol,direction,start_date,end_date=None,fields=None,source="eastmoney",market="AH"):
    expected="HK" if direction=="south" else "A"
    if market not in {expected,"AH"}:raise ValueError("holding_direction_market_mismatch")
    start,end=interval(start_date,end_date);code=ticker(symbol,expected)
    data=await collect(c,"stock_hsgt_stock_statistics_em",{"symbol":HOLD_DIRECTIONS[direction],"start_date":start,"end_date":end},
                       [by_code(code),by_date(start,end,("持股日期",))],fields or ())
    return display(data,fields=fields)
async def connect_flow(c,direction,start_date,end_date=None,fields=None,source="eastmoney",market="AH"):
    start,end=interval(start_date,end_date)
    data=await collect(c,"stock_hsgt_hist_em",{"symbol":FLOW_DIRECTIONS[direction]},[by_date(start,end)],fields or ())
    return display(data,fields=fields)
RATES={
    ("SZ","reference"):"stock_sgt_reference_exchange_rate_szse",
    ("SH","reference"):"stock_sgt_reference_exchange_rate_sse",
    ("SZ","settlement"):"stock_sgt_settlement_exchange_rate_szse",
    ("SH","settlement"):"stock_sgt_settlement_exchange_rate_sse",
}
RATE_FIELDS={"reference":("参考汇率买入价","参考汇率卖出价"),"settlement":("买入结算汇兑比率","卖出结算汇兑比率")}
@dataclass(frozen=True)
class CurrencyScope:
    keys:tuple=("货币种类",)
    kind:str="currency"
    def match(self,row):
        values=[str(row[k]).strip().upper() for k in self.keys if present(row.get(k))]
        return all(v in {"港币","港元","HKD","香港元"} for v in values) if values else None

async def exchange_rate(c,exchange,rate_type="reference",date=None,side="buy",fields=None):
    name=RATES[(exchange,rate_type)]
    buy,sell=RATE_FIELDS[rate_type]
    names=fields or ([buy,sell] if side=="both" else [buy if side=="buy" else sell])
    filters=[CurrencyScope()]
    if date:
        d=require_day(date);filters.append(by_date(d,d,("适用日期",)))
    result=display(await collect(c,name,{},filters,names,order_by=("适用日期",),descending=True),fields=names)
    result.update(exchange=exchange,rate_type=rate_type,side=side,currency="HKD",query_scope={"date":date})
    return result
async def individual_flow(c,symbol,start_date,end_date=None,fields=None):
    code=a_prefixed(symbol);start,end=interval(start_date,end_date)
    data=await collect(c,"stock_fund_flow_individual_hist_em",{"symbol":code[2:],"market":code[:2].lower()},[by_date(start,end)],fields or ())
    return display(data,fields=fields)
SCRIPTS=(
 script("connect_holdings","沪深港通每日个股持股统计（南向港股、北向A股），含当日收盘价",{"symbol":text("证券代码"),"direction":choice(*HOLD_DIRECTIONS,desc="north北向、sh沪股通、sz深股通、south南向"),"source":choice("eastmoney",default="eastmoney"),"market":choice("AH","A","HK",default="AH"),"start_date":day(),"end_date":day(),"fields":metrics("当日收盘价","当日涨跌幅","持股数量","持股市值","持股数量占发行股百分比")},["symbol","direction","start_date"],["stock_hsgt_stock_statistics_em"],connect_holdings),
 script("connect_flow","沪深港通历史成交净买额和资金流向（方向严格区分）",{"direction":choice(*FLOW_DIRECTIONS,desc="north北向、sh沪股通、sz深股通、south南向、hk_sh港股通沪、hk_sz港股通深"),"source":choice("eastmoney",default="eastmoney"),"market":choice("AH",default="AH"),"start_date":day(),"end_date":day(),"fields":metrics("当日成交净买额","买入成交额","卖出成交额","当日资金流入","当日余额","历史累计净买额","持股市值")},["direction","start_date"],["stock_hsgt_hist_em"],connect_flow),
 script("exchange_rate","港股通参考汇率/结算汇兑比率，明确沪市SH或深市SZ，参考与结算不混用。按日期过滤；side选择买入/卖出/双边，fields可投影原始字段。",
        {"exchange":choice("SH","SZ"),"rate_type":choice("reference","settlement",default="reference"),"date":day(),"side":choice("buy","sell","both",default="buy"),"fields":{"type":"array","minItems":1,"maxItems":12,"items":text("原始字段")}},["exchange"],RATES.values(),exchange_rate),
 script("individual_flow","A股个股历史资金流，按日期筛选",{"symbol":text("A股代码"),"start_date":day(),"end_date":day(),"fields":{"type":"array","maxItems":12,"items":text("实际资金流字段")}},["symbol","start_date"],["stock_fund_flow_individual_hist_em"],individual_flow))
