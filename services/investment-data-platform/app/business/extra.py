"""Additional, explicitly mapped business views, not generic upstream passthrough."""
from .common import *
from .financial import period_end

SYM=text("证券代码")
FIELD={"type":"array","minItems":1,"maxItems":12,"uniqueItems":True,"items":text("已支持的业务或原始字段")}
RANGE={"start_date":day(),"end_date":day()}

@dataclass(frozen=True)
class Contains:
    keys:tuple
    wanted:str
    kind:str="text"
    def match(self,row):
        return any(self.wanted.casefold() in str(row.get(k,"")).casefold() for k in self.keys)

async def securities(c,keyword):
    return display(await collect(c,"stock_info_a_code_name",{},[Contains(("code","name"),keyword)],["code","name"]))
async def profile(c,symbol,market="A"):
    name,code=("stock_profile_cninfo",ticker(symbol)) if market=="A" else ("stock_hk_company_profile_em",ticker(symbol,"HK"))
    fields=(["公司名称","英文名称","所属行业","上市日期","主营业务","经营范围","机构简介"] if market=="A" else ["公司名称","英文名称","所属行业","公司介绍","员工人数","年结日"])
    return display(await collect(c,name,{"symbol":code},fields=fields),fields=fields)
async def segments(c,symbol,start_date,end_date=None,classification=None,fields=None):
    code=a_prefixed(symbol);a,b=interval(start_date,end_date)
    fl=[by_code(code[2:],bind=True),by_date(a,b,("报告日期",))]
    if classification:fl.append(Filter(("分类类型",),classification))
    return display(await collect(c,"stock_zygc_em",{"symbol":code},fl,
                                 fields or ["报告日期","分类类型","主营构成","主营收入","收入比例","主营成本","主营利润","毛利率"]))
async def market_statistics(c,exchange,date=None):
    if exchange=="SH":
        if date:raise ValueError("sse_summary_is_latest_only")
        return display(await collect(c,"stock_summary_sse",{}))
    if not date:raise ValueError("szse_summary_requires_trade_date")
    return display(await collect(c,"stock_summary_szse",{"date":require_day(date)}))
@dataclass(frozen=True)
class AnnualReport:
    keys:tuple=("REPORT_DATE",)
    kind:str="date"
    def match(self,row):
        values=[date_key(row.get(k)) for k in self.keys if present(row.get(k))]
        return bool(values) and all(v is not None and v.endswith("1231") for v in values)

async def indicators(c,symbol,start_date,end_date=None,fields=None,period_basis="reported"):
    code=a_prefixed(symbol);a,b=interval(start_date,end_date)
    # Pinned stock_financial_analysis_indicator_em branches only on 按报告期;
    # every other value selects the single-quarter API. Annual is a local
    # year-end projection of reported-period data, not an upstream selector.
    indicator={"reported":"按报告期","annual":"按报告期","single_quarter":"按单季度"}[period_basis]
    filters=[by_code(code[2:],bind=True),by_date(a,b,("REPORT_DATE",))]
    if period_basis=="annual":filters.append(AnnualReport())
    names=fields or ["REPORT_DATE","EPSJB","TOTALOPERATEREVE","PARENTNETPROFIT","ROEJQ","XSMLL"]
    return display(await collect(c,"stock_financial_analysis_indicator_em",
        {"symbol":code[2:]+"."+code[:2],"indicator":indicator},filters,names))
async def earnings(c,symbol,date,kind):
    name={"forecast":"stock_yjyg_em","flash":"stock_yjkb_em"}[kind]
    return display(await collect(c,name,{"date":period_end(date)},[by_code(ticker(symbol))]))
async def margin(c,symbol,date):
    code=a_prefixed(symbol);name={"SH":"stock_margin_detail_sse","SZ":"stock_margin_detail_szse","BJ":"stock_margin_detail_bse"}[code[:2]]
    return display(await collect(c,name,{"date":require_day(date)},[Filter(("标的证券代码","证券代码"),code[2:],"ticker")]))
async def trade_events(c,symbol,start_date,end_date,kind):
    code=ticker(symbol);a,b=interval(start_date,end_date)
    if kind=="dragon_tiger":
        return display(await collect(c,"stock_lhb_detail_em",{"start_date":a,"end_date":b},[by_code(code),by_date(a,b,("上榜日",))]))
    return display(await collect(c,"stock_dzjy_detail_em",{"symbol":code},[by_code(code),by_date(a,b,("交易日期",))]))
