"""Conservative, lexical proof of a Run-local financial result's scope.

The catalog identifies possible parameters, not their executed values. A result
can suppress replacement discovery only when actual audit arguments and the
same raw evidence row support the explicitly requested scope and fields.
Unknown natural-language scope deliberately permits further discovery.
"""
from __future__ import annotations

from datetime import date
import json
import math
import re


def norm(value):
    return re.sub(r"\s+", "", str(value)).casefold()


_CODE_LABELS = frozenset(map(norm, ("代码", "股票代码", "证券代码", "证券编号", "证券标识", "股票编号",
                                    "symbol", "code", "ticker", "security_code", "stock_code", "secu_code", "ts_code")))
_NAME_LABELS = frozenset(map(norm, ("名称", "股票名称", "证券名称", "股票简称", "证券简称", "公司名称",
                                    "公司简称", "主体", "研究主体", "name", "company_name", "security_name", "stock_name")))
_REPORT_LABELS = frozenset(map(norm, ("报告期", "报告日期", "报表日期", "财报日期", "会计期间", "报告期末",
                                      "截止日期", "截止日", "期末日期", "report_date", "report_period",
                                      "reporting_period", "report_date_name", "end_date", "period")))
_DATE_LABELS = frozenset(map(norm, ("日期", "交易日期", "交易日", "交易时间", "时间", "统计日期", "接待日期",
                                    "调研日期", "date", "trade_date", "datetime", "trade_time", "timestamp")))
_MARKET_LABELS = frozenset(map(norm, ("市场", "交易市场", "证券市场", "交易所", "market", "exchange", "exchange_code")))
_CODE_PARAMS = {"symbol","code","ticker","stock","stock_code","security_code","secu_code","ts_code"}
_DATE_PARAMS = {"date","trade_date","report_date","report_period","reporting_period","end_date","start_date",
                "start_time","end_time"}
_MARKET_PARAMS = {"market","exchange","exchange_code"}
_ASSIGN = re.compile(r'\b([A-Za-z_]\w*)\s*=\s*(?:"([^"]*)"|\'([^\']*)\'|([^,\s，；;。)）]+))')
_CODE = re.compile(r"(?<![A-Za-z0-9_.])(?:(?P<prefix>SH|SZ|BJ|HK)[.:-]?(?P<pdigits>\d{4,6})|(?P<sdigits>\d{4,6})[.:-](?P<suffix>SH|SZ|BJ|HK)|(?P<bare>\d{6}))(?![A-Za-z0-9_.])", re.I)
_DATE = re.compile(r"(?<!\d)(20\d{2})(?:[-/.年](\d{1,2})[-/.月](\d{1,2})日?|(\d{2})(\d{2}))(?!\d)")
_REPORT = re.compile(r"(?<!\d)(20\d{2})\s*年?\s*(?:第?\s*([一二三四1234])\s*季(?:度|报)?|Q([1-4])|上半年|中报|半年度|年度报告|年度|年报|年底|年末|全年)",re.I)
_YEAR = re.compile(r"(?<!\d)20\d{2}\s*年")
_MARKETS = {"沪深京a股":"a","沪深a股":"shsz","沪市a股":"sh","深市a股":"sz","京市a股":"bj",
            "上海证券交易所":"sh","深圳证券交易所":"sz","北京证券交易所":"bj","香港联交所":"hk",
            "香港交易所":"hk","沪市":"sh","深市":"sz","北交所":"bj","港股":"hk","美股":"us",
            "科创板":"star","创业板":"gem","a股":"a","sh":"sh","sz":"sz","bj":"bj","hk":"hk","us":"us",
            "sse":"sh","szse":"sz","hkex":"hk","上交所":"sh","深交所":"sz","香港":"hk","上海":"sh","深圳":"sz"}
_MARKET_TERMS = tuple(sorted((k for k in _MARKETS if len(k)>2 or any(ord(c)>127 for c in k)),key=len,reverse=True))


def _market(value):
    return _MARKETS.get(norm(value))


def _market_in(text):
    text=norm(text)
    found=[]
    for term in _MARKET_TERMS:
        if term in text:
            found.append(_MARKETS[term])
            text=text.replace(term,"")
    return set(found)


def _market_matches(actual, wanted):
    return actual==wanted or wanted=="a" and actual in {"shsz","sh","sz","bj","star","gem"} or wanted=="shsz" and actual in {"sh","sz","star","gem"}


