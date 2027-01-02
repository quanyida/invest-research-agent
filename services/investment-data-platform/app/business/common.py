"""Deterministic contracts and source-aware table selection for deployed skills."""
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal, InvalidOperation
from functools import lru_cache
import json, re
from typing import Callable
from pathlib import Path
CATALOG_PATH = Path(__file__).resolve().parents[1] / "providers" / "catalog.json"

@lru_cache(maxsize=1)
def catalog():
    return {r["name"]:r for r in json.loads(CATALOG_PATH.read_text("utf8"))["interfaces"]}

def text(desc="", max_length=64):
    return {"type":"string","minLength":1,"maxLength":max_length,"description":desc}

def choice(*values,default=None,desc=""):
    s={"type":"string","enum":list(values),"description":desc}
    if default is not None:s["default"]=default
    return s

def day(desc="YYYYMMDD or YYYY-MM-DD"):
    return {"type":"string","pattern":r"^(?:20\d{6}|20\d{2}-\d{2}-\d{2})$","description":desc}

def report_day(desc="报告期末 YYYYMMDD 或 YYYY-MM-DD"):
    return {"type":"string","pattern":r"^(?:20\d{2}(?:0331|0630|0930|1231)|20\d{2}-(?:03-31|06-30|09-30|12-31))$","description":desc}

def metrics(*values):
    return {"type":"array","minItems":1,"maxItems":12,"uniqueItems":True,
            "items":{"type":"string","enum":list(values)},"description":"所需指标；不填则提供可用原始字段"}

def date_key(v):
    if not isinstance(v,str):return None
    s=v.strip()
    try:
        if re.fullmatch(r"\d{8}",s):return datetime.strptime(s,"%Y%m%d").strftime("%Y%m%d")
        if re.match(r"^\d{4}-\d{2}-\d{2}(?:$|[ T])",s):return datetime.strptime(s[:10],"%Y-%m-%d").strftime("%Y%m%d")
    except ValueError:pass
    return None

def require_day(v):
    d=date_key(v)
    if d is None:raise ValueError("invalid_date")
    return d

def interval(start,end=None):
    a,b=require_day(start),require_day(end or start)
    if a>b:raise ValueError("date_range_reversed")
    return a,b

def ticker(value,market="A"):
    value=str(value).strip().upper()
    if market=="A":
        m=re.fullmatch(r"(?:(SH|SZ|BJ)[.]?)?(\d{6})(?:[.](SH|SZ|BJ))?",value)
        if not m or m[1] and m[3] and m[1]!=m[3]:raise ValueError("invalid_a_share_code")
        code=m[2]
        exch="SH" if code[0]=="6" else "SZ" if code[0] in "03" else "BJ" if code[0] in "48" or code.startswith("92") else None
        if (m[1] or m[3]) and (m[1] or m[3])!=exch:raise ValueError("conflicting_exchange")
        return code
    if market=="HK":
        m=re.fullmatch(r"(?:HK[.]?)?(\d{1,5})(?:[.]HK)?",value)
        if not m:raise ValueError("invalid_hk_code")
        return m[1].zfill(5)
    if not re.fullmatch(r"(?:\d{2,3}\.)?[A-Z][A-Z0-9.-]{0,14}",value):raise ValueError("invalid_us_ticker")
    return value

def a_prefixed(value):
    raw=str(value).upper();code=ticker(raw)
    explicit=raw[:2] if raw[:2] in {"SH","SZ","BJ"} else raw[-2:] if raw[-2:] in {"SH","SZ","BJ"} else ""
    inferred="SH" if code[0]=="6" else "SZ" if code[0] in "03" else "BJ" if code[0] in "48" or code.startswith("92") else ""
    if not inferred or explicit and explicit!=inferred:raise ValueError("conflicting_exchange")
    return inferred+code

def present(v):
    return v is not None and not isinstance(v,(dict,list,bool)) and str(v).strip().lower() not in {"","nan","nat","null","none","--","-"}

def unit_for(interface,field):
    for f in catalog()[interface].get("response_fields",[]):
        if f["name"]==field:
            m=re.search(r"单位[：:]\s*([^\s；;，。]+)",str(f.get("description") or ""))
            if m:return m[1]
    return None