async def top_holders(c,symbol,date,kind="all"):
    code=a_prefixed(symbol);name="stock_gdfx_top_10_em" if kind=="all" else "stock_gdfx_free_top_10_em"
    out=display(await collect(c,name,{"symbol":code.lower(),"date":period_end(date)}))
    out["holding_basis"]=kind
    return out
async def ownership(c,symbol,start_date,end_date,kind):
    code=ticker(symbol);a,b=interval(start_date,end_date)
    if kind=="pledge":
        return display(await collect(c,"stock_gpzy_individual_pledge_ratio_detail_em",{"symbol":code},
                       [by_code(code,bind=True),by_date(a,b,("公告日期",))]))
    return display(await collect(c,"stock_restricted_release_queue_em",{"symbol":code},
                   [by_date(a,b,("解禁时间",))]))
async def board_list(c,kind,keyword=None):
    name="stock_board_concept_name_em" if kind=="concept" else "stock_board_industry_name_em"
    return display(await collect(c,name,{},[Contains(("板块名称","板块代码"),keyword)] if keyword else []))
async def board_members(c,kind,board,symbol=None):
    name="stock_board_concept_cons_em" if kind=="concept" else "stock_board_industry_cons_em"
    return display(await collect(c,name,{"symbol":board},[by_code(ticker(symbol))] if symbol else []))
async def news(c,symbol,start_date,end_date=None,keyword=None):
    a,b=interval(start_date,end_date)
    fl=[by_date(a,b,("发布时间",))]
    if keyword:fl.append(Contains(("新闻标题","新闻内容"),keyword))
    return display(await collect(c,"stock_news_em",{"symbol":ticker(symbol)},fl,["新闻标题","发布时间","文章来源","新闻链接"]))
async def research_forecast(c,symbol,kind="eps"):
    indicator={"eps":"预测年报每股收益","profit":"预测年报净利润"}[kind]
    result=display(await collect(c,"stock_profit_forecast_ths",{"symbol":ticker(symbol),"indicator":indicator}))
    result["forecast_basis"]="机构预测汇总，不是公司实际业绩"
    return result
async def investor_qa(c,symbol,start_date,end_date):
    a,b=interval(start_date,end_date);code=ticker(symbol)
    return display(await collect(c,"stock_irm_cninfo",{"symbol":code},
                                  [by_code(code),by_date(a,b,("提问时间",))],
                                  ["问题","提问时间","回答内容","更新时间","问题编号"]))
async def corporate_events(c,symbol,start_date,end_date,kind):
    code=ticker(symbol);a,b=interval(start_date,end_date)
    if kind=="contract":
        return display(await collect(c,"stock_zdhtmx_em",{"start_date":a,"end_date":b},[by_code(code),by_date(a,b,("公告日期",))]))
    if kind=="dividend":
        return display(await collect(c,"stock_fhps_detail_em",{"symbol":code},[by_date(a,b,("报告期",))]))
    return display(await collect(c,"stock_repurchase_em",{},[by_code(code),by_date(a,b,("最新公告日期",))]))
async def esg(c,symbol,start_date,end_date):
    a,b=interval(start_date,end_date)
    return display(await collect(c,"stock_esg_hz_sina",{},[by_code(ticker(symbol)),by_date(a,b,("日期",))]))

