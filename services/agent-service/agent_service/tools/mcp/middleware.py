"""Run governance around AgentScope's native MCP execution, without tool wrappers."""
from contextlib import aclosing
from copy import deepcopy
import asyncio
import hashlib
import json
import logging
import re
import time
from datetime import datetime, timezone

from agentscope.event import ToolResultEndEvent
from agentscope.message import TextBlock, ToolResultState
from agentscope.tool import ToolChunk, ToolMiddlewareBase
from jsonschema import Draft202012Validator, ValidationError

from agent_service.agents.budget import BudgetExceeded
from agent_service.agents.evidence_collector import ToolOutcome
from agent_service.tools.validators import timeout_seconds
from agent_service.tools.financial_scripts.contracts import BUSINESS_ENDPOINTS, scripts
from packages.source_meta.presentation import structured_presentation
from packages.source_meta.source_identity import canonical_url

logger = logging.getLogger(__name__)
_SECRET_KEY = re.compile(
    r"api[_-]?key|token|secret|password|passwd|authorization|credential|cookie|private[_-]?key",
    re.IGNORECASE,
)
_SECRET_TEXT = re.compile(
    r"(?i)(?:\bbearer +\S+|[?&](?:api[_-]?key|token|secret|password|signature)=[^&\s]+)"
    r"|(?i:https?://[^/\s]+:[^/\s]+@)"
)


def _audit_args(value):
    if isinstance(value, dict):
        return {key: "[REDACTED]" if _SECRET_KEY.search(key) else _audit_args(item)
                for key, item in value.items()}
    if isinstance(value, list):
        return [_audit_args(item) for item in value]
    return _SECRET_TEXT.sub("[REDACTED]", value) if isinstance(value, str) else value


def _fields(name, policy):
    result_policy = policy.get("result_policy")
    if result_policy == "investment_data" and policy["tool"] in BUSINESS_ENDPOINTS | {"read_document"}:
        return dict(channel="mcp", source_type="mcp", tool_id=name, source_kind="structured",
                    source_kind_label="金融数据中台", source_name="金融数据中台")
    channel = "web" if result_policy == "aktools" and policy["tool"] == "get_data" else "catalog"
    return dict(channel=channel, source_type="mcp", tool_id=name, source_kind=channel)


def _error_code(policy, suffix):
    prefix = {"aktools": "AKTOOLS_", "investment_data": "INVESTMENT_DATA_"}.get(policy.get("result_policy"), "")
    return prefix + suffix


def _investment_payload(raw, args, action):
    envelope = json.loads(raw)
    if not isinstance(envelope, dict):
        raise ValueError("Invalid data platform envelope")
    meta, data, quality, source = (
        envelope.get(field) for field in ("meta", "data", "quality", "source")
    )
    if not all(isinstance(value, dict) for value in (meta, data, quality, source)):
        raise ValueError("Invalid data platform envelope fields")
    if quality.get("status") not in {"valid", "empty"}:
        raise ValueError("Invalid data platform quality status")
    provider = str(source.get("provider") or source.get("source") or "investment_data")[:100]
    interface = str(source.get("interface") or meta.get("interface") or action)[:150]
    if action == "source_part" and (interface != args.get("name") or meta.get("interface") != interface):
        raise ValueError("Data platform interface mismatch")
    if action == "read_document" and (
        data.get("document_id") != args.get("document_id") or data.get("type") != "document_excerpt"
    ):
        raise ValueError("Data platform document mismatch")
    url = canonical_url(source.get("url") or source.get("source_url"))
    # The old get_data contract returned the catalog's example URL. Only a
    # declared query-subject link is safe; read_document keeps its real URL.
    link_kind = None
    if action == "source_part":
        url = canonical_url(source.get("source_url")) if source.get("source_link_kind") == "query_subject" else None
        link_kind = "query_subject" if url else None
    title = str(source.get("title") or f"金融数据中台 / {interface}")[:240]
    base = {
        "source_title": title,
        "source_url": url,
        "source_provider": provider,
        "source_interface": interface,
        "source_published_at": source.get("published_at"),
        "source_retrieved_at": meta.get("retrieved_at"),
        "source_reporting_scope": source.get("reporting_scope"),
        "source_currency": source.get("currency"),
        "source_unit": source.get("unit"),
    }
    if action == "source_part":
        base["source_link_kind"] = link_kind
    return envelope, base


