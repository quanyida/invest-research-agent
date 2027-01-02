from .common import *
from .quote import USCode
from datetime import date
from decimal import Decimal

EM={"PE":"PE(TTM)","PE_TTM":"PE(TTM)","PE_STATIC":"PE(静)","PB":"市净率","PCF":"市现率","PS":"市销率","MARKET_CAP":"总市值"}
BAIDU={"PE":"市盈率(TTM)","PE_TTM":"市盈率(TTM)","PE_STATIC":"市盈率(静)","PB":"市净率","PCF":"市现率","MARKET_CAP":"总市值"}
ENIU={"PE":("市盈率","pe"),"PB":("市净率","pb"),"DIVIDEND":("股息率","dividend_yield"),"ROE":("ROE","roe"),"MARKET_CAP":("市值","market_value")}
BAIDU_NAMES={"A":"stock_zh_valuation_baidu","HK":"stock_hk_valuation_baidu","US":"stock_us_valuation_baidu"}
ENDPOINTS=["stock_value_em","stock_hk_indicator_eniu",*BAIDU_NAMES.values()]
METRICS=tuple(dict.fromkeys([*EM,*ENIU]))
PROP={"symbol":text("A股6位、港股5位、美股ticker"),"market":choice("A","HK","US",default="A"),
      "source":choice("auto","eastmoney","baidu","eniu",default="auto",desc="指定来源必须尊重：A东财，美股/港股百度；亿牛网仅港股"),
      "measures":metrics(*METRICS)}
def source_for(market,source):
    if source=="auto":return "eastmoney" if market=="A" else "baidu"
    if source=="eastmoney" and market!="A" or source=="eniu" and market!="HK":raise ValueError("source_market_mismatch")
    return source

def baidu_period(market,start):
    if not start:return "近一年"
    days=(date.today()-date(int(start[:4]),int(start[4:6]),int(start[6:]))).days
    for n,p in ((1,"近一年"),(3,"近三年"),(5,"近五年"),(10,"近十年")):
        if days<n*365-15 and (market=="A" or n<=3):return p
    return "全部"

async def series(c,symbol,market,source,measures,start=None,end=None,latest=False):
    code=ticker(symbol,market);src=source_for(market,source);want=measures or ["PE_TTM" if src!="eniu" else "PE"]
    filters=[by_date(start,end)] if start else []
    filters.append(USCode(code,required=False) if market=="US" else bound_code(code))
    results=[]
    if src=="eastmoney":
        if any(m not in EM for m in want):raise ValueError("unsupported_valuation_metric")
        fields=list(dict.fromkeys(["数据日期",*(EM[m] for m in want)]))
        raw=await collect(c,"stock_value_em",{"symbol":code},filters,fields,latest_by="数据日期" if latest else None)
        results.append((raw,{m:EM[m] for m in want},"数据日期",src))
    else:
        for m in want:
            if src=="eniu":
                if m not in ENIU:raise ValueError("metric_basis_not_declared")
                indicator,field=ENIU[m];name="stock_hk_indicator_eniu";params={"symbol":"hk"+code,"indicator":indicator}
            else:
                if m not in BAIDU:raise ValueError("unsupported_valuation_metric")
                name=BAIDU_NAMES[market];field="value";params={"symbol":code,"indicator":BAIDU[m],"period":baidu_period(market,start)}
            raw=await collect(c,name,params,filters,["date",field],latest_by="date" if latest else None)
            results.append((raw,{m:field},"date",src))
    return results