def _ticker(value):
    if value is None or isinstance(value,(bool,dict,list)) or norm(value) in {"none","null","nan","nat"}:
        return None
    text=norm(value)
    if _market(value):
        return None
    if re.fullmatch(r"[a-z]{1,6}(?:[.-][a-z]{1,3})?",text):
        return (text.upper(),"")  # explicit US-style ticker, not inferred from prose
    if re.fullmatch(r"\d{4,5}",text):
        return (text,"")
    matches=list(_CODE.finditer(text))
    if len(matches)!=1 or matches[0].group(0)!=text:
        return None
    m=matches[0]
    prefix=(m["prefix"] or m["suffix"] or "").casefold()
    digits=m["pdigits"] or m["sdigits"] or m["bare"]
    if prefix=="hk" and len(digits)>5:
        return None
    return (str(int(digits)).zfill(5) if prefix=="hk" else digits,prefix)


def _same_ticker(actual,wanted):
    if actual is None or wanted is None:
        return False
    a,am=actual; w,wm=wanted
    # Preserve exchange conflicts; HK representations may pad to 5 digits.
    if (am=="hk" and len(w)>5) or (wm=="hk" and len(a)>5):
        return False
    return (a==w or (am=="hk" or wm=="hk") and a.isdigit() and w.isdigit() and int(a)==int(w)) and (not am or not wm or am==wm)


def _date(y,m,d):
    try:
        return date(int(y),int(m),int(d)).strftime("%Y%m%d")
    except (ValueError,TypeError):
        return None


def _dates(text):
    text=str(text)
    matches=list(_DATE.finditer(text))
    exact={_date(m[1],m[2] or m[4],m[3] or m[5]) for m in matches}
    quarters=[]
    for m in _REPORT.finditer(text):
        n=m[2] or m[3]
        if n:
            quarter="一二三四".find(n)+1 if n in "一二三四" else int(n)
        elif any(w in m[0] for w in ("上半年","中报","半年度")):
            quarter=2
        else:
            quarter=4
        month,day=((3,31),(6,30),(9,30),(12,31))[quarter-1]
        quarters.append(_date(m[1],month,day))
    found=exact|set(quarters)
    # A year or malformed date without a resolved date is not a proof of period.
    unresolved=(None in found or bool(_YEAR.search(text) and not found)
                or bool(re.search(r"去年|今年|上[季月]度?|本[季月]度?|最近|最新|截至|自.*以来|从.*起",text)))
    return found-{None},bool(quarters),unresolved


def _one_date(value):
    text=str(value)
    dates,_,uncertain=_dates(text)
    # Exact date or ISO timestamp only (not arbitrary text containing a date).
    if not uncertain and len(dates)==1:
        if _DATE.match(text.strip()) or _REPORT.fullmatch(text.strip().removesuffix("报告")) or _REPORT.fullmatch(text.strip()):
            return next(iter(dates))
    return None


def _present(value):
    if value is None or isinstance(value,(dict,list,tuple,bool)):
        return False
    if isinstance(value,float) and not math.isfinite(value):
        return False
    return norm(value) not in {"","-","--","nan","nat","none","null","n/a"}


def _assigned(clause):
    return {m[1]:next(v for v in m.groups()[1:] if v is not None) for m in _ASSIGN.finditer(clause)}


def _equal_arg(key,actual,wanted):
    if key in _DATE_PARAMS and _one_date(wanted):
        return _one_date(actual)==_one_date(wanted)
    if key in _CODE_PARAMS and _ticker(wanted):
        return _same_ticker(_ticker(actual),_ticker(wanted))
    if key in _MARKET_PARAMS or key=="symbol" and _market(wanted):
        return _market_matches(_market(actual),_market(wanted)) if _market(wanted) else norm(actual)==norm(wanted)
    return norm(actual)==norm(wanted)


