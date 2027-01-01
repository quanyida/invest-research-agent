from agent_service.tools.financial_scripts.common import *
TABLES={"income":"stock_lrb_em","balance":"stock_zcfz_em","cash_flow":"stock_xjll_em"}
COMPANY={"income":"stock_profit_sheet_by_report_em","balance":"stock_balance_sheet_by_report_em","cash_flow":"stock_cash_flow_sheet_by_report_em"}
ALIASES={"货币资金":"资产-货币资金","总资产":"资产-总资产",
         "经营活动现金流量净额":"经营性现金流-现金流量净额","总负债":"负债-总负债"}
TABLE_FIELDS=tuple(dict.fromkeys([*ALIASES,*(f["name"] for n in TABLES.values() for f in catalog()[n].get("response_fields",[]) if len(f["name"])>1)]))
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
    names=[ALIASES.get(x,x) for x in fields] if fields else []
    allowed={f["name"] for f in catalog()[endpoint].get("response_fields",[])}
    if any(f not in allowed for f in names):raise ValueError("metric_not_in_statement")
    data=await collect(c,endpoint,{"date":d},[by_code(code)],names,stop_exact=True)
    out=display(data,fields=names or None);out["report_period"]=d;out["reporting_scope"]="指定报告期全市场表；不等同归母或单季指标";return out
async def company_statement(c,symbol,statement,start_date=None,end_date=None,fields=None):
    code=a_prefixed(symbol);filters=[]
    if start_date:
        first,last=interval(start_date,end_date);filters=[by_date(first,last)]
    data=await collect(c,COMPANY[statement],{"symbol":code},filters,fields or (),stop_exact=bool(start_date and start_date==end_date))
    return display(data,fields=fields)
async def goodwill(c,symbol,date,fields=None):
    code=ticker(symbol);d=period_end(date);names=fields or ["商誉","商誉减值"]
    return display(await collect(c,"stock_sy_jz_em",{"date":d},[by_code(code)],names,stop_exact=True),fields=names)
async def disclosure_schedule(c,symbol,date,market="沪深A股"):
    code=ticker(symbol);d=period_end(date)
    return display(await collect(c,"stock_yysj_em",{"symbol":market,"date":d},[by_code(code)],stop_exact=True))
SCRIPTS=(
 script("period_statement","东方财富指定报告期全市场报表，按股票代码找原行；用于季度利润、货币资金和现金流，不能混个股历年报表",{"symbol":SYM,"date":day("报告期末日期"),"statement":ST,"market":choice("沪深A股","京市A股",default="沪深A股"),"fields":metrics(*TABLE_FIELDS)},["symbol","date","statement"],[*TABLES.values(),"stock_zcfz_bj_em"],period_statement),
 script("company_statement","个股报告期财务三表历史，指定范围筛选原表；不替代全市场业绩表",{"symbol":SYM,"statement":ST,"start_date":day(),"end_date":day(),"fields":{"type":"array","minItems":1,"maxItems":12,"items":text("原始报表列名")}},["symbol","statement"],COMPANY.values(),company_statement),
 script("goodwill","个股商誉减值明细（商誉金额不是商誉减值）",{"symbol":SYM,"date":day("报告期末"),"fields":metrics("商誉","商誉减值","商誉占净资产比例","商誉减值占净资产比例","净利润","商誉减值占净利润比例")},["symbol","date"],["stock_sy_jz_em"],goodwill),
 script("disclosure_schedule","东方财富年报季报预约披露时间，首次预约/变更/实际披露日分别保留",{"symbol":SYM,"date":day("报告期末"),"market":choice("沪深A股","沪市A股","科创板","深市A股","创业板","京市A股","ST板",default="沪深A股")},["symbol","date"],["stock_yysj_em"],disclosure_schedule))
