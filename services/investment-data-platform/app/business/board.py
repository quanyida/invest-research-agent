from .common import *
async def concept_snapshot(c,board,item=None):
    fl=[Filter(("项目",),item)] if item else []
    return display(await collect(c,"stock_board_concept_info_ths",{"symbol":board},fl))
async def industry_quote(c,board,fields=None):
    return display(await collect(c,"stock_sector_spot",{"indicator":"新浪行业"},[Filter(("板块",),board)],fields or ()),fields=fields)
SCRIPTS=(
 script("concept_snapshot","同花顺概念板块当前信息，项目如涨跌幅",{"board":text(),"item":text()},["board"],["stock_board_concept_info_ths"],concept_snapshot),
 script("industry_quote","新浪行业板块行情、公司家数等，按板块名定位",{"board":text("官方新浪行业名称"),"fields":metrics("公司家数","平均价格","涨跌幅","总成交量","总成交额")},["board"],["stock_sector_spot"],industry_quote),
)