# Each view has its own strict schema; allowed upstream names are private.
EXTRA=(
 ("stock-quote","search_securities", "match", script("search_securities","A股证券代码、名称搜索",{"keyword":text()},["keyword"],["stock_info_a_code_name"],securities)),
 ("stock-financial","get_company_profile","profile",script("company_profile","A股或港股公司概况",{"symbol":SYM,"market":choice("A","HK",default="A")},["symbol"],["stock_profile_cninfo","stock_hk_company_profile_em"],profile)),
 ("stock-financial","get_business_segments","composition",script("business_segments","主营构成及报告期数据",{"symbol":SYM,**RANGE,"classification":text(),"fields":FIELD},["symbol","start_date"],["stock_zygc_em"],segments)),
 ("stock-quote","get_market_statistics","exchange_summary",script("market_statistics","交易所市场统计；上交所最新、深交所指定日期",{"exchange":choice("SH","SZ"),"date":day()},["exchange"],["stock_summary_sse","stock_summary_szse"],market_statistics)),
 ("stock-financial","get_financial_indicators","indicators",script("financial_indicators","指定报告期主要财务指标；annual 从报告期数据筛选年末，single_quarter 为单季度",{"symbol":SYM,**RANGE,"fields":FIELD,"period_basis":choice("reported","annual","single_quarter",default="reported")},["symbol","start_date"],["stock_financial_analysis_indicator_em"],indicators)),
 ("stock-financial","get_earnings_updates","announcement",script("earnings_updates","公司业绩预告或快报，不能当作正式财报",{"symbol":SYM,"date":report_day(),"kind":choice("forecast","flash")},["symbol","date","kind"],["stock_yjyg_em","stock_yjkb_em"],earnings)),
 ("stock-flow","get_margin_financing","security",script("margin_financing","指定日期个股两融明细",{"symbol":SYM,"date":day()},["symbol","date"],["stock_margin_detail_sse","stock_margin_detail_szse","stock_margin_detail_bse"],margin)),
 ("stock-flow","get_dragon_tiger","security_events",script("dragon_tiger_events","指定证券龙虎榜明细，按交易日期范围",{"symbol":SYM,**RANGE},["symbol","start_date","end_date"],["stock_lhb_detail_em"],lambda c,**q:trade_events(c,**q,kind="dragon_tiger"))),
 ("stock-flow","get_block_trades","security_events",script("block_trade_events","指定证券大宗交易明细，按交易日期范围",{"symbol":SYM,**RANGE},["symbol","start_date","end_date"],["stock_dzjy_detail_em"],lambda c,**q:trade_events(c,**q,kind="block_trade"))),
 ("stock-holder","get_shareholders","top_holders",script("top_holders","指定期十大股东或十大流通股东",{"symbol":SYM,"date":report_day(),"kind":choice("all","free_float",default="all")},["symbol","date"],["stock_gdfx_top_10_em","stock_gdfx_free_top_10_em"],top_holders)),
 ("stock-holder","get_share_pledges","ownership",script("security_pledges","指定证券股权质押记录，按公告日期范围",{"symbol":SYM,**RANGE},["symbol","start_date","end_date"],["stock_gpzy_individual_pledge_ratio_detail_em"],lambda c,**q:ownership(c,**q,kind="pledge"))),
 ("stock-holder","get_restricted_share_unlocks","ownership",script("security_unlocks","指定证券限售解禁批次，按解禁时间范围",{"symbol":SYM,**RANGE},["symbol","start_date","end_date"],["stock_restricted_release_queue_em"],lambda c,**q:ownership(c,**q,kind="unlock"))),
 ("stock-board","get_boards","list",script("board_list","行业或概念板块列表",{"kind":choice("concept","industry"),"keyword":text()},["kind"],["stock_board_concept_name_em","stock_board_industry_name_em"],board_list)),
 ("stock-board","get_board_members","members",script("board_members","行业或概念成分股",{"kind":choice("concept","industry"),"board":text(),"symbol":SYM},["kind","board"],["stock_board_concept_cons_em","stock_board_industry_cons_em"],board_members)),
 ("stock-research","search_news","company",script("company_news","个股新闻标题、真实链接、发布日期",{"symbol":SYM,**RANGE,"keyword":text()},["symbol","start_date"],["stock_news_em"],news)),
 ("stock-research","get_research_forecasts","consensus",script("research_forecasts","机构盈利预测汇总（非实际财务数据）",{"symbol":SYM,"kind":choice("eps","profit",default="eps")},["symbol"],["stock_profit_forecast_ths"],research_forecast)),
 ("stock-research","get_investor_relations","investor_qa",script("investor_qa","互动易提问和回答（按提问日期）",{"symbol":SYM,**RANGE},["symbol","start_date","end_date"],["stock_irm_cninfo"],investor_qa)),
 ("stock-issuance","get_corporate_events","corporate",script("corporate_events","重大合同、分红及回购事件，分红按报告期，其余按公告日期",{"symbol":SYM,**RANGE,"kind":choice("contract","dividend","buyback")},["symbol","start_date","end_date","kind"],["stock_zdhtmx_em","stock_fhps_detail_em","stock_repurchase_em"],corporate_events)),
 ("stock-other","get_esg_ratings","sina_hz",script("esg_ratings","秩鼎ESG评级",{"symbol":SYM,**RANGE},["symbol","start_date","end_date"],["stock_esg_hz_sina"],esg)),
)
