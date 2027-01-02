"""Trusted document search: filter before sort, deduplication and pagination."""
from ..data import DataError
from ..documents import DocumentError
from .common import date_key, interval, ticker

MAPPING={
 "research_report":("stock_research_report_em","报告PDF链接","报告名称","股票代码","股票简称","日期","eastmoney"),
 "announcement":("stock_zh_a_disclosure_report_cninfo","公告链接","公告标题","代码","简称","公告时间","cninfo"),
 "investor_activity":("stock_zh_a_disclosure_relation_cninfo","公告链接","公告标题","代码","简称","公告时间","cninfo"),
}

ANNOUNCEMENT_CATEGORIES={
 "annual_report":"年报","interim_report":"半年报","quarter1":"一季报","quarter3":"三季报",
 "earnings_forecast":"业绩预告","dividend":"权益分派","board":"董事会","supervisory_board":"监事会",
 "shareholders_meeting":"股东大会","operations":"日常经营","corporate_governance":"公司治理",
 "intermediary_report":"中介报告","ipo":"首发","secondary_offering":"增发","equity_incentive":"股权激励",
 "rights_issue":"配股","unlock":"解禁","corporate_bond":"公司债","convertible_bond":"可转债",
 "other_financing":"其他融资","ownership_change":"股权变动","correction":"补充更正","clarification":"澄清致歉",
 "risk_warning":"风险提示","special_treatment":"特别处理和退市","delisting_period":"退市整理期",
}

def search_documents(data,docs,symbol,kind,published_from,published_to,*,market="A",category=None,
                     keyword=None,institution=None,offset=0,limit=5,refresh=False):
    # The pinned CNInfo functions index stock_id_map for nonempty symbols,
    # but only initialize it for 沪深京/基金. Do not advertise broken HK issuer queries.
    if market!="A":raise DataError("INVALID_ARGUMENTS","This pinned document provider supports A-share issuer queries only")
    try:code=ticker(symbol,market);a,b=interval(published_from,published_to)
    except ValueError as exc:raise DataError("INVALID_ARGUMENTS","Invalid security or publication interval") from exc
    if kind not in MAPPING or type(offset) is not int or offset<0 or type(limit) is not int or not 1<=limit<=100:
        raise DataError("INVALID_ARGUMENTS","Invalid document query")
    if any(v is not None and (not isinstance(v,str) or len(v)>100) for v in (category,keyword,institution)):
        raise DataError("INVALID_ARGUMENTS","Invalid document filter")
    name,url,title,code_field,company,released,source=MAPPING[kind]
    if kind=="research_report":
        if market!="A" or category is not None:
            raise DataError("INVALID_ARGUMENTS","Research report route is A-share only; category is not supported")
        params={"symbol":code}
    else:
        if institution is not None or (kind=="investor_activity" and category is not None):
            raise DataError("INVALID_ARGUMENTS","Filter does not apply to this document kind")
        params={"symbol":code,"market":"沪深京" if market=="A" else "港股","start_date":a,"end_date":b}
        if kind=="announcement":
            if category is not None:
                normalized=ANNOUNCEMENT_CATEGORIES.get(category,category)
                if normalized not in ANNOUNCEMENT_CATEGORIES.values():
                    raise DataError("INVALID_ARGUMENTS","Unknown business announcement category")
                params["category"]=normalized
            if keyword is not None:params["keyword"]=keyword
    raw=data.snapshot(name,params,"refresh" if refresh else "normal")
    rows=raw["data"].get("rows",[])
    if not isinstance(rows,list) or any(not isinstance(r,dict) for r in rows):
        raise DataError("UNSUPPORTED_RESULT","Document source is not a table")
    candidates=[];rejected=0;unknown_date=0
    for row in rows:
        try:
            if ticker(row.get(code_field),market)!=code:continue
        except (ValueError,TypeError):continue
        dt=date_key(row.get(released))
        if not dt:
            unknown_date+=1;continue
        if not a<=dt<=b:continue
        if keyword and keyword.casefold() not in str(row.get(title,"")).casefold():continue
        if institution and institution.casefold()!=str(row.get("机构","")).casefold():continue
        if not row.get(url):rejected+=1;continue
        try:canonical=docs._url(row[url])
        except DocumentError:rejected+=1;continue
        candidates.append((dt,canonical,row))
    ordered=sorted(candidates,key=lambda x:(x[0],x[1]),reverse=True)
    seen=set();unique=[]
    for dt,canonical,row in ordered:
        if canonical not in seen:
            seen.add(canonical);unique.append((dt,row))
    refs=[];out_rows=[]
    for dt,row in unique[offset:offset+limit]:
        try:
            ref=docs.register({"url":row[url],"title":row.get(title),"symbol":row.get(code_field),
                               "company_name":row.get(company),"report_date":dt,"source":source,"interface":name})
        except DocumentError:
            rejected+=1;continue
        if kind=="research_report" and row.get("机构"):ref["institution"]=str(row["机构"])[:160]
        refs.append(ref)
        # Reference metadata only; PDF evidence is collected at read_document.
        out_rows.append({"title":row.get(title),"published_at":dt,"institution":row.get("机构"),
                         "reference_id":ref["reference_id"],"url":ref["url"]})
    warnings=list(raw["quality"].get("warnings",[]))
    if rejected:warnings.append("DOCUMENT_REFERENCE_REJECTED")
    if unknown_date:warnings.append("UNPROVEN_PUBLICATION_DATE")
    total=len(unique)
    return {"meta":raw["meta"],"source":raw["source"],
            "data":{"type":"document_reference","references":refs,"rows":out_rows,
                    "query":{"symbol":code,"kind":kind,"published_from":a,"published_to":b},
                    "page":{"total_rows":total,"offset":offset,"returned_rows":len(refs),
                            "truncated":offset>0 or offset+limit<total,
                            "next_offset":offset+limit if offset+limit<total else None},
                    "source_rows_examined":len(rows)},
            "quality":{**raw["quality"],"status":"valid" if refs else "empty","warnings":warnings}}