def _investment_document_evidences(envelope, base):
    data, src = envelope["data"], envelope["source"]
    for section in data.get("sections") or ():
        if not isinstance(section, dict) or not isinstance(section.get("text"), str):
            raise ValueError("Invalid section")
        body = section["text"].strip()
        if not body:
            continue
        location = section.get("locator")
        if not isinstance(location, dict):
            location = {k: section[k] for k in ("page", "sheet", "line", "row") if section.get(k) is not None}
        page = location.get("page") or section.get("page")
        doc_url = base["source_url"]
        url = doc_url.split("#", 1)[0] + f"#page={page}" if doc_url and type(page) is int and page > 0 else doc_url
        yield {
            **base,
            "source_url": url,
            "source_document_url": doc_url,
            "source_document_title": base["source_title"],
            "_file_reference": data["document_id"],
            "file_sha256": src.get("file_sha256"),
            "file_version": src.get("file_version"),
            "file_location": location,
            "raw_text": body,
            "raw_excerpt": body[:1200],
        }


class MCPGovernance(ToolMiddlewareBase):
    def __init__(self, ctx, *, internal_tools=(), native_cache=False):
        self.ctx = ctx
        self.internal_tools = frozenset(internal_tools)
        self.native_cache = native_cache
        self._native_queries={}
        self._native_pages={}
        self._native_locks={}

    def _error(self, name, policy, args, code, started):
        record = self.ctx.collector.add_error(
            name, _audit_args(args), code, code,
            latency_ms=int((time.monotonic() - started) * 1000), **_fields(name, policy),
        )
        return ToolChunk(content=[TextBlock(text=record.observation)], state=ToolResultState.ERROR)

    def observe(self, agent, event):
        """Audit arguments blocked by AgentScope before the tool's hook runs."""
        if not isinstance(event, ToolResultEndEvent) or event.metadata.get("mcp_governed"):
            return
        if event.state not in {ToolResultState.ERROR, ToolResultState.DENIED}:
            return
        for msg in reversed(agent.state.context):
            if msg.id != event.reply_id:
                continue
            for call in msg.get_content_blocks("tool_call"):
                if call.id != event.tool_call_id or call.name not in self.ctx.mcp_policies:
                    continue
                policy = self.ctx.mcp_policies[call.name]
                try:
                    args = json.loads(call.input)
                except (TypeError, ValueError):
                    args = {}
                code = "TOOL_NOT_ALLOWED" if event.state == ToolResultState.DENIED else "INVALID_ARGUMENTS"
                self._error(call.name, policy, args if isinstance(args, dict) else {}, code, time.monotonic())
                return
            return

    async def on_tool_call(self, tool, input_kwargs, next_handler):
        policy=self.ctx.mcp_policies[tool.name]
        if self.native_cache and policy.get("result_policy")=="investment_data" and policy.get("tool") in BUSINESS_ENDPOINTS:
            lock=self._native_locks.setdefault(tool.name,asyncio.Lock())
            async with lock:
                async for chunk in self._execute(tool,input_kwargs,next_handler,cache_business=True):yield chunk
        else:
            async for chunk in self._execute(tool,input_kwargs,next_handler):yield chunk

    def _native_key(self,name,args):
        return (name,json.dumps(args.get("request",{}),sort_keys=True,ensure_ascii=False,separators=(",",":")),
                args.get("offset",0),args.get("limit",24))

    def _native_reuse(self,name,policy,args,key,started):
        saved=self._native_queries.get(key)
        if saved is None:return None
        chunk,evidences=saved
        for evidence_id in evidences:
            self.ctx.collector.reuse_run_evidence(name,_audit_args(args),evidence_id,
                                                   int((time.monotonic()-started)*1000))
        metadata=deepcopy(chunk.metadata or {})
        for item in metadata.get("business_reads",[]):item.update(reused=True,upstream_executed=False,platform_request=False)
        return chunk.model_copy(deep=True,update={"metadata":metadata})

    def _native_validate_view(self,policy,args):
        request=dict(args.get("request") or {})
        view=request.pop("view",None)
        spec=next((s for group in scripts().values() for s in group.values()
                   if s.endpoint==policy["tool"] and s.view==view),None)
        if spec is None:
            views=sorted(s.view for group in scripts().values() for s in group.values() if s.endpoint==policy["tool"])
            return "Missing or unknown business view; allowed views="+",".join(views)
        errors=list(Draft202012Validator(spec.schema).iter_errors(request))
        if not errors:return None
        unexpected=set(request)-set(spec.schema["properties"])
        missing=set(spec.schema["required"])-set(request)
        if unexpected or missing:
            return "view="+str(view)+"; unsupported fields="+",".join(sorted(unexpected))+"; missing="+",".join(sorted(missing))+"; allowed="+",".join(spec.schema["properties"])
        # Do not include arbitrary argument values or upstream exception text.
        error=errors[0];field=".".join(map(str,error.absolute_path))
        if error.validator=="oneOf":return "view="+str(view)+"; select one exact kind/source/market combination and only its required fields"
        return "view="+str(view)+"; invalid field "+field+"; use this view's documented enum/type/period"

    async def _execute(self, tool, input_kwargs, next_handler,cache_business=False):
        name = tool.name
        policy = self.ctx.mcp_policies[name]
        # Toolkit has already repaired the model's JSON arguments; audit
        # and validate what the native tool actually sends to the server.
        args = input_kwargs
        started = time.monotonic()
        limit = int(getattr(self.ctx.settings, "tool_result_limit", 32000))
        try:
            if "read" not in self.ctx.allowed_permissions or (name not in self.ctx.allowed_tools and name not in self.internal_tools):
                raise BudgetExceeded("TOOL_NOT_ALLOWED")
            self.ctx.budget.take_tool()
            Draft202012Validator(tool.input_schema).validate(args)
            key=None
            if cache_business:
                if detail:=self._native_validate_view(policy,args):
                    self.ctx.collector.add_error(name,_audit_args(args),"INVALID_ARGUMENTS",detail,
                      latency_ms=int((time.monotonic()-started)*1000),**_fields(name,policy))
                    yield ToolChunk(content=[TextBlock(text="INVALID_ARGUMENTS: "+detail)],state=ToolResultState.ERROR,metadata={"mcp_governed":True})
                    return
                key=self._native_key(name,args)
                if args.get("refresh") is True:
                    self._native_queries={k:v for k,v in self._native_queries.items() if k[0]!=name}
                    self._native_pages={k:v for k,v in self._native_pages.items() if k[0]!=name}
                else:
                    reused=self._native_reuse(name,policy,args,key,started)
                    if reused is not None:
                        yield reused.model_copy(update={"metadata":{**(reused.metadata or {}),"mcp_governed":True}})
                        return
            before=len(self.ctx.collector.records)
            result = None
            async with asyncio.timeout(min(self.ctx.budget.remaining(), timeout_seconds(self.ctx, policy["execution"]))):
                async with aclosing(next_handler(**args)) as native:
                    async for item in native:
                        if item.is_last:
                            result = item
            if result is None:
                raise ValueError("Missing native MCP result")
            if result.state in {ToolResultState.DENIED, ToolResultState.INTERRUPTED, ToolResultState.ERROR}:
                code = {
                    ToolResultState.DENIED: "TOOL_NOT_ALLOWED",
                    ToolResultState.INTERRUPTED: "TOOL_INTERRUPTED",
                    ToolResultState.ERROR: _error_code(policy, "UPSTREAM_ERROR"),
                }[result.state]
                if cache_business and result.state==ToolResultState.ERROR:
                    err=" ".join(block.text for block in result.content if isinstance(block,TextBlock))
                    known=re.search(r"\b(INVALID_ARGUMENTS|RESULT_TOO_LARGE|QUERY_LIMIT|INVALID_ROUTE):\s*([^\r\n]{1,600})",err)
                    if known:
                        code=known[1]
                        detail=_SECRET_TEXT.sub("[REDACTED]",known[2])
                        self.ctx.collector.add_error(name,_audit_args(args),code,detail,
                           latency_ms=int((time.monotonic()-started)*1000),**_fields(name,policy))
                        chunk=ToolChunk(content=[TextBlock(text=code+": "+detail)],state=ToolResultState.ERROR)
                    else:chunk=self._error(name,policy,args,code,started)
                else:chunk=self._error(name,policy,args,code,started)
            else:
                raw = "\n".join(block.text for block in result.content if isinstance(block, TextBlock))
                if cache_business:
                    response=json.loads(raw)
                    reads=response.get("reads",[])
                    snap=tuple(sorted((str(x.get("interface")),str(x.get("snapshot_id"))) for x in reads if x.get("status")=="ok"))
                    base=key[:2];old=self._native_pages.get(base)
                    if key[2]>0 and old and snap and old!=snap:
                        self._native_queries={k:v for k,v in self._native_queries.items() if k[:2]!=base}
                        self._native_pages.pop(base,None)
                        self.ctx.collector.add_error(name,_audit_args(args),"SNAPSHOT_CHANGED","Source snapshot changed; restart pagination at offset=0.",
                            latency_ms=int((time.monotonic()-started)*1000),**_fields(name,policy))
                        yield ToolChunk(content=[TextBlock(text="SNAPSHOT_CHANGED: restart pagination at offset=0, do not mix source snapshots")],
                            state=ToolResultState.ERROR,metadata={"mcp_governed":True})
                        return
                chunk = self._result(name, policy, args, raw, limit, started)
                if cache_business:
                    metadata=chunk.metadata or {}
                    business=metadata.get("business_result") or {}
                    evidence=[r.evidence["id"] for r in self.ctx.collector.records[before:] if r.evidence and r.evidence.get("id") and r.status=="ok"]
                    if business.get("status")=="ok" and business.get("records") and evidence and not business.get("issues") and chunk.state==ToolResultState.SUCCESS:
                        if snap:
                            if key[2]==0 and old and old!=snap:
                                self._native_queries={k:v for k,v in self._native_queries.items() if k[:2]!=base}
                            self._native_pages[base]=snap
                        self._native_queries[key]=(chunk.model_copy(deep=True),evidence)
        except BudgetExceeded as exc:
            chunk = self._error(name, policy, args, str(exc), started)
        except ValidationError:
            chunk = self._error(name, policy, args, "INVALID_ARGUMENTS", started)
        except TimeoutError:
            chunk = self._error(name, policy, args, "TOOL_TIMEOUT", started)
        except Exception as exc:
            logger.warning("MCP %s call failed (%s)", policy["server"], type(exc).__name__)
            chunk = self._error(name, policy, args, _error_code(policy, "MCP_ERROR"), started)
        yield chunk.model_copy(update={"metadata": {**(chunk.metadata or {}), "mcp_governed": True}})

    def _result(self, name, policy, args, raw, limit, started):
        if not raw.strip():
            raise ValueError("Empty native MCP payload")
        if policy.get("result_policy") == "investment_data":
            if policy["tool"] in BUSINESS_ENDPOINTS:
                return self._business_result(name, policy, args, raw, limit, started)
            if policy["tool"] == "read_document":
                return self._document_result(name, policy, args, raw, limit, started)
        fields = _fields(name, policy)
        evidence = None
        if fields["channel"] == "web":
            data = json.loads(raw)
            rows = data["rows"]
            if not isinstance(rows, list) or data["name"] != args.get("name"):
                raise ValueError("Unexpected AKTools result")
            evidence = {
                "source_title": "AKTools / " + data["name"], "empty_result": not rows,
                "source_provider": "AKTools", "source_interface": data["name"],
                "source_snapshot_sha256": hashlib.sha256(raw.encode("utf-8")).hexdigest(),
                # Persist the actual MCP response separately from the bounded model text.
                **({"source_raw_json": raw} if rows else {}),
            }
            try:
                if rows:
                    evidence["presentation"] = structured_presentation(
                        raw, title=data["name"], provider="AKShare", interface=data["name"],
                        fetched_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
                    )
            except Exception:
                # A display failure does not change the tool state, raw payload or citations.
                logger.warning("AKTools evidence presentation unavailable")
        record = self.ctx.collector.add_outcome(
            name, _audit_args(args), ToolOutcome(
                "ok", evidence, None, int((time.monotonic() - started) * 1000), False, "",
                [policy["server"]], raw[:limit] if evidence is not None else None,
            ), **fields,
        )
        text = record.observation if evidence is not None else raw
        state = ToolResultState.SUCCESS if record.status == "ok" else ToolResultState.ERROR
        return ToolChunk(content=[TextBlock(text=text[:limit])], state=state)

    def _business_result(self, name, policy, args, raw, limit, started):
        """Bind platform source parts to this Run's real Evidence IDs.

        The platform returns exact projected source cells separately from the
        business view. It has no authority to assign an Agent citation ID.
        """
        response=json.loads(raw)
        request=dict(args.get("request") or {})
        view=request.pop("view",None)
        if (not isinstance(response,dict) or response.get("contract")!="business_query_v1"
                or response.get("endpoint")!=policy["tool"] or response.get("view")!=view or response.get("request")!=request
                or not isinstance(response.get("result"),dict) or not isinstance(response.get("parts"),list)
                or not isinstance(response.get("reads"),list)):
            raise ValueError("Invalid business response")
        parts={}
        # Validate every source part before adding any Evidence.
        for part in response["parts"]:
            ref=part.get("ref");envelope=part.get("envelope")
            if not isinstance(ref,str) or not re.fullmatch(r"source_[1-9][0-9]*",ref) or ref in parts or not isinstance(envelope,dict):
                raise ValueError("Invalid source reference")
            meta=envelope.get("meta") or {};interface=meta.get("interface")
            part_raw=json.dumps(envelope,ensure_ascii=False,allow_nan=False,separators=(",",":"),sort_keys=True)
            _,base=_investment_payload(part_raw,{"name":interface},"source_part")
            data=envelope["data"];rows=data.get("rows");indices=data.get("source_row_indices");total=data.get("source_total_rows")
            if (not isinstance(interface,str) or not interface or not isinstance(meta.get("parameters"),dict)
                    or not isinstance(rows,list) or not rows or any(not isinstance(r,dict) for r in rows)
                    or not isinstance(indices,list) or len(indices)!=len(rows) or type(total) is not int
                    or any(type(idx) is not int or not 0<=idx<total for idx in indices)
                    or indices!=sorted(set(indices))):
                raise ValueError("Invalid source projection")
            projection=hashlib.sha256(json.dumps([indices,rows],ensure_ascii=False,allow_nan=False,separators=(",",":"),sort_keys=True).encode("utf8")).hexdigest()
            if meta.get("projection_sha256")!=projection or not re.fullmatch(r"[0-9a-f]{64}",str(meta.get("snapshot_id",""))):
                raise ValueError("Source projection integrity failure")
            if envelope["quality"]["status"]!="valid":
                raise ValueError("Empty source cannot be cited")
            parts[ref]=(envelope,base,part_raw)
        def refs(value):
            if isinstance(value,list):
                for v in value:yield from refs(v)
            elif isinstance(value,dict):
                if "source_row_index" in value:
                    ref=value.get("source_ref")
                    if ref not in parts:raise ValueError("Unknown business record source")
                    original=parts[ref][0]["data"];index=value["source_row_index"]
                    if index not in original["source_row_indices"]:raise ValueError("Unknown source row index")
                    row=original["rows"][original["source_row_indices"].index(index)]
                    for field in ("values","labels"):
                        cells=value.get(field,{})
                        if not isinstance(cells,dict) or any(k not in row or row[k]!=v for k,v in cells.items()):
                            raise ValueError("Business record disagrees with source cells")
                for k,v in value.items():
                    if k in {"values","labels","normalized","metric_fields"}:continue
                    if k=="source_ref":yield v
                    elif k=="source_refs":
                        if not isinstance(v,list):raise ValueError("Invalid source references")
                        yield from v
                    elif k in {"evidence_id","evidence_ids","citation","citations"}:
                        raise ValueError("Platform must not allocate citations")
                    else:yield from refs(v)
        if any(not isinstance(ref,str) or ref not in parts for ref in refs(response["result"])):
            raise ValueError("Unbound business source")
        for item in response["reads"]:
            if (not isinstance(item,dict) or not isinstance(item.get("interface"),str)
                    or item.get("status") not in {"ok","failed"}):
                raise ValueError("Invalid source audit")
        audited={(r.get("interface"),r.get("snapshot_id")) for r in response["reads"] if r["status"]=="ok"}
        if any((p[0]["meta"]["interface"],p[0]["meta"]["snapshot_id"]) not in audited for p in parts.values()):
            raise ValueError("Source part has no successful read")
        elapsed=int((time.monotonic()-started)*1000)
        bindings={};row_bindings={};source_steps={};schemas={}
        for ref,(envelope,base,part_raw) in parts.items():
            data,meta=envelope["data"],envelope["meta"]
            cached=(meta.get("cache") or {}).get("hit") is True
            # Same raw provider snapshot has a stable, Run-scoped source identity.
            identity=[self.ctx.collector.run_id,base["source_provider"],base["source_interface"],meta["parameters"],meta["snapshot_id"]]
            source_id="src_"+hashlib.sha256(json.dumps(identity,sort_keys=True,ensure_ascii=False).encode("utf8")).hexdigest()
            evidence={**base,"source_id":source_id,"source_identity_version":1,
                      "source_query_sha256":hashlib.sha256(json.dumps(meta["parameters"],sort_keys=True,ensure_ascii=False).encode("utf8")).hexdigest(),
                      "source_raw_json":part_raw,"source_snapshot_sha256":hashlib.sha256(part_raw.encode("utf8")).hexdigest()}
            if isinstance(meta.get("numeric_schema"), dict):
                evidence["source_verification_contract"]="dsh_numeric_v1"
            try:
                table=json.dumps({"columns":data["columns"],"rows":data["rows"],"total_rows":len(data["rows"]),
                                  "returned_rows":len(data["rows"]),"truncated":False},ensure_ascii=False)
                evidence["presentation"]=structured_presentation(table,title=base["source_title"],provider=base["source_provider"],
                                   interface=base["source_interface"],fetched_at=meta.get("retrieved_at"))
            except Exception:
                logger.warning("Business evidence presentation unavailable")
            before=len(self.ctx.collector.records)
            record=self.ctx.collector.add_outcome(name,_audit_args(args),
                    ToolOutcome("ok",evidence,None,elapsed,cached,"",[policy["server"]],part_raw[:limit]),**_fields(name,policy))
            eid=(record.evidence or {}).get("id")
            if record.status!="ok" or not eid:
                raise ValueError("Business source could not be collected")
            members=self.ctx.collector.records[before:]
            ids=list(dict.fromkeys(r.evidence["id"] for r in members if r.status=="ok" and r.evidence))
            bindings[ref]=ids
            for member in members:
                item=member.evidence or {}
                member_id=item.get("id")
                if member_id:
                    if "source_row_index" in item:
                        row_bindings[ref,item["source_row_index"]]=member_id
                    source_steps.setdefault(meta["snapshot_id"],[]).append((member.seq,member_id))
                    if meta.get("numeric_schema"):
                        schemas[member_id]=meta["numeric_schema"]
        result=response["result"]
        if not parts:
            if result.get("status")=="failed":
                record=self.ctx.collector.add_error(name,_audit_args(args),"INVESTMENT_DATA_QUERY_FAILED","Business query failed",
                                                    latency_ms=elapsed,**_fields(name,policy))
            else:
                record=self.ctx.collector.add_outcome(name,_audit_args(args),
                    ToolOutcome("ok",None,None,elapsed,False,"",[policy["server"]],None),
                    channel="catalog",source_type="mcp",tool_id=name,source_kind="catalog")
        def bind(value):
            if isinstance(value,list):return [bind(v) for v in value]
            if not isinstance(value,dict):return value
            out={}
            for k,v in value.items():
                if k in {"values","labels","normalized","metric_fields"}:
                    out[k]=v
                elif k=="source_ref":
                    matched=row_bindings.get((v,value.get("source_row_index")))
                    ids=[matched] if matched else bindings[v]
                    if len(ids)==1:
                        eid=ids[0];out["evidence_id"]=eid;out["citation"]=f"[{eid}]"
                    else:
                        out["evidence_ids"]=ids;out["citations"]=[f"[{eid}]" for eid in ids]
                elif k=="source_refs":
                    ids=list(dict.fromkeys(eid for r in v for eid in bindings[r]));out["evidence_ids"]=ids
                    if ids:out["citations"]=[f"[{eid}]" for eid in ids]
                else:out[k]=bind(v)
            return out
        bound=bind(result)
        bound["evidence_ids"]=list(dict.fromkeys(eid for ids in bindings.values() for eid in ids))
        if schemas:bound["numeric_schemas"]=schemas
        # Lack of a schema is a source limitation, not a misspelled field path.
        # Keep all original Evidence citable; only declared fields can calculate.
        if bound["evidence_ids"]:
            bound["calculation_eligible_evidence_ids"] = list(schemas)
            if not schemas:
                bound["calculation_limitation"] = "no_verified_numeric_schema"
        reads=[]
        for item in response["reads"]:
            if not isinstance(item,dict) or not isinstance(item.get("interface"),str):raise ValueError("Invalid source audit")
            pairs=source_steps.get(item.get("snapshot_id"),[])
            reads.append({**item,"steps":[seq for seq,_ in pairs],"evidence_ids":[eid for _,eid in pairs],
                          "reused":False,"upstream_executed":True})
        # Structured metadata is consumed only by the private Script dispatcher.
        # The body stays compact and never contains the raw source parts.
        body=json.dumps(bound,ensure_ascii=False,allow_nan=False)
        if len(body)>limit:
            body=json.dumps({"status":bound.get("status"),"evidence_ids":bound["evidence_ids"],
                             "issues":["business_result_limit_reduce_fields_or_range"]},ensure_ascii=False)
        state=ToolResultState.ERROR if result.get("status")=="failed" else ToolResultState.SUCCESS
        return ToolChunk(content=[TextBlock(text=body)],state=state,
                         metadata={"business_result":bound,"business_reads":reads})

    def _document_result(self,name,policy,args,raw,limit,started):
        envelope,base=_investment_payload(raw,args,"read_document")
        data,meta,quality=envelope["data"],envelope["meta"],envelope["quality"]
        elapsed=int((time.monotonic()-started)*1000)
        payloads=list(_investment_document_evidences(envelope,base)) if quality["status"]!="empty" else []
        excerpt=None
        if not payloads:
            payloads=[{**base,"empty_result":True}];excerpt=raw[:limit]
        meta_without_sections={k:v for k,v in data.items() if k!="sections"}
        observations=[json.dumps({"data":meta_without_sections,"source":envelope["source"],"quality":quality},ensure_ascii=False)]
        state=ToolResultState.SUCCESS
        for evidence in payloads:
            record=self.ctx.collector.add_outcome(name,_audit_args(args),
                ToolOutcome("ok",evidence,None,elapsed,False,"",[policy["server"]],excerpt),**_fields(name,policy))
            if evidence.get("file_location"):
                observations.append(json.dumps({"locator":evidence["file_location"]},ensure_ascii=False)+"\\n"+record.observation)
            else:observations.append(record.observation)
            if record.status!="ok":state=ToolResultState.ERROR
        return ToolChunk(content=[TextBlock(text="\\n".join(observations)[:limit])],state=state)