def _scope(clause):
    # Do not accidentally interpret quarter-end 8-digit dates as stock codes.
    assigned=_assigned(clause)
    codes={_ticker(m[0]) for m in _CODE.finditer(clause)}-{None}
    codes.update(t for k,v in assigned.items() if k in _CODE_PARAMS and (t:=_ticker(v)))
    dates,report,uncertain=_dates(clause)
    markets=_market_in(clause)
    markets.update(m for k,v in assigned.items() if k in (*_MARKET_PARAMS,"symbol") and (m:=_market(v)))
    markets.update(code[1] for code in codes if code[1])
    # A generic market plus a more precise exchange is consistent.
    markets={m for m in markets if not any(m!=n and _market_matches(n,m) for n in markets)}
    unknown_assignment=any(
        (k in _CODE_PARAMS and not _ticker(v) and not _market(v))
        or (k in _DATE_PARAMS and not _one_date(v))
        or (k in _MARKET_PARAMS and not _market(v))
        for k,v in assigned.items())
    return codes,dates,report,uncertain or unknown_assignment or bool(re.search(r"\b\d{1,2}:\d{2}\b",clause)),markets,assigned


def _args_fit(args,props,codes,day,markets,assigned,clause):
    if not isinstance(args,dict):
        return False
    if any(k not in args or not _equal_arg(k,args[k],v) for k,v in assigned.items()):
        return False
    for k in _CODE_PARAMS & props.keys():
        if codes:
            if k not in args:
                return False
            actual=_ticker(args[k])
            if actual is not None:
                if any(not _same_ticker(actual,wanted) for wanted in codes):
                    return False
            elif k!="symbol" or not _market(args[k]):
                return False
            elif markets and not all(_market_matches(_market(args[k]),m) for m in markets):
                return False
    if day:
        for k in _DATE_PARAMS & props.keys():
            if k not in args:
                return False
            actual=_one_date(args[k])
            if actual is None:
                return False
            if k.startswith("start_"):
                if actual>day:return False
            elif k.startswith("end_") and ("start_"+k[4:]) in props:
                if actual<day:return False
            elif actual!=day:
                return False
    for k in _MARKET_PARAMS & props.keys():
        if markets and (k not in args or not all(_market_matches(_market(args[k]),m) for m in markets)):
            return False
    if "symbol" in props and markets and _market(args.get("symbol")) and not all(
            _market_matches(_market(args["symbol"]),m) for m in markets):
        return False
    if "period" in props:
        wanted=next((v for k,v in (("日线","daily"),("周线","weekly"),("月线","monthly")) if k in clause),None)
        minutes=re.search(r"(\d+)\s*分钟",clause)
        if minutes:wanted=minutes[1]
        if wanted is not None and args.get("period")!=wanted:
            return False
    if "adjust" in props:
        wanted=next((v for k,v in (("不复权",""),("前复权","qfq"),("后复权","hfq")) if k in clause),None)
        if wanted is not None and args.get("adjust")!=wanted:
            return False
    return True


def _matching_name(row,remainder):
    names=[norm(v) for k,v in row.items() if k in _NAME_LABELS and _present(v)]
    return bool(names and any(len(n)>=2 and n==remainder for n in names))


def _named_before_code(clause):
    # If a code is accompanied by a Chinese name, reject a conflicting available
    # name label. Generic "股票代码"/"股票" prefixes do not assert a subject name.
    candidates=[]
    for m in _CODE.finditer(clause):
        prefix=clause[:m.start()].rstrip("（( \t:：")
        hit=re.search(r"[\u4e00-\u9fff]{2,30}$",prefix)
        if not hit:continue
        name=re.split(r"查询|获取|比较|分析|关于|其中|中|对比|以及|股票代码|证券代码",hit[0])[-1]
        if len(name)>=2 and name not in {"股票","证券","代码","个股","公司","上市公司","数据","主体"}:
            candidates.append(norm(name))
    return candidates


def _scope_remainder(clause,fields,focused,exact,descriptor):
    text=norm(clause)
    # Only a bare schema/metric query can be treated as unscoped. Unparsed
    # subject or timeframe text remains and causes conservative expansion.
    # A provider token can also be a listed company's actual name (e.g.
    # 东方财富). Remove only the concrete dataset leaf, not provider labels.
    leaf=re.split(r"[-–—]",descriptor)[-1].split("；")[0]
    for part in sorted({*fields,*exact,leaf,focused or ""},key=len,reverse=True):
        if part:text=text.replace(norm(part),"")
    text=_ASSIGN.sub("",text)
    text=_CODE.sub("",text)
    text=_DATE.sub("",text)
    text=_REPORT.sub("",text)
    for m in _MARKET_TERMS:text=text.replace(m,"")
    text=re.sub(r"查询|获取|查找|查|需要|使用|调用|指定接口|接口|工具|原始|返回|提供|目标|数据|字段|指标|金额|数值|具体|请|原值|结果|明细|统计|股票代码|证券代码|股票|个股|报告期|交易日|不复权|前复权|后复权|日线|周线|月线|的|及|与|和|中|在|[^\w\u4e00-\u9fff]+","",text)
    return text


