from .common import *
TABLES={"income":"stock_lrb_em","balance":"stock_zcfz_em","cash_flow":"stock_xjll_em"}
COMPANY={"income":"stock_profit_sheet_by_report_em","balance":"stock_balance_sheet_by_report_em","cash_flow":"stock_cash_flow_sheet_by_report_em"}
ANNUAL={"income":"stock_profit_sheet_by_yearly_em","balance":"stock_balance_sheet_by_yearly_em","cash_flow":"stock_cash_flow_sheet_by_yearly_em"}
QUARTER={"income":"stock_profit_sheet_by_quarterly_em","cash_flow":"stock_cash_flow_sheet_by_quarterly_em"}
GLOBAL={"HK":"stock_financial_hk_report_em","US":"stock_financial_us_report_em"}
ALIASES={"货币资金":"资产-货币资金","总资产":"资产-总资产",
         "经营活动现金流量净额":"经营性现金流-现金流量净额","总负债":"负债-总负债"}
TABLE_FIELDS=tuple(dict.fromkeys([*ALIASES,*(f["name"] for n in TABLES.values() for f in catalog()[n].get("response_fields",[]) if len(f["name"])>1)]))
CANONICAL={
 "stock_profit_sheet_by_report_em":{"total_operating_revenue":"TOTAL_OPERATE_INCOME","operating_revenue":"OPERATE_INCOME",
                                  "net_profit_parent":"PARENT_NETPROFIT","net_profit":"NETPROFIT"},
 "stock_balance_sheet_by_report_em":{"total_assets":"TOTAL_ASSETS","total_liabilities":"TOTAL_LIABILITIES","cash":"MONETARYFUNDS"},
 "stock_cash_flow_sheet_by_report_em":{"operating_cash_flow":"NETCASH_OPERATE","investing_cash_flow":"NETCASH_INVEST","financing_cash_flow":"NETCASH_FINANCE"},
 "stock_lrb_em":{"total_operating_revenue":"营业总收入","net_profit":"净利润"},
 "stock_zcfz_em":{"total_assets":"资产-总资产","total_liabilities":"负债-总负债","cash":"资产-货币资金"},
 "stock_xjll_em":{"operating_cash_flow":"经营性现金流-现金流量净额"},
}
def metric_names(endpoint,fields):
    aliases=CANONICAL.get(endpoint,{})
    return list(dict.fromkeys(aliases.get(f,f) for f in fields)) if fields else None
def mark_metrics(out,endpoint,requested):
    if requested:
        out["metric_fields"]={f:CANONICAL.get(endpoint,{}).get(f,f) for f in requested}
    return out

SYM=text("A股六位代码")
ST=choice("income","balance","cash_flow",desc="利润表/资产负债表/现金流量表")
def period_end(date):
    d=require_day(date)
    if d[4:] not in {"0331","0630","0930","1231"}:raise ValueError("report_period_must_be_quarter_end")
    return d
async def period_statement(c,symbol,date,statement,market="沪深A股",fields=None):
    code=ticker(symbol);d=period_end(date);endpoint=TABLES[statement]
    if market=="京市A股":
        if statement!="balance":raise ValueError("bj_table_unsupported")
        endpoint="stock_zcfz_bj_em"
    if market=="沪深A股" and a_prefixed(code).startswith("BJ"):raise ValueError("market_mismatch")
    names=metric_names(endpoint,[ALIASES.get(x,x) for x in fields]) or [] if fields else []
    allowed={f["name"] for f in catalog()[endpoint].get("response_fields",[])}
    if any(f not in allowed for f in names):raise ValueError("metric_not_in_statement")
    data=await collect(c,endpoint,{"date":d},[by_code(code),bound_report_date(d)],names)
    out=display(data,fields=names or None);out["report_period"]=d;out["reporting_scope"]="指定报告期全市场表；不等同归母或单季指标";return mark_metrics(out,endpoint,fields)