@dataclass(frozen=True)
class Script:
    name:str
    description:str
    schema:dict
    interfaces:frozenset
    handler:Callable

def script(name,description,props,required,interfaces,handler):
    return Script(name,description,{"type":"object","properties":props,"required":required,"additionalProperties":False},
                  frozenset(interfaces),handler)

@dataclass(frozen=True)
class Filter:
    keys:tuple
    wanted:str|tuple
    kind:str="text"
    allow_missing:bool=False
    def match(self,row):
        vals=[row[k] for k in self.keys if k in row and present(row[k])]
        if not vals:return None if self.allow_missing else False
        def test(v):
            if self.kind=="ticker":
                try:return ticker(v,"HK" if len(str(self.wanted))==5 else "A")==self.wanted
                except ValueError:return False
            if self.kind=="date":
                d=date_key(v);return bool(d and self.wanted[0]<=d<=self.wanted[1])
            return str(v).strip().casefold()==str(self.wanted).casefold()
        return all(test(v) for v in vals)

@dataclass(frozen=True)
class BoundDate(Filter):
    """A date-specific official query binds the date when the table has no
    period column; any contradictory original period label is still rejected."""
    def match(self,row):
        if not any(k in row and present(row[k]) for k in self.keys):return True
        return super().match(row)

@dataclass(frozen=True)
class BoundTicker(Filter):
    """Single-symbol upstream query proves the target when no code column
    is returned; a contradictory source code always fails."""
    def match(self,row):
        if not any(k in row and present(row[k]) for k in self.keys):return True
        return super().match(row)

def bound_report_date(d):
    return BoundDate(("REPORT_DATE","报告期","报告日期","报告期末"),(d,d),"date")

CODE=("股票代码","证券代码","代码","symbol","SECURITY_CODE","SECUCODE")
DATE=("日期","date","数据日期","交易日期","交易日","时间","持股日期","适用日期","报告期","REPORT_DATE","报告日期","报告期末","变动日期")
def by_code(code,bind=False):return Filter(CODE,code,"ticker",bind)
def bound_code(code):return BoundTicker(CODE,code,"ticker")
def by_date(start,end=None,keys=DATE,bind=False):return Filter(tuple(keys),(start,end or start),"date",bind)

@dataclass
class SourceRead:
    rows:list
    complete:bool
    raw_count:int
    error:str|None=None
    metadata_verified:bool=False

@dataclass
class DataSet:
    interface:str
    offset:int=0
    limit:int=24
    records:list=field(default_factory=list)
    evidence_ids:list=field(default_factory=list)
    complete:bool=False
    pages:int=0
    raw_count:int=0
    errors:list=field(default_factory=list)

async def collect(client,interface,params,filters=(),fields=(),*,latest_by=None,order_by=(),descending=False,identity_fields=(),order_key=None):
    """Scan the complete cached provider snapshot, then project matching rows.
    """
    out=DataSet(interface,offset=client.offset,limit=client.limit)
    page=await client.read(interface,params)
    out.pages=1;out.raw_count=page.raw_count;out.complete=page.complete
    if page.error:
        out.errors.append(page.error)
        return out
    matched=[]
    for row,ref in page.rows:
        matches=[f.match(row) for f in filters]
        if False in matches:continue
        if any(m is None and f.kind=="date" and (f.wanted[0]!=f.wanted[1] or page.raw_count!=1)
               for f,m in zip(filters,matches)):continue
        matched.append((row,ref,matches))
    if latest_by:
        latest=max((date_key(row.get(latest_by)) for row,_,_ in matched if date_key(row.get(latest_by))),default=None)
        matched=[(row,ref,matches) for row,ref,matches in matched if latest and date_key(row.get(latest_by))==latest]
    if order_key is not None:
        matched.sort(key=lambda item:order_key(item[0]),reverse=descending)
    elif order_by:
        def date_order(item):
            return next((date_key(item[0].get(k)) for k in order_by if date_key(item[0].get(k))),"")
        matched.sort(key=date_order,reverse=descending)
    for row,ref,matches in matched:
        values={f:row[f] for f in fields if f in row} if fields else default_values(interface,row)
        if fields and not any(present(values.get(f)) for f in fields):
            if "requested_fields_missing" not in out.errors:out.errors.append("requested_fields_missing")
            continue
        if fields and any(f not in row for f in fields):
            if "requested_fields_partial" not in out.errors:out.errors.append("requested_fields_partial")
        labels={k:row[k] for k in (*CODE,*DATE,"股票简称","证券简称","SECURITY_NAME_ABBR","CURRENCY","REPORT_TYPE","REPORT_DATE_NAME",*identity_fields,*(key for f in filters for key in f.keys)) if k in row and present(row[k])}
        key=client.capture(ref,row,{**labels,**values})
        out.records.append({"values":values,"labels":labels,"evidence_id":ref,
                            "scope":"matched" if None not in matches and page.metadata_verified else "unverified",
                            "_row_key":key})
        if ref not in out.evidence_ids:out.evidence_ids.append(ref)
    return out