def valuation_output(series,symbol,market,*,current=False):
    parts=[];ids=[];status="ok";issues=[]
    for ds,mapping,date_field,src in series:
        if current:
            dated=[r for r in ds.records if date_key(r["values"].get(date_field))]
            latest=max((date_key(r["values"][date_field]) for r in dated),default=None)
            ds.records=[r for r in dated if date_key(r["values"][date_field])==latest]
            if not ds.complete:ds.errors.append("latest_not_proven_partial_history")
        part=display(ds)
        part["metric_fields"]=mapping;part["provider"]=src
        if any(not any(present(r["values"].get(f)) for r in ds.records) for f in mapping.values()):
            part["issues"].append("required_metric_missing")
            part["status"]="partial" if part["records"] else "insufficient"
        parts.append(part);ids=list(dict.fromkeys([*ids,*part["evidence_ids"]]));issues+=part["issues"]
        if part["status"]!="ok":status="partial"
    if not any(p["records"] for p in parts):status="insufficient"
    # Flat, bounded records with original provider field and EID; source
    # basis mapping is separately explicit, not a new atomic Evidence.
    records=[{**row,"interface":part["interface"],"metric_fields":part["metric_fields"],
        "normalized":{m:row["values"][f] for m,f in part["metric_fields"].items() if present(row["values"].get(f))}}
        for part in parts for row in part["records"]]
    return {"status":status,"symbol":ticker(symbol,market),"market":market,"records":records,
            "displayed_rows":len(records),"display_truncated":any(p["display_truncated"] for p in parts),
            "evidence_ids":ids,"issues":list(dict.fromkeys(issues)),
            "sources":[{k:p[k] for k in ("interface","provider","units","metric_fields","complete","matched_rows","pages","page")} for p in parts],
            "metric_units":{m:"倍" for _,mapping,_,_ in series for m in mapping if m in {"PE","PE_TTM","PE_STATIC","PB"}},
            "basis":"PE default Eastmoney/Baidu=TTM; Eniu PE basis unspecified; latest observed source date is not realtime"}

async def historical_valuation(c,symbol,start_date,end_date=None,market="A",source="auto",measures=None):
    start,end=interval(start_date,end_date)
    return valuation_output(await series(c,symbol,market,source,measures,start,end),symbol,market)

async def current_valuation(c,symbol,market="A",source="auto",measures=None):
    return valuation_output(await series(c,symbol,market,source,measures,latest=True),symbol,market,current=True)

async def valuation_percentile(c,symbol,start_date,end_date,market="A",source="auto",measures=None):
    start,end=interval(start_date,end_date)
    if c.offset:raise ValueError("percentile_not_paginated")
    want=measures or ["PE_TTM"]
    if any(m not in {"PE","PE_TTM","PE_STATIC","PB"} for m in want):raise ValueError("percentile_requires_pe_or_pb")
    result=[];ids=[];issues=[]
    for ds,mapping,date_field,_ in await series(c,symbol,market,source,want,start,end):
        ids=list(dict.fromkeys([*ids,*ds.evidence_ids]))
        for metric,field in mapping.items():
            dated={};conflict=False;excluded=0
            for row in ds.records:
                d=date_key(row["values"].get(date_field));v=finite_decimal(row["values"].get(field))
                if d is None or v is None or v<=0:excluded+=1;continue
                if d in dated and dated[d][0]!=v:conflict=True
                dated[d]=(v,row["evidence_id"])
            if not ds.complete or ds.errors or conflict or not dated or any(r["scope"]!="matched" for r in ds.records):
                issues.append(metric+":historical_sample_not_verifiable");continue
            first,latest=min(dated),max(dated)
            # Provider paging completeness is not proof of coverage of an
            # arbitrary requested interval. Refuse obviously missing edges.
            from datetime import datetime
            delta=lambda left,right:(datetime.strptime(right,"%Y%m%d")-datetime.strptime(left,"%Y%m%d")).days
            if delta(start,first)>10 or delta(latest,end)>10:
                issues.append(metric+":historical_coverage_boundary_unproven");continue
            c.include_all(ds.records)
            value=dated[latest][0];n=len(dated)
            rank=Decimal(sum(v<=value for v,_ in dated.values()))*100/Decimal(n)
            result.append({"metric":metric,"as_of":latest,"latest":str(value),"percentile":str(rank.quantize(Decimal("0.01"))),
                "sample_size":n,"sample_start":first,"sample_end":latest,"excluded_nonpositive_or_null":excluded,"requested_start":start,"requested_end":end,
                "source_field":field,"evidence_ids":list(dict.fromkeys(e for _,e in dated.values())),
                "citations":[f"[{e}]" for e in dict.fromkeys(e for _,e in dated.values()) if e],
                "method":"100 * count(valid historical values <= latest) / count(valid values)",
                "verification":"derived_from_complete_source_rows; not a Calculation Receipt"})
    return {"status":"ok" if result and not issues else "partial" if result else "insufficient",
            "records":result,"evidence_ids":ids,"issues":issues,"unit":"%"}

