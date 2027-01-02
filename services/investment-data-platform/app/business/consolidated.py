"""Reviewed business capability groups for the remaining pinned stock adapters.

No caller supplies an upstream function name or an arbitrary parameter map.
A business view selects one exact, deployment-owned route by semantic kind,
market and source. Its parameters are normalized before reaching DataService.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re
import json
from collections import defaultdict
from datetime import datetime
from ..data import DataError
from .common import (
    CODE, DATE, BoundTicker, Filter, BoundDate, a_prefixed, ticker, require_day,
    interval, text, choice, day, report_day, script, collect, display, catalog, present,
)
from .financial import period_end

# All selectors are business vocabulary, never interface names. A source is
# explicit where superficially similar datasets have different methodologies.
SELECTORS = ("kind", "source", "market")
FIELDS = {"type":"array","minItems":1,"maxItems":12,"uniqueItems":True,
          "items":text("原始数据字段名",120),"description":"可选原始字段；不填返回该数据集默认字段"}
DATE_KEYS = ("REPORT_DATE","报告期","报告日期","报告期末","报告期日期")
TRADE_KEYS = ("交易日","交易日期","日期","date","数据日期","交易时间")
PUBLIC_DESCRIPTIONS = {
    "symbol":"真实证券代码（A/B股六位、港股五位、美股ticker）",
    "security_id":"来源已验证的证券标识",
    "board":"板块名称或官方板块代码",
    "classification":"该数据集的分类口径",
    "window":"统计区间；不是财报报告期",
    "report_date":"报告期末日期",
    "trade_date":"交易日期",
    "date":"原始数据所要求的日期",
    "start_date":"查询起始日期",
    "end_date":"查询结束日期",
    "period":"统计或报告周期",
    "frequency":"行情采样频率",
    "adjustment":"复权口径",
    "scope":"目标市场或披露范围",
    "exchange":"交易所",
    "direction":"资金或持股方向",
    "side":"买入或卖出",
    "investor_type":"投资者类别",
    "change":"股东持股变化类型",
    "holder_category":"股东分类",
    "institution":"机构名称或标识",
    "person":"人员姓名",
    "branch_id":"营业部标识（须由官方列表取得）",
    "analyst_id":"分析师标识（须由排名列表取得）",
    "question_id":"互动平台提问标识",
    "fund_code":"基金代码",
    "status":"业务状态",
    "category":"业务类别",
    "industry":"行业名称",
    "index":"指数名称",
    "calendar":"报告/披露计划",
    "year_from":"起始年份",
    "year_to":"结束年份",
    "quarter":"财报季度",
    "time_from":"起始时间",
    "time_to":"结束时间",
    "start_at":"起始日期时间",
    "end_at":"结束日期时间",
    "first_page":"来源起始页",
    "last_page":"来源结束页",
    "event":"事件类别",
    "medium":"信息载体",
}
# Explicitly translated business enums used across data providers.
ENUMS = {
    "freq":{"day":"daily","week":"weekly","month":"monthly"},
    "adjust":{"none":"","forward":"qfq","backward":"hfq"},
    "adjust_factor":{"none":"","forward":"qfq","backward":"hfq","forward_factor":"qfq-factor","backward_factor":"hfq-factor"},
    "minutes":{"1":"1","5":"5","15":"15","30":"30","60":"60"},
    "ths_period":{"reported":"按报告期","q1":"一季度","q2":"二季度","q3":"三季度","q4":"四季度","annual":"按年度"},
    "statement":{"balance":"资产负债表","income":"利润表","cash_flow":"现金流量表"},
    "hk_period":{"annual":"年度","reported":"报告期"},
    "us_period":{"annual":"年报","single_quarter":"单季报","cumulative":"累计季报"},
    "flow_ths":{"today":"即时","3d":"3日排行","5d":"5日排行","10d":"10日排行","20d":"20日排行"},
    "flow_em":{"today":"今日","3d":"3日","5d":"5日","10d":"10日"},
    "flow_em_sector":{"today":"今日","5d":"5日","10d":"10日"},
    "flow_sector":{"industry":"行业资金流","concept":"概念资金流","region":"地域资金流"},
    "window_months":{"1m":"近一月","3m":"近三月","6m":"近六月","1y":"近一年"},
    "window_sina":{"5d":"5","10d":"10","30d":"30","60d":"60"},
    "window_branch":{"today":"当前交易日","3d":"近3日","5d":"近5日","10d":"近10日","30d":"近30日"},
    "direction_hsgt":{"north":"北向资金","south":"南向资金"},
    "holding_connect":{"north":"北向持股","sh":"沪股通持股","sz":"深股通持股","south":"南向持股"},
    "hot_xq":{"weekly_new":"本周新增","popular":"最热门"},
    "hot_market":{"all":"全部","A":"A股","HK":"港股","US":"美股"},
    "hot_time":{"today":"今日","hour":"1小时"},
    "side":{"buy":"买入","sell":"卖出"},
    "increase":{"increase":"增持","decrease":"减持"},
    "notice_category":{"all":"全部","major":"重大事项","financial":"财务报告","finance":"融资公告","risk":"风险提示","restructuring":"资产重组","change":"信息变更","holdings":"持股变动"},
    "dividend_kind":{"dividend":"分红","rights":"配股"},
    "hsgt_hold_market":{"north":"北向持股","sh":"沪股通持股","sz":"深股通持股","south":"南向持股"},
    "target_market":{"US":"us","HK":"hk"},
    "news_priority":{"all":"全部","important":"重点"},
    "vote_kind":{"index":"指数","stock":"股票"},
    "ipo_scope":{"all":"全部股票","sh_main":"沪市主板","star":"科创板","sz_main":"深市主板","chinext":"创业板","bj":"北交所"},
    "highlow_index":{"all":"all","sse50":"sz50","csi300":"hs300","csi500":"zz500"},
}

@dataclass(frozen=True)
class Binding:
    raw:str
    key:str
    transform:str
    schema:dict
    example:object

@dataclass(frozen=True)
class Variant:
    interface:str
    kind:str
    source:str
    market:str
    bindings:tuple[Binding,...]
    subject:str
    date_scope:str

def _fail(detail):
    raise DataError("INVALID_ARGUMENTS",detail)

def _doc_choices(desc):
    # Pinned docs use quoted choice members. Do not infer an enum merely
    # from example strings or unstructured descriptions.
    match=re.search(r"(?:choice(?:\s+of)?|从)\s*(\{[^}]+\})",desc,re.I)
    if not match:return []
    return list(dict.fromkeys(re.findall(r"""['"“]([^'"”]+)['"”]""",match[1])))

def _binding(interface, token):
    raw,expr=token.split("=",1)
    key,sep,transform=expr.partition(":")
    transform=transform or "text"
    p=next((p for p in catalog()[interface]["parameters"] if p["name"]==raw),None)
    if p is None:raise RuntimeError(f"{interface}: unexpected raw parameter {raw}")
    desc=PUBLIC_DESCRIPTIONS.get(key,key)
    ex=(catalog()[interface].get("example_params") or {}).get(raw,p.get("default"))
    if transform in ENUMS:
        options=ENUMS[transform];schema=choice(*options,desc=desc)
        example=next((k for k,v in options.items() if v==ex),next(iter(options)))
    elif transform=="documented":
        values=_doc_choices(p.get("description") or "")
        if not values:raise RuntimeError(f"{interface}.{raw}: no verified enum choices")
        schema=choice(*values,desc=desc)
        example=ex if ex in values else values[0]
    elif transform.startswith("literal/"):
        return Binding(raw,"",transform,{},transform.split("/",1)[1])
    elif transform in {"day","report","day_hyphen"}:
        schema=report_day(desc) if transform=="report" else day(desc);example="20240930"
    elif transform in {"a","a_upper","a_lower","a_suffix","cn_security_lower","cse_scope","b_lower","hk","hk4","us","us_em","security_ah","index_a","xq"}:
        schema=text(desc,32)
        example={"a":"600519","a_upper":"600519","a_lower":"600519","a_suffix":"600519",
                 "b_lower":"900901","hk":"00700","hk4":"00700","us":"MSFT","us_em":"105.MSFT",
                 "security_ah":"002008","index_a":"000001","xq":"SH600519","cn_security_lower":"SH600519","cse_scope":"all"}[transform]
    elif transform in {"industry_or_all","distribution_date"}:
        schema=text(desc+"；all 表示不限");example="all"
    elif transform in {"year","year_quarter","report_label"}:
        schema=report_day(desc+"；按报告期末日期或年末日期输入") if transform!="year" else {"type":"string","pattern":r"^(?:19|20)\d{2}$","description":desc}
        example="2024" if transform=="year" else "20240930"
    elif transform=="clock":
        schema={"type":"string","pattern":r"^\d{2}:\d{2}:\d{2}$","description":desc};example="09:30:00" if key=="time_from" else "15:00:00"
    elif transform=="timestamp":
        schema={"type":"string","pattern":r"^20\d{2}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$","description":desc};example="2024-09-30 09:30:00" if key=="start_at" else "2024-09-30 15:00:00"
    elif transform=="page":
        schema={"type":"integer","minimum":1,"maximum":50,"description":desc};example=1
    else:
        if transform!="text":raise RuntimeError(f"unknown transform {transform}")
        schema=text(desc,100);example=str(ex)[:100] if ex is not None and str(ex) else "示例"
    return Binding(raw,key,transform,schema,example)

def _encode(b,value):
    t=b.transform
    if t.startswith("literal/"):return b.example
    if t in ENUMS:return ENUMS[t][value]
    if t in {"text","documented","page"}:return value
    if t in {"day","report","day_hyphen"}:
        d=period_end(value) if t=="report" else require_day(value)
        return d[:4]+"-"+d[4:6]+"-"+d[6:] if t=="day_hyphen" else d
    if t=="industry_or_all":
        return "" if value=="all" else value
    if t=="distribution_date":
        if value=="all":return ""
        d=require_day(value);return d[:4]+"-"+d[4:6]+"-"+d[6:]
    if t=="cse_scope":
        return "全部" if value=="all" else ticker(value)
    if t=="cn_security_lower":
        v=str(value).upper()
        m=re.fullmatch(r"(SH|SZ|BJ)(\d{6})",v)
        if m:return v.lower()
        return a_prefixed(v).lower()
    if t=="a":return ticker(value)
    if t=="a_upper":return a_prefixed(value)
    if t=="a_lower":return a_prefixed(value).lower()
    if t=="a_suffix":
        x=a_prefixed(value);return x[2:]+"."+x[:2]
    if t=="b_lower":
        x=str(value).upper();m=re.fullmatch(r"(?:(SH|SZ))?([29]\d{5})",x)
        if not m:_fail("B-share symbol must be 900xxx or 200xxx")
        code=m[2];ex="SH" if code.startswith("9") else "SZ"
        if m[1] and m[1]!=ex:_fail("B-share market mismatch")
        return ex.lower()+code
    if t=="hk":return ticker(value,"HK")
    if t=="hk4":
        x=ticker(value,"HK")
        if x.startswith("0"):return x[1:]
        return x
    if t=="us":return ticker(value,"US").split(".")[1] if re.match(r"^\d+\.",str(value)) else ticker(value,"US")
    if t=="us_em":
        s=ticker(value,"US")
        if not re.match(r"^\d{2,3}\.",s):_fail("Use a provider security ID resolved from US securities data")
        return s
    if t=="security_ah":
        s=str(value).strip()
        return ticker(s,"HK") if re.fullmatch(r"(?:HK)?\d{1,5}",s,re.I) else ticker(s)
    if t=="index_a":
        if not re.fullmatch(r"\d{6}",str(value)):_fail("Index/security code must be 6 digits")
        return value
    if t=="xq":
        s=str(value).upper()
        if re.fullmatch(r"(?:SH|SZ|BJ)\d{6}",s):return s
        if re.fullmatch(r"\d{6}",s):return a_prefixed(s)
        return ticker(s,"US")
    if t=="year":return value
    if t in {"year_quarter","report_label"}:
        d=period_end(value);n={"0331":1,"0630":2,"0930":3,"1231":4}[d[4:]]
        return d[:4]+str(n) if t=="year_quarter" else d[:4]+["一季","半年报","三季","年报"][n-1]
    if t=="clock":datetime.strptime(value,"%H:%M:%S");return value
    if t=="timestamp":datetime.strptime(value,"%Y-%m-%d %H:%M:%S");return value
    raise RuntimeError(t)

def _read_groups():
    groups={}; current=None; seen=set()
    path=Path(__file__).with_name("consolidated_routes.txt")
    for line_no,raw in enumerate(path.read_text("utf8").splitlines(),1):
        line=raw.strip()
        if not line or line.startswith("#"):continue
        if line.startswith("@"):
            skill,endpoint,view,description=line[1:].split("|",3)
            current=(skill.strip(),endpoint,view,description)
            if current in groups:raise RuntimeError(f"duplicate group {current}")
            groups[current]=[]
            continue
        if current is None:raise RuntimeError(f"orphan route line {line_no}")
        interface,kind,source,market,params,subject,date_scope=line.split("|")
        if interface in seen:raise RuntimeError(f"duplicate adapter {interface}")
        seen.add(interface)
        if interface not in catalog():raise RuntimeError(f"unknown interface {interface}")
        bindings=tuple(_binding(interface,t) for t in params.split(",") if t)
        passed={b.raw for b in bindings}
        declared={p["name"]:p for p in catalog()[interface]["parameters"]}
        # Never inherit a sample security/date/default from AKShare. Only
        # optional credential parameters may be omitted; they are never exposed.
        if passed!=set(declared)-{k for k,p in declared.items() if k in {"token","cookie"} and not p["required"]}:
            raise RuntimeError(f"incomplete mapping {interface}: {passed} vs {set(declared)}")
        groups[current].append(Variant(interface,kind,source,market,bindings,subject,date_scope))
    return groups

GROUPS=_read_groups()

def choose_variant(variants,query):
    selected=[v for v in variants if all(k not in query or not query[k] or getattr(v,k)==query[k] for k in SELECTORS)]
    if len(selected)!=1:
        _fail("Specify a unique supported kind/source/market combination: "+"; ".join(f"{v.kind}/{v.source}/{v.market}" for v in variants)[:800])
    return selected[0]

def _request(variant,query):
    inputs={b.key:b for b in variant.bindings if b.key}
    allowed=set(inputs)|set(SELECTORS)|{"fields","filter_symbol"}
    if set(query)-allowed:
        _fail("Fields not applicable to the selected business variant: "+",".join(sorted(set(query)-allowed)))
    if "filter_symbol" in query and not _can_filter(variant):
        _fail("Selected dataset does not declare security identity for filtering")
    missing=set(inputs)-set(query)
    if missing:_fail("Missing business query fields: "+",".join(sorted(missing)))
    from jsonschema import Draft202012Validator,ValidationError
    result={}
    for b in variant.bindings:
        value=query.get(b.key)
        try:
            if b.key:Draft202012Validator(b.schema).validate(value)
            result[b.raw]=_encode(b,value)
        except (ValueError,KeyError,TypeError,ValidationError):
            _fail("Invalid business field "+b.key)
    for a,b in (("start_date","end_date"),("start_at","end_at"),("year_from","year_to"),("time_from","time_to"),("first_page","last_page")):
        if a in query and b in query:
            x,y=query[a],query[b]
            if a=="start_date":interval(x,y)
            elif x>y:_fail("Reversed query interval")
    if "first_page" in query and query["last_page"]-query["first_page"]>9:_fail("At most ten upstream pages per query")
    if variant.interface in {"stock_zh_a_hist_min_em","stock_hk_hist_min_em"} and query.get("frequency")=="1" and query.get("adjustment")!="none":
        _fail("One-minute series does not support adjusted prices")
    return result

def public_query(variant):
    return {"kind":variant.kind,"source":variant.source,"market":variant.market,
            **{b.key:b.example for b in variant.bindings if b.key}}

def _can_filter(v):
    return v.subject=="market" and v.market in {"A","HK","US","B","SH","SZ","BJ","STAR","CHINEXT"} and any(
        f["name"] in CODE for f in catalog()[v.interface].get("response_fields",[]))

def _identity(value,market):
    v=str(value).strip().upper()
    if market=="US" or (market=="global" and not re.fullmatch(r"(?:SH|SZ|BJ)\d{6}",v) and re.fullmatch(r"[A-Z][A-Z0-9.-]{0,14}",v)):
        return v.split(".",1)[1] if re.match(r"^\d{2,3}\.",v) else v
    if market=="HK" or (market=="AH" and re.fullmatch(r"(?:HK)?\d{1,5}",v)):
        return ticker(v,"HK")
    m=re.fullmatch(r"(?:(SH|SZ|BJ)\.?)?(\d{6})(?:\.(SH|SZ|BJ))?",v)
    if not m or m[1] and m[3] and m[1]!=m[3]:raise ValueError("unsupported code")
    return m[2]

@dataclass(frozen=True)
class SecurityFilter:
    symbol:str
    market:str
    bound:bool
    keys:tuple=CODE
    kind:str="ticker"
    def match(self,row):
        values=[row[k] for k in self.keys if k in row and present(row[k])]
        if not values:return True if self.bound else False
        try:
            wanted=_identity(self.symbol,self.market)
            def exchange(value):
                code=str(value).strip().upper()
                m=re.fullmatch(r"(?:(SH|SZ|BJ)\.?)?\d{6}(?:\.(SH|SZ|BJ))?",code)
                return (m[1] or m[2]) if m else None
            target_exchange=exchange(self.symbol) or (self.market if self.market in {"SH","SZ","BJ"} else None)
            if target_exchange and self.market in {"SH","SZ","BJ"} and target_exchange!=self.market:return False
            return all(_identity(v,self.market)==wanted and (not target_exchange or not exchange(v) or exchange(v)==target_exchange) for v in values)
        except ValueError:return False

def _filters(variant,query,params):
    fs=[]
    if variant.subject=="single" and "symbol" in query:
        fs.append(SecurityFilter(query["symbol"],variant.market,True))
    if "filter_symbol" in query:
        _identity(query["filter_symbol"],variant.market)
        fs.append(SecurityFilter(query["filter_symbol"],variant.market,False))
    if variant.date_scope=="report" and "report_date" in query:
        d=period_end(query["report_date"]);fs.append(BoundDate(DATE_KEYS,(d,d),"date"))
    elif variant.date_scope=="trade" and "trade_date" in query:
        d=require_day(query["trade_date"]);fs.append(BoundDate(TRADE_KEYS,(d,d),"date"))
    elif variant.date_scope=="range" and "start_date" in query and "end_date" in query:
        a,b=interval(query["start_date"],query["end_date"])
        fs.append(BoundDate(TRADE_KEYS,(a,b),"date"))
    return fs

def _schema(variants):
    props={}
    for key in SELECTORS:
        vals=list(dict.fromkeys(getattr(v,key) for v in variants))
        # Retain one-valued selectors in description and schema, but no
        # mandatory boilerplate. Kind must identify the logical operation.
        props[key]=choice(*vals,default=vals[0] if len(vals)==1 else None,
                          desc={"kind":"业务数据类别","source":"数据来源，歧义时必须指定","market":"数据适用市场"}[key])
    required=["kind"] if len(props["kind"]["enum"])>1 else []
    by_key=defaultdict(list)
    for v in variants:
        for b in v.bindings:
            if b.key:by_key[b.key].append(b.schema)
    for key,schemas in by_key.items():
        first=dict(schemas[0])
        if all("enum" in s for s in schemas):
            first["enum"]=list(dict.fromkeys(x for s in schemas for x in s["enum"]))
        elif any(s!=schemas[0] for s in schemas):
            # A common business key can have different source-specific
            # refinements. Exact chosen-variant schema is checked on execution.
            if all(s.get("type")=="string" for s in schemas):first=text(PUBLIC_DESCRIPTIONS.get(key,key),120)
            else:raise RuntimeError(f"inconsistent parameter types for {key}")
        props[key]=first
        if len(schemas)==len(variants):required.append(key)
    if any(_can_filter(v) for v in variants):
        props["filter_symbol"]=text("仅该市场清单包含明确证券代码时过滤目标证券，非上游参数",32)
    props["fields"]=FIELDS
    return props,required

INTERNAL_GROUPS={("get_quotes","alternative_bars"),("get_trade_ticks","intraday_trades"),("get_quotes","minute_bars"),("get_board_quotes","board_series"),("get_financial_statements","statement_alternatives"),("get_exchange_rates","connect_rates")}

# Internal names retained in the compatibility Skill manifest for historical Eval cases.
SCRIPT_PREFIX={("get_block_trades","block_trade_statistics"):"trade_events",("get_market_valuation","aggregate_valuation"):"valuation"}

def build_routes():
    for (skill,endpoint,view,description),variants in GROUPS.items():
        if (endpoint,view) in INTERNAL_GROUPS:continue
        variants=tuple(variants)
        keys={(v.kind,v.source,v.market) for v in variants}
        if len(keys)!=len(variants):raise RuntimeError(f"ambiguous selectors in {endpoint}/{view}")
        props,required=_schema(variants)
        # Compact per-variant required fields, not upstream names or opaque args.
        details="；".join(f"{v.kind}/{v.source}/{v.market}: "+(",".join(b.key for b in v.bindings if b.key) or "无其它参数") for v in variants)
        async def handle(c,_variants=variants,**query):
            v=choose_variant(_variants,query)
            params=_request(v,query)
            fields=query.get("fields") or ()
            labels=("企业名称","股票名称","股票简称","证券简称","简称","公司名称","基金代码","基金名称","股东名称",
                    "机构名称","行业名称","板块名称","名称","name","code","指数","营业部名称","分析师名称","货币种类")
            expected={f["name"] for f in catalog()[v.interface].get("response_fields",[])}
            ds=await collect(c,v.interface,params,_filters(v,query,params),fields,
                             identity_fields=[k for k in labels if k in expected])
            out=display(ds,fields=fields or None)
            out.update(business_kind=v.kind,provider=v.source,market=v.market,
                       subject_scope=v.subject,query_scope={k:x for k,x in query.items() if k not in SELECTORS and k!="fields"})
            return out
        spec=script(SCRIPT_PREFIX.get((endpoint,view),endpoint.removeprefix("get_"))+"_"+view,description+"。适用组合（需填写其参数）："+details,props,required,[v.interface for v in variants],handle)
        exact=[]
        for v in variants:
            selector={k:{"const":getattr(v,k)} for k in SELECTORS}
            vp={**selector,**{b.key:b.schema for b in v.bindings if b.key},"fields":FIELDS}
            if _can_filter(v):vp["filter_symbol"]=props["filter_symbol"]
            vr=[b.key for b in v.bindings if b.key]
            if len({w.kind for w in variants})>1:vr.append("kind")
            if sum(w.kind==v.kind for w in variants)>1:vr.extend(["source","market"])
            exact.append({"type":"object","properties":vp,"required":vr,"additionalProperties":False})
        # Transport may use compact family properties, but the deployment
        # contract and Agent validation keep every variant's exact schema.
        spec.schema["oneOf"]=exact
        yield skill,endpoint,view,spec

ROUTE_SPECS=tuple(build_routes())
