"""One company-statement query, with provider-specific scope kept explicit."""
from . import financial, consolidated
from .common import *
from ..data import DataError

ALTERNATIVES={v.interface:v for g,vs in consolidated.GROUPS.items()
              if g[1:3]==("get_financial_statements","statement_alternatives") for v in vs}
THS={"balance":"stock_balance_sheet_ths","income":"stock_profit_sheet_ths","cash_flow":"stock_cash_flow_sheet_ths"}
DELISTED={"balance":"stock_balance_sheet_by_report_delisted_em","income":"stock_profit_sheet_by_report_delisted_em",
          "cash_flow":"stock_cash_flow_sheet_by_report_delisted_em"}
PERIOD_FIELDS=("REPORT_DATE","报告日","报告日期","报告期","报告期末","report_date")

def fail(detail):raise DataError("INVALID_ARGUMENTS",detail)

def company_plan(symbol,statement,start_date=None,end_date=None,fields=None,market="A",period_basis="reported",
                 report_scope="as_reported",metric_name=None,source="auto",listing_status="listed",quarter=None):
    if report_scope!="as_reported":fail("Source does not prove consolidated/parent statement scope")
    if start_date and end_date:interval(start_date,end_date)
    elif start_date:require_day(start_date)
    elif end_date:require_day(end_date)
    source=("ths" if quarter else "eastmoney") if source=="auto" else source
    if quarter and (source!="ths" or period_basis!="reported" or listing_status!="listed"):
        fail("quarter is a THS reported-quarter selector, not proof of single-quarter values")
    if source=="eastmoney" and listing_status=="listed":
        if quarter:fail("Use report-period dates for Eastmoney")
        # The existing verified implementation retains actual original report semantics.
        if market=="A" and (period_basis not in {"reported","annual","single_quarter"} or
                            period_basis=="single_quarter" and statement not in financial.QUARTER):
            fail("Unsupported A-share statement period basis")
        if market=="HK" and period_basis not in {"annual","reported"}:fail("Unsupported HK statement period basis")
        if market=="US" and period_basis not in {"annual","single_quarter","cumulative"}:fail("US requires an explicit period basis")
        if metric_name and market=="A":fail("metric_name requires a long-form statement")
        ticker(symbol,market)
        return source,None,None
    if market!="A":fail("Selected alternative provider supports A-share statements only")
    if listing_status=="delisted":
        if source!="eastmoney" or period_basis!="reported" or metric_name or quarter:
            fail("Delisted statements support only Eastmoney reported periods")
        v=ALTERNATIVES[DELISTED[statement]]
        raw={"kind":v.kind,"source":source,"market":"A","symbol":symbol}
    elif source=="sina":
        if period_basis!="reported" or metric_name:fail("Sina statement supplies original reported periods; use date filters")
        v=ALTERNATIVES["stock_financial_report_sina"]
        raw={"kind":v.kind,"source":source,"market":"A","symbol":symbol,"category":statement}
    elif source=="ths":
        if period_basis not in {"reported","annual"}:fail("THS reported/annual selection is not a certified single-quarter basis")
        v=ALTERNATIVES[THS[statement]]
        raw={"kind":v.kind,"source":source,"market":"A","symbol":symbol,"period":quarter or period_basis}
    else:fail("Unsupported statement source/listing combination")
    return source,v,consolidated._request(v,raw)

async def company(c,**q):
    source,v,params=company_plan(**q)
    if v is None:
        original={k:v for k,v in q.items() if k not in {"source","listing_status","quarter"}}
        result=await financial.company_statement(c,**original)
    else:
        filters=[consolidated.SecurityFilter(q["symbol"],"A",True)]
        start,end=q.get("start_date"),q.get("end_date")
        if start or end:
            a,b=interval(start or "19000101",end or start)
            filters.append(by_date(a,b,PERIOD_FIELDS))
        if q.get("metric_name"):filters.append(Filter(("metric_name",),q["metric_name"]))
        # Different provider schemas and accounting scope are not assumed equivalent.
        # Only exact original field names are returned for alternative sources.
        fields=q.get("fields")
        data=await collect(c,v.interface,params,filters,fields or (),order_by=PERIOD_FIELDS,
                           descending=True,identity_fields=("metric_name","report_period","quarter_name","report_name"))
        result=display(data,fields=fields)
        result.update(period_basis=q.get("period_basis","reported"),report_scope="as_reported",
                      market="A",quarter=q.get("quarter"))
    result.update(provider=source,listing_status=q.get("listing_status","listed"),statement=q["statement"])
    return result

COMPANY=script("company_statement",
    "单公司三大财报：统一证券、statement、市场、报告期范围与period_basis。默认东财；A股可指定新浪、同花顺或东财退市公司数据。同比/单季/累计、母公司与合并口径不能猜测。THS quarter仅为原始报告期选择；替代来源fields须用原始字段，THS可按原始metric_name过滤；不伪造统一字段或单位。",
    {"symbol":text("证券代码"),"statement":financial.ST,"start_date":day(),"end_date":day(),
     "market":choice("A","HK","US",default="A"),"source":choice("auto","eastmoney","sina","ths",default="auto"),
     "period_basis":choice("reported","annual","single_quarter","cumulative",default="reported"),
     "report_scope":choice("as_reported",default="as_reported",desc="仅原始报告口径，不能要求未证明的合并/母公司口径"),
     "listing_status":choice("listed","delisted",default="listed"),"quarter":choice("q1","q2","q3","q4"),
     "metric_name":text("长表原始科目名称"),"fields":{"type":"array","minItems":1,"maxItems":12,"items":text("东财A股 canonical 指标或来源原始字段")}},
    ["symbol","statement"],[*financial.COMPANY.values(),*financial.ANNUAL.values(),*financial.QUARTER.values(),*financial.GLOBAL.values(),*ALTERNATIVES],company)