async def industry_valuation(c,industry,date,classification="证监会行业分类",fields=None):
    d=require_day(date)
    data=await collect(c,"stock_industry_pe_ratio_cninfo",{"symbol":classification,"date":d},
        [Filter(("行业名称",),industry),by_date(d,d,("变动日期",))],fields or ())
    return display(data,fields=fields)
DIVIDEND_MARKET={"SH":"上证A股","SZ":"深证A股","CHINEXT":"创业板","STAR":"科创板"}
VALUATION_MARKET={"SH":"上证","SZ":"深证","CHINEXT":"创业板","STAR":"科创版"}
# Preserve existing Chinese inputs; the pinned PE/PB providers spell STAR 科创版.
VALUATION_MARKET.update({value:value for value in tuple(VALUATION_MARKET.values())})
async def market_dividend_yield(c,market,start_date,end_date=None,source="legu"):
    start,end=interval(start_date,end_date)
    return display(await collect(c,"stock_a_gxl_lg",{"symbol":DIVIDEND_MARKET[market]},[by_date(start,end)],["日期","股息率"]))
async def market_valuation(c,market,start_date,end_date=None,measure="PE"):
    start,end=interval(start_date,end_date);name="stock_market_pe_lg" if measure=="PE" else "stock_market_pb_lg"
    return display(await collect(c,name,{"symbol":VALUATION_MARKET[market]},[by_date(start,end)]))
SCRIPTS=(
 script("historical_valuation","个股指定日期或区间估值，PE/PB可在一个请求组合；亿牛网港股PE用 source=eniu、measures=[PE]",{**PROP,"start_date":day(),"end_date":day()},["symbol","start_date"],ENDPOINTS,historical_valuation),
 script("current_valuation","个股最新可得估值PE/PB，标注源数据日期，非实时保证",PROP,["symbol"],ENDPOINTS,current_valuation),
 script("valuation_percentile","指定历史区间PE/PB分位：完整原始序列、剔除null/非正数、同日冲突拒绝；输出样本和方法（非计算凭证）",{**PROP,"start_date":day(),"end_date":day()},["symbol","start_date","end_date"],ENDPOINTS,valuation_percentile),
 script("industry_valuation","巨潮行业静态市盈率，行业名称和日期，区分加权/中位/算术平均",{"industry":text("行业名称"),"date":day(),"classification":choice("证监会行业分类","国证行业分类",default="证监会行业分类"),"fields":metrics("静态市盈率-加权平均","静态市盈率-中位数","静态市盈率-算术平均","公司数量","总市值-静态","净利润-静态")},["industry","date"],["stock_industry_pe_ratio_cninfo"],industry_valuation),
 script("market_dividend_yield","乐咕乐股A股市场历史股息率，不是个股股息率；market=SH上证A股、SZ深证A股、CHINEXT创业板、STAR科创板",{"market":choice(*DIVIDEND_MARKET),"source":choice("legu",default="legu"),"start_date":day(),"end_date":day()},["market","start_date"],["stock_a_gxl_lg"],market_dividend_yield),
 script("market_valuation","乐咕乐股主板市场历史PE或PB，不同市场与个股区分",{"market":choice(*VALUATION_MARKET,desc="Prefer SH/SZ/CHINEXT/STAR; legacy Chinese names also accepted"),"start_date":day(),"end_date":day(),"measure":choice("PE","PB",default="PE")},["market","start_date"],["stock_market_pe_lg","stock_market_pb_lg"],market_valuation))