async def company_statement(c,symbol,statement,start_date=None,end_date=None,fields=None,
                            market="A",period_basis="reported",report_scope="as_reported",metric_name=None):
    if report_scope!="as_reported":
        raise ValueError("source_does_not_prove_parent_or_consolidated_scope")
    if market=="A":
        if period_basis=="reported":endpoint=COMPANY[statement]
        elif period_basis=="annual":endpoint=ANNUAL[statement]
        elif period_basis=="single_quarter" and statement in QUARTER:endpoint=QUARTER[statement]
        else:raise ValueError("unsupported_a_statement_period_basis")
        if metric_name:raise ValueError("metric_name_requires_long_form_statement")
        code=a_prefixed(symbol);params={"symbol":code}
        filters=[by_code(code[2:],bind=True)]
        date_fields=("REPORT_DATE","报告期","报告日期","报告期末")
        names=metric_names(COMPANY[statement],fields)
    else:
        endpoint=GLOBAL[market];code=ticker(symbol,market)
        label={"balance":"资产负债表","income":"利润表" if market=="HK" else "综合损益表","cash_flow":"现金流量表"}[statement]
        if market=="HK":
            if period_basis not in {"annual","reported"}:raise ValueError("unsupported_hk_statement_period_basis")
            period={"annual":"年度","reported":"报告期"}[period_basis]
            filters=[by_code(code,bind=True)]
        else:
            if period_basis not in {"annual","single_quarter","cumulative"}:raise ValueError("us_statement_requires_explicit_period_basis")
            period={"annual":"年报","single_quarter":"单季报","cumulative":"累计季报"}[period_basis]
            if re.match(r"^\d+\.",code):code=code.split(".",1)[1]
            filters=[Filter(("股票代码",),code,"text",True)]
            code=code.replace(".","_")
        params={"symbol":code,"indicator":label,"period":period}
        date_fields=("报告期",)
        if metric_name:filters.append(Filter(("项目名称",),metric_name))
        names=fields or ["报告期","项目名称","金额"]
    if start_date and end_date:
        first,last=interval(start_date,end_date);filters.append(by_date(first,last,date_fields))
    elif start_date:
        first=require_day(start_date);filters.append(by_date(first,first,date_fields))
    elif end_date:
        last=require_day(end_date);filters.append(by_date("19000101",last,date_fields))
    data=await collect(c,endpoint,params,filters,names or (),order_by=date_fields,descending=True)
    out=display(data,fields=names)
    out["period_basis"]=period_basis;out["report_scope"]=report_scope;out["market"]=market
    return mark_metrics(out,COMPANY[statement],fields) if market=="A" else out
async def goodwill(c,symbol,date,fields=None):
    code=ticker(symbol);d=period_end(date);names=fields or ["商誉","商誉减值"]
    return display(await collect(c,"stock_sy_jz_em",{"date":d},[by_code(code),bound_report_date(d)],names),fields=names)
async def disclosure_schedule(c,symbol,date,market="沪深A股"):
    code=ticker(symbol);d=period_end(date)
    return display(await collect(c,"stock_yysj_em",{"symbol":market,"date":d},[by_code(code),bound_report_date(d)]))
SCRIPTS=(
 script("period_statement","东方财富指定报告期全市场截面，净利润不等于归母净利润；单公司归母/营业收入或历史财报优先company_history",{"symbol":SYM,"date":day("报告期末日期"),"statement":ST,"market":choice("沪深A股","京市A股",default="沪深A股"),"fields":metrics(*tuple(dict.fromkeys([*TABLE_FIELDS,*(k for n in TABLES.values() for k in CANONICAL.get(n,{}))])))},["symbol","date","statement"],[*TABLES.values(),"stock_zcfz_bj_em"],period_statement),
 script("company_statement","单公司财务三表，明确市场、报告期与单季或累计口径；A股归母净利润用net_profit_parent，营业收入用operating_revenue，营业总收入用total_operating_revenue；不能混用",{"symbol":text("证券代码"),"statement":ST,"start_date":day(),"end_date":day(),
    "market":choice("A","HK","US",default="A"),"period_basis":choice("reported","annual","single_quarter","cumulative",default="reported"),
    "report_scope":choice("as_reported","consolidated","parent",default="as_reported",desc="来源未证明合并或母公司口径时拒绝"),
    "metric_name":text("港美股长表原始项目名称"),"fields":{"type":"array","minItems":1,"maxItems":12,"items":text("A股标准字段如net_profit_parent、operating_revenue、total_operating_revenue、total_assets；或确切原始列名")}},
    ["symbol","statement"],[*COMPANY.values(),*ANNUAL.values(),*QUARTER.values(),*GLOBAL.values()],company_statement),
 script("goodwill","个股商誉减值明细（商誉金额不是商誉减值）",{"symbol":SYM,"date":day("报告期末"),"fields":metrics("商誉","商誉减值","商誉占净资产比例","商誉减值占净资产比例","净利润","商誉减值占净利润比例")},["symbol","date"],["stock_sy_jz_em"],goodwill),
 script("disclosure_schedule","东方财富年报季报预约披露时间，首次预约/变更/实际披露日分别保留",{"symbol":SYM,"date":day("报告期末"),"market":choice("沪深A股","沪市A股","科创板","深市A股","创业板","京市A股","ST板",default="沪深A股")},["symbol","date"],["stock_yysj_em"],disclosure_schedule))
