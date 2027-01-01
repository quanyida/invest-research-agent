from agent_service.tools.financial_scripts.common import *
async def concept_index(c,concept,start_date,end_date=None,fields=None):
    start,end=interval(start_date,end_date)
    return display(await collect(c,"stock_board_concept_index_ths",{"symbol":concept,"start_date":start,"end_date":end},[by_date(start,end)],fields or (),stop_exact=start==end),fields=fields)
async def concept_snapshot(c,concept,item=None):
    fl=[Filter(("项目",),item)] if item else []
    return display(await collect(c,"stock_board_concept_info_ths",{"symbol":concept},fl,stop_exact=bool(item)))
async def industry_quote(c,industry,fields=None):
    return display(await collect(c,"stock_sector_spot",{"indicator":"新浪行业"},[Filter(("板块",),industry)],fields or (),stop_exact=True),fields=fields)
async def industry_history(c,industry,start_date,end_date=None,fields=None):
    start,end=interval(start_date,end_date)
    return display(await collect(c,"stock_board_industry_hist_em",{"symbol":industry,"start_date":start,"end_date":end,"period":"日k","adjust":""},[by_date(start,end)],fields or (),stop_exact=start==end),fields=fields)
SCRIPTS=(
 script("concept_index","同花顺概念板块指数指定交易日/区间，点位不是个股价格",{"concept":text("官方概念板块名"),"start_date":day(),"end_date":day(),"fields":metrics("开盘价","最高价","最低价","收盘价","成交量","成交额")},["concept","start_date"],["stock_board_concept_index_ths"],concept_index),
 script("concept_snapshot","同花顺概念板块当前信息，项目如涨跌幅",{"concept":text(),"item":text()},["concept"],["stock_board_concept_info_ths"],concept_snapshot),
 script("industry_quote","新浪行业板块行情、公司家数等，按板块名定位",{"industry":text("官方新浪行业名称"),"fields":metrics("公司家数","平均价格","涨跌幅","总成交量","总成交额")},["industry"],["stock_sector_spot"],industry_quote),
 script("industry_history","东方财富行业板块日线历史",{"industry":text(),"start_date":day(),"end_date":day(),"fields":metrics("开盘","收盘","最高","最低","涨跌幅","成交量","成交额")},["industry","start_date"],["stock_board_industry_hist_em"],industry_history))
