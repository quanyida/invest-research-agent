from .common import *
async def institution_research(c,symbol,start_date,fields=None):
    code=ticker(symbol);d=require_day(start_date)
    return display(await collect(c,"stock_jgdy_tj_em",{"date":d},[by_code(code)],fields or ()),fields=fields)
async def analyst_rank(c,year,rank=1,source="eastmoney",market="A"):
    data=await collect(c,"stock_analyst_rank_em",{"year":year})
    rows=data.records
    matched=[r for r in rows if str(r["values"].get("序号"))==str(rank)]
    if not matched and rank==1 and len(rows)==1:
        # A source may return a single row without a rank label; report the
        # source row, not a proven ranking.
        matched=[{**rows[0],"scope":"unverified"}]
    data.records=matched
    out=display(data);out["requested_rank"]=rank
    if matched and matched[0]["scope"]=="unverified":out["issues"].append("rank_not_proven")
    return out
SCRIPTS=(
 script("institution_research","东方财富机构调研统计，自指定起始日期查询某公司接待机构数量",{"symbol":text("A股代码"),"start_date":day(),"fields":metrics("接待机构数量","接待日期","公告日期","接待方式","接待地点")},["symbol","start_date"],["stock_jgdy_tj_em"],institution_research),
 script("analyst_rank","东方财富指定年份分析师指数排行榜，按序号定位；缺序号不得声称榜首已证实",{"year":{"type":"string","pattern":r"^20\d{2}$"},"rank":{"type":"integer","minimum":1,"maximum":500,"default":1},"source":choice("eastmoney",default="eastmoney"),"market":choice("A",default="A")},["year"],["stock_analyst_rank_em"],analyst_rank))