def _rows(evidence,name):
    raw=evidence.get("source_raw_json")
    try:
        obj=json.loads(raw) if isinstance(raw,str) else raw
        if not isinstance(obj,dict) or evidence.get("source_interface") not in (None,name):
            return []
        if isinstance(obj.get("meta"),dict) and obj["meta"].get("interface") not in (None,name):
            return []
        data=obj["data"]
        cols=data.get("columns") or []
        rows=data.get("rows") or []
        if not isinstance(rows,list) or not isinstance(cols,list):
            return []
        result=[]
        for r in rows:
            if isinstance(r,dict):items=r.items()
            elif isinstance(r,list) and len(r)==len(cols) and len(set(map(norm,cols)))==len(cols):items=zip(cols,r)
            else:continue
            row={norm(k):v for k,v in items}
            if row:result.append(row)
        return result
    except (TypeError,ValueError,KeyError,AttributeError):
        return []


def scope_requested(clause,fields,focused,exact,descriptor):
    codes,dates,_,unknown,markets,assigned=_scope(clause)
    return bool(codes or dates or unknown or markets or assigned
                or _scope_remainder(clause,fields,focused,exact,descriptor))


def record_fits(name,clause,fields,focused,exact,definition,descriptor,record,report_category=False):
    evidence=getattr(record,"evidence",None)
    if record.status!="ok" or not isinstance(evidence,dict) or evidence.get("empty_result"):
        return False
    codes,dates,report,unknown,markets,assigned=_scope(clause)
    if unknown or len(dates)>1 or len(markets)>1:
        return False  # ambiguous/range time scope is never proved by a single row
    day=next(iter(dates),None)
    remainder=_scope_remainder(clause,fields,focused,exact,descriptor)
    props=definition.parameters_schema().get("properties",{})
    args=getattr(record,"args",None)
    if not _args_fit(args,props,codes,day,markets,assigned,clause):
        return False
    rows=_rows(evidence,name)
    if not rows:return False
    requested=fields
    actual_codes=[t for k in _CODE_PARAMS & props.keys() if (t:=_ticker(args.get(k))) and args.get(k) is not None]
    preceding=_named_before_code(clause) if codes else []
    report_scope=(report or report_category or any("报告期" in str(props[k].get("description","")) or
                  "XXXX0331" in str(props[k].get("description","")) for k in _DATE_PARAMS & props.keys()))
    labels=_REPORT_LABELS if report_scope else _DATE_LABELS
    # A date in a disclosure/announcement field is not proof of reporting period.
    def row_fits(r,code=None):
        if requested and not all(_present(r.get(f)) for f in requested):return False
        identities=[*actual_codes,code] if code else actual_codes
        if identities:
            raw_codes=[_ticker(v) for k,v in r.items() if k in _CODE_LABELS and _present(v)]
            if not raw_codes or not all(_same_ticker(t,wanted) for t in raw_codes for wanted in identities):
                return False
        names=[norm(v) for k,v in r.items() if k in _NAME_LABELS and _present(v)]
        if preceding and names and not any(n in p or p in n for n in names for p in preceding):
            return False
        if not codes and remainder and not _matching_name(r,remainder):
            return False
        if day:
            values=[_one_date(v) for k,v in r.items() if k in labels and _present(v)]
            if not values or any(v!=day for v in values):return False
        if markets:
            raw_markets=[_market(v) for k,v in r.items() if k in _MARKET_LABELS and _present(v)]
            raw_markets += [t[1] for k,v in r.items() if k in _CODE_LABELS and (t:=_ticker(v)) and t[1]]
            bound=[_market(args.get(k)) for k in (*_MARKET_PARAMS,"symbol") if _market(args.get(k))]
            for wanted in markets:
                if raw_markets and any(not _market_matches(m,wanted) for m in raw_markets):
                    return False
                if not raw_markets and not any(_market_matches(m,wanted) for m in bound):
                    return False
        return True
    # Each requested ticker needs its own matching row with all fields, date
    # and market; do not combine unrelated rows to manufacture coverage.
    return all(any(row_fits(r,code) for r in rows) for code in codes) if codes else any(row_fits(r) for r in rows)