DEFAULT_FIELDS={
    "stock_profit_sheet_by_report_em":("REPORT_DATE","TOTAL_OPERATE_INCOME","OPERATE_INCOME","OPERATE_PROFIT","TOTAL_PROFIT","NETPROFIT","NET_PROFIT","PARENT_NETPROFIT","DEDUCT_PARENT_NETPROFIT","BASIC_EPS"),
    "stock_balance_sheet_by_report_em":("REPORT_DATE","TOTAL_ASSETS","TOTAL_LIABILITIES","TOTAL_EQUITY","MONETARYFUNDS","ACCOUNTS_RECE","INVENTORY","SHORT_LOAN","LONG_LOAN"),
    "stock_cash_flow_sheet_by_report_em":("REPORT_DATE","NETCASH_OPERATE","NETCASH_INVEST","NETCASH_FINANCE","CCE_ADD","END_CCE"),
}
def default_values(interface,row):
    defaults=DEFAULT_FIELDS.get(interface) or DEFAULT_FIELDS.get(interface.replace("_by_yearly_","_by_report_").replace("_by_quarterly_","_by_report_"))
    if defaults is None:
        declared=tuple(f["name"] for f in catalog()[interface].get("response_fields",[]))
        defaults=tuple(dict.fromkeys((*CODE,*DATE,*declared))) if declared else tuple(row)
    selected=[k for k in defaults if k in row and present(row[k])]
    if not selected:
        selected=[k for k,v in row.items() if present(v)]
    return {k:row[k] for k in selected[:16]}

def display(data,limit=None,*,fields=None):
    rows=data.records;visible=[];limit=min(data.limit,limit or data.limit)
    for row in rows[data.offset:data.offset+limit]:
        vals=row["values"]
        if fields is not None:vals={k:v for k,v in vals.items() if k in fields}
        vals={k:v for k,v in vals.items() if fields is not None or present(v)}
        visible.append({**row,"values":vals})
    columns=list(dict.fromkeys(k for row in visible for k in row["values"]))
    status=("partial" if data.errors or any(r["scope"]!="matched" for r in rows) else "ok") if rows else ("failed" if any(e not in {"requested_fields_missing","requested_fields_partial"} for e in data.errors) else "insufficient" if data.errors else "no_match" if data.complete else "insufficient")
    if rows and not visible:
        status="insufficient";data.errors.append("offset_out_of_range")
    return {"interface":data.interface,"status":status,"records":visible,
            "units":{k:u for k in columns if (u:=unit_for(data.interface,k))},
            "evidence_ids":data.evidence_ids,"matched_rows":len(rows),"displayed_rows":len(visible),
            "source_rows_examined":data.raw_count,"pages":data.pages,"complete":data.complete,
            "display_truncated":data.offset>0 or data.offset+len(visible)<len(rows),
            "page":{"offset":data.offset,"total_rows":len(rows),"returned_rows":len(visible),
                    "next_offset":data.offset+len(visible) if visible and data.offset+len(visible)<len(rows) else None},"issues":data.errors+(["scope_unverified"] if any(r["scope"]!="matched" for r in rows) else [])}

def finite_decimal(v):
    if not present(v):return None
    try:
        d=Decimal(str(v));return d if d.is_finite() else None
    except InvalidOperation:return None
