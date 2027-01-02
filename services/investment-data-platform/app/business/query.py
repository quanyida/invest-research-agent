"""Execute a bounded, typed business view on a complete cached snapshot.

The platform never allocates Agent Evidence IDs. It emits original-cell source
parts plus local source references; the calling Run binds actual Evidence IDs.
"""
from __future__ import annotations

import asyncio
from copy import deepcopy
from hashlib import sha256

from ..data import DataError, dumps
from .common import SourceRead
from .numeric_schema import numeric_schema

MAX_RESPONSE_BYTES = 900_000
MAX_SOURCE_READS = 12

class SnapshotClient:
    def __init__(self, data, allowed, *, offset=0, limit=24, refresh=False):
        self.data,self.allowed=data,frozenset(allowed)
        self.offset,self.limit,self.refresh=offset,limit,refresh
        self.sources={};self.by_query={};self.candidates={};self.full=set()
        self.reads=[]

    async def read(self, interface, params):
        if interface not in self.allowed:
            raise DataError("INVALID_ROUTE", "Not a deployed business route")
        key=(interface,dumps(params))
        if key in self.by_query:
            ref=self.by_query[key]
            envelope=self.sources[ref]["envelope"]
        else:
            if len(self.reads)>=MAX_SOURCE_READS:
                raise DataError("QUERY_LIMIT", "Too many source reads")
            try:
                envelope=self.data.snapshot(interface,params,"refresh" if self.refresh else "normal")
            except DataError as exc:
                self.reads.append({"interface":interface,"status":"failed","error":exc.code})
                return SourceRead([],False,0,exc.code)
            ref=f"source_{len(self.sources)+1}"
            raw=envelope["data"]
            if not isinstance(raw.get("rows"),list) or any(not isinstance(r,dict) for r in raw["rows"]):
                self.reads.append({"interface":interface,"status":"failed","error":"UNSUPPORTED_RESULT"})
                return SourceRead([],False,0,"UNSUPPORTED_RESULT")
            self.by_query[key]=ref
            self.sources[ref]={"envelope":envelope,
                              "index":{id(r):i for i,r in enumerate(raw["rows"])}}
            self.reads.append({"interface":interface,"status":"ok","cache_hit":envelope["meta"]["cache"]["hit"],
                               "snapshot_id":envelope["meta"]["snapshot_id"],"source_rows":len(raw["rows"])})
        rows=envelope["data"]["rows"]
        quality=envelope["quality"]
        contract=quality.get("contract") or {}
        verified=(quality["status"]=="valid" and not quality.get("warnings") and contract.get("type_status")!="mismatch"
                  and contract.get("field_status") not in {"mismatch","unresolved_variant"})
        return SourceRead([(row,ref) for row in rows],True,len(rows),metadata_verified=verified)

    def capture(self, ref, row, values):
        i=self.sources[ref]["index"][id(row)]
        key=f"{ref}:{i}"
        # Evidence contains exact source cells only, plus original row index.
        previous=self.candidates.get(key,(ref,i,{}))[2]
        selected={**previous,**{k:row[k] for k in values if k in row}}
        self.candidates[key]=(ref,i,selected)
        return key

    def include_all(self, records):
        self.full.update(r["_row_key"] for r in records if "_row_key" in r)

    def finish(self, result, endpoint, view, request):
        keys=set(self.full)
        def find(value):
            if isinstance(value,dict):
                if "_row_key" in value:keys.add(value["_row_key"])
                for k,v in value.items():
                    if k not in {"values","labels","normalized","metric_fields"}:find(v)
            elif isinstance(value,list):
                for v in value:find(v)
        find(result)
        grouped={}
        for key in keys:
            if key not in self.candidates:
                raise DataError("INVALID_RESULT","Unknown source row")
            ref,i,row=self.candidates[key]
            grouped.setdefault(ref,[]).append((i,row))
        parts=[]
        for ref,src in self.sources.items():
            selected=sorted(grouped.get(ref,[]),key=lambda pair:pair[0])
            if not selected:continue
            raw=src["envelope"]
            rows=[r for _,r in selected];indices=[i for i,_ in selected]
            # Retain a source envelope, independent of temporary provider cache
            # lifetime. No transformed values or synthetic citations enter it.
            part={k:deepcopy(raw[k]) for k in ("meta","source","quality")}
            part["data"]={"type":raw["data"]["type"],"columns":list(dict.fromkeys(k for r in rows for k in r)),
                          "rows":rows,"source_row_indices":indices,"source_total_rows":len(raw["data"]["rows"]),
                          "page":{"total_rows":len(rows),"offset":0,"returned_rows":len(rows),"truncated":False}}
            part["meta"]["projection_sha256"]=sha256(dumps([indices,rows]).encode("utf8")).hexdigest()
            if schema := numeric_schema(part):
                part["meta"]["numeric_schema"] = schema
            parts.append({"ref":ref,"envelope":part})
        allowed={p["ref"] for p in parts}
        def clean(value):
            if isinstance(value,list):return [clean(v) for v in value]
            if not isinstance(value,dict):return value
            out={}
            for k,v in value.items():
                if k=="_row_key":
                    out["source_row_index"]=self.candidates[v][1]
                    continue
                if k in {"citation","citations"}:continue
                if k in {"values","labels","normalized","metric_fields"}:
                    out[k]=v;continue
                if k=="evidence_id":
                    if v in allowed:out["source_ref"]=v
                elif k=="evidence_ids":
                    out["source_refs"]=[r for r in v if r in allowed]
                else:out[k]=clean(v)
            return out
        response={"contract":"business_query_v1","endpoint":endpoint,"view":view,"request":request,
                  "result":clean(result),"parts":parts,"reads":self.reads}
        if len(dumps(response).encode("utf8"))>MAX_RESPONSE_BYTES:
            raise DataError("RESULT_TOO_LARGE","Narrow dates, fields or page size; no evidence silently omitted")
        return response

def execute(data, endpoint, spec, query, *, offset=0, limit=24, refresh=False):
    from .contracts import validate_request,FAMILIES
    views=[view for view,r in FAMILIES.get(endpoint,{}).items() if r.spec is spec]
    if len(views)!=1:raise DataError("INVALID_ROUTE","Business spec is not bound to endpoint")
    params=validate_request(spec,query)
    if not (type(offset) is int and 0<=offset<=10000 and type(limit) is int and 1<=limit<=100):
        raise DataError("INVALID_ARGUMENTS","Invalid business pagination")
    c=SnapshotClient(data,spec.interfaces,offset=offset,limit=limit,refresh=refresh)
    try:
        result=asyncio.run(spec.handler(c,**params))
    except (TypeError,ValueError,KeyError) as exc:
        raise DataError("INVALID_ARGUMENTS","Business query parameters or provider result are incompatible") from exc
    return c.finish(result,endpoint,views[0],query)
