"""Each newly folded adapter has an executable, reviewed business binding.

The first test checks real pinned callable signatures, not network availability.
The second stimulates the actual query/validation/projection path with a
route-specific synthetic cell. Existing 392 raw contract tests remain separate.
"""
import json
import hashlib
import pytest
from pydantic import TypeAdapter, ValidationError
from jsonschema import Draft202012Validator
from app.business.contracts import FAMILIES, ROUTES, native_request_type, validate_request
from app.business.consolidated import GROUPS, public_query, _request, choose_variant
from app.business.common import catalog
from app.business.query import execute
from app.data import AKShareProvider, DataError

CASES=[(g[1],g[2],v) for g,vs in GROUPS.items() for v in vs]
DOCS={"stock_research_report_em","stock_zh_a_disclosure_report_cninfo","stock_zh_a_disclosure_relation_cninfo"}

def test_all_catalog_adapters_and_exact_public_tools():
    assert len(CASES)==312 and len({v.interface for _,_,v in CASES})==312
    assert len(FAMILIES)==37 and len(FAMILIES)+4==41
    assert len(ROUTES)==93
    mapped={i for r in ROUTES for i in r.spec.interfaces}|DOCS
    assert mapped==set(catalog()) and len(mapped)==392

def public_case(endpoint,view,v):
    """Exercise the actual public canonical query for every underlying adapter.

    For the internal groups, derive the equivalent business request and verify
    the resulting provider parameters against the original pinned binding.
    """
    raw=public_query(v)
    if v.interface=="stock_zh_a_cdr_hist_sina":raw["symbol"]="689009"
    elif v.interface=="stock_zh_kcb_hist_sina":raw["symbol"]="688008"
    elif v.interface.endswith("_delisted_em"):raw["symbol"]="SZ000013"
    params=_request(v,raw)
    labels={}
    if (endpoint,view)==("get_quotes","alternative_bars"):
        a=raw.get("start_date",raw.get("year_from","2024")+"0101")
        b=raw.get("end_date",raw.get("year_to","2024")+"1231")
        q={"symbol":raw["symbol"],"market":v.market,"source":v.source,
           "start_date":a,"end_date":b,"frequency":raw.get("frequency","day"),"adjustment":raw.get("adjustment","none")}
        if v.kind=="cdr_bars":q["instrument"]="cdr"
        return endpoint,"history",q,params,{"date":a[:4]+"-"+a[4:6]+"-"+a[6:]}
    if (endpoint,view)==("get_trade_ticks","intraday_trades"):
        q={"symbol":raw["symbol"],"source":v.source}
        if "trade_date" in raw:q["trade_date"]=raw["trade_date"]
        return endpoint,"transactions",q,params,labels
    if (endpoint,view)==("get_quotes","minute_bars"):
        if v.kind=="pre_market":
            return endpoint,"premarket",{k:raw[k] for k in ("symbol","time_from","time_to")},params,{"时间":"2024-09-30 "+raw["time_from"]}
        a=raw.get("start_at","2024-09-30 09:30:00");b=raw.get("end_at","2024-09-30 15:00:00")
        return endpoint,view,{"symbol":raw["symbol"],"market":v.market,"source":v.source,"start_at":a,"end_at":b,
                              "frequency":raw.get("frequency","1"),"adjustment":raw.get("adjustment","none")},params,{"时间":a}
    if (endpoint,view)==("get_board_quotes","board_series"):
        q={"kind":"concept" if v.kind.startswith("concept") else "industry","board":raw["board"],"source":v.source,
           "frequency":raw.get("frequency","day"),"adjustment":raw.get("adjustment","none")}
        if "start_date" in raw:
            q.update(start_date=raw["start_date"],end_date=raw["end_date"])
            a=raw["start_date"];labels={"日期":a[:4]+"-"+a[4:6]+"-"+a[6:]}
        return endpoint,"history",q,params,labels
    if (endpoint,view)==("get_financial_statements","statement_alternatives"):
        statement=raw.get("category",v.kind.removeprefix("delisted_"))
        q={"symbol":raw["symbol"],"source":v.source,"statement":statement}
        if v.kind.startswith("delisted_"):q["listing_status"]="delisted"
        if raw.get("period")=="annual":q["period_basis"]="annual"
        elif raw.get("period") in {"q1","q2","q3","q4"}:q["quarter"]=raw["period"]
        return endpoint,"company_history",q,params,labels
    if (endpoint,view)==("get_exchange_rates","connect_rates"):
        return endpoint,"rates",{"exchange":"SH" if v.source=="sse" else "SZ","rate_type":v.kind},params,labels
    return endpoint,view,raw,params,labels

@pytest.mark.parametrize("endpoint,view,variant",CASES,ids=[v.interface for _,_,v in CASES])
def test_consolidated_variant_real_signature(endpoint,view,variant):
    endpoint,view,q,args,_=public_case(endpoint,view,variant);spec=FAMILIES[endpoint][view].spec
    validate_request(spec,q)
    wire=Draft202012Validator(native_request_type(endpoint).model_json_schema())
    assert wire.is_valid({"view":view,**q})
    assert not wire.is_valid(q)  # required view selector for every raw route
    assert not wire.is_valid({"view":view,**q,"name":variant.interface})
    request=TypeAdapter(native_request_type(endpoint)).validate_python({"view":view,**q})
    given=request.model_dump(exclude_unset=True);given.pop("view")
    assert given==q
    _,bound,_=AKShareProvider().prepare(catalog()[variant.interface],args)
    assert bound==args
    assert not {"token","cookie","api_key"}&args.keys()
    assert not {"name","params","token","cookie","api_key"}&q.keys()

class Snapshot:
    def __init__(self,interface,params,name,labels=None):
        self.interface=interface;self.params=params;self.name=name;self.calls=[];self.labels=labels or {}
    def snapshot(self,interface,params,mode):
        self.calls.append((interface,params,mode))
        assert (interface,params)==(self.interface,self.params)
        rows=[{**self.labels,self.name:42}]
        snap=hashlib.sha256(json.dumps(rows,sort_keys=True).encode()).hexdigest()
        return {"meta":{"cache":{"hit":False},"snapshot_id":snap,"parameters":params,
                        "interface":interface,"retrieved_at":"2027-01-01T00:00:00Z"},
                "source":{"interface":interface},"quality":{"status":"valid","warnings":[]},
                "data":{"type":"table","rows":rows}}

@pytest.mark.parametrize("endpoint,view,variant",CASES,ids=[v.interface for _,_,v in CASES])
def test_consolidated_variant_projection_and_audit(endpoint,view,variant):
    endpoint,view,q,params,labels=public_case(endpoint,view,variant);spec=FAMILIES[endpoint][view].spec
    # Use a unique original field where declared and distinguish dispatch
    # from the independent upstream data contract suite. No live claim.
    declared=[f["name"] for f in catalog()[variant.interface]["response_fields"]]
    avoid={"code","symbol","SECURITY_CODE","SECUCODE","REPORT_DATE","date","day","datetime","日期时间","日期","报告期","股票代码","证券代码","代码",
           "交易日","交易日期","数据日期","时间","报告日期","报告期末","报告期日期","交易时间"}
    field=next((f for f in declared if f not in avoid), "raw_fixture_field")
    spy=Snapshot(variant.interface,params,field,labels)
    result=execute(spy,endpoint,spec,{**q,"fields":[field]},limit=1)
    assert spy.calls==[(variant.interface,params,"normal")]
    assert result["endpoint"]==endpoint and result["view"]==view
    assert result["reads"][0]["interface"]==variant.interface
    assert result["result"]["records"][0]["values"]=={field:42}
    assert result["parts"][0]["envelope"]["data"]["rows"]==[{**labels,field:42}]
    assert result["parts"][0]["envelope"]["data"]["source_row_indices"]==[0]
    assert "evidence_id" not in result["result"]["records"][0]

def test_family_schema_rejects_invalid_view_and_variant():
    typ=TypeAdapter(native_request_type("get_quotes"))
    with pytest.raises(ValidationError):
        typ.validate_python({"view":"history","source":"tencent","market":"A","symbol":"600519","start_date":"20240930","frequency":"week"})
    with pytest.raises(ValidationError):
        typ.validate_python({"view":"market_snapshot","kind":"listed_quotes","source":"eastmoney","market":"SH","symbol":"600519"})
    with pytest.raises(ValidationError):
        typ.validate_python({"view":"market_snapshot","kind":"listed_quotes","source":"eastmoney","market":"SH","name":"stock_lrb_em"})
    with pytest.raises(ValidationError):
        typ.validate_python({"view":"minute_bars","source":"eastmoney","market":"A",
            "symbol":"600519","start_at":"2026-09-30 09:30:00","end_at":"2026-09-30 15:00:00","frequency":"1","adjustment":"forward"})

def test_scope_wrong_subject_is_not_returned():
    q={"kind":"company_profile","source":"xueqiu","market":"A","symbol":"600519"}
    v=choose_variant(GROUPS[next(g for g in GROUPS if g[1:3]==("get_company_profile","company_reference"))],q)
    class Wrong(Snapshot):
        def snapshot(self,interface,params,mode):
            out=super().snapshot(interface,params,mode)
            out["data"]["rows"]=[{"股票代码":"001270","名称":"wrong"}]
            return out
    spy=Wrong(v.interface,_request(v,q),"名称")
    result=execute(spy,"get_company_profile",FAMILIES["get_company_profile"]["company_reference"].spec,q)
    assert result["result"]["status"]=="no_match" and not result["parts"]

def test_source_exchange_labels_cannot_be_mixed():
    from app.business.consolidated import SecurityFilter
    assert SecurityFilter("SH000001","A",True).match({"代码":"SH000001"})
    assert not SecurityFilter("SH000001","A",True).match({"代码":"SZ000001"})
    assert not SecurityFilter("SH600519","SZ",False).match({"代码":"SH600519"})
    assert SecurityFilter("SH600519","global",True).match({"代码":"600519"})
