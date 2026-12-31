"""One fixed Run-bound executor for deployment-owned financial scripts."""
from __future__ import annotations
import asyncio,importlib,json,logging
from contextvars import ContextVar
from functools import lru_cache
from pathlib import Path
from time import perf_counter,monotonic
from datetime import date, datetime, timezone
from collections import OrderedDict
import re
from agentscope.middleware import MiddlewareBase
from agentscope.message import TextBlock, ToolResultState
from agentscope.permission import PermissionBehavior, PermissionDecision
from agentscope.tool import FunctionTool,ToolChunk,ToolResponse
from jsonschema import Draft202012Validator,ValidationError
from opentelemetry import trace
from opentelemetry.trace import Status,StatusCode
from agent_service.agents.budget import BudgetExceeded
from agent_service.tools.mcp.middleware import MCPGovernance
from .common import Page,definitions,catalog,date_key
log=logging.getLogger(__name__)
TOOL="run_financial_skill"
DATA_TOOL="mcp__investment_data__get_data"
HIDDEN={DATA_TOOL,"mcp__investment_data__search_interfaces","mcp__investment_data__describe_interface"}
PACKS=(("stock-quote","quote"),("stock-valuation","valuation"),("stock-financial","financial"),
       ("stock-flow","flow"),("stock-holder","holder"),("stock-board","board"),
       ("stock-research","research"),("stock-issuance","issuance"),("stock-other","other"))
SKILL_NAMES=frozenset(k for k,_ in PACKS)
SKILL_TEMPLATE="""<agent-skills>
Read a relevant Skill with the native Skill tool before calling its approved business scripts.
{% for skill in skills %}<skill><name>{{ skill.name }}</name><description>{{ skill.description }}</description></skill>
{% endfor %}</agent-skills>"""
_call_id=ContextVar("financial_script_call_id",default=None)

@lru_cache(maxsize=1)
def scripts():
    root=Path(__file__).resolve().parents[1]/"skill";out={}
    for skill,module in PACKS:
        path=root/skill/"scripts"/(module+".py")
        if not path.is_file() or any(p.is_symlink() for p in (path,path.parent,path.parent.parent)) or path.resolve()!=path:
            raise ValueError("invalid_deployed_script_path")
        # Fixed deployment paths, not derived from any model input.
        mod=importlib.import_module(f"agent_service.tools.skill.{skill}.scripts.{module}")
        if Path(mod.__file__).resolve()!=path:raise ValueError("invalid_script_origin")
        specs={}
        for spec in mod.SCRIPTS:
            if spec.name in specs or not spec.interfaces:raise ValueError("invalid_script_manifest")
            Draft202012Validator.check_schema(spec.schema)
            for n in spec.interfaces:
                row=catalog().get(n,{})
                if n not in definitions() or row.get("platform_tool")!="get_data" or row.get("status")!="source_verified":
                    raise ValueError("unsupported_script_contract")
            specs[spec.name]=spec
        out[skill]=specs
    return out

class ScriptClient:
    def __init__(self,ctx,query,spec,snapshots=None,refresh=False):
        self.ctx,self.query,self.spec=ctx,query,spec
        self.snapshots=snapshots if snapshots is not None else OrderedDict()
        self.refresh=refresh;self.refreshed=set()
        self.governance=MCPGovernance(ctx,internal_tools={DATA_TOOL});self.reads=[]

    def _cache_allowed(self,interface,params):
        if self.refresh or self.spec.name.startswith("current_") or re.search(r"实时|最新|刷新|重新获取|重新查询",str(getattr(self.ctx.run,"question",""))):
            return False
        cat=catalog()[interface]["data_category"]
        if cat not in {"historical_quote","historical_flow","historical_board","financial_statement",
                       "financial_reference","disclosure_reference","valuation","research_reference","shareholder"}:
            return False
        dates=[date_key(v) for k,v in params.items() if k in {"date","start_date","end_date","report_date","report_period"}]
        if cat in {"historical_quote","financial_statement"} and not dates:
            return False
        if dates and not all(d and d<date.today().strftime("%Y%m%d") for d in dates):
            return False
        return True
    async def page(self,interface,params,*,offset=0):
        if interface not in self.spec.interfaces or type(offset) is not int or not 0<=offset<=6000 or len(self.reads)>=16:
            return Page([],[],False,None,0,"script_resource_or_interface_limit")
        try:Draft202012Validator(definitions()[interface].parameters_schema()).validate(params)
        except ValidationError:return Page([],[],False,None,0,"invalid_provider_parameters")
        key=(interface,json.dumps(params,ensure_ascii=False,sort_keys=True,separators=(",",":")),offset)
        do_refresh=self.refresh and key[:2] not in self.refreshed
        if do_refresh:
            self.refreshed.add(key[:2])
            for k in list(self.snapshots):
                if k[:2]==key[:2]:del self.snapshots[k]
        cache_allowed=self._cache_allowed(interface,params)
        if cache_allowed and key in self.snapshots:
            expires,cached,steps=self.snapshots[key]
            if expires>monotonic():
                self.reads.append({"interface":interface,"status":"ok","steps":steps,"evidence_ids":cached.evidence_ids,
                    "elapsed_ms":0,"reused":True,"upstream_executed":False})
                with trace.get_tracer("agentscope","2.0.12").start_as_current_span("financial_script_data",attributes={
                    "gen_ai.operation.name":"financial_script_data","gen_ai.tool.name":interface,
                    "invest.script.interface":interface,"invest.script.status":"ok","invest.script.reused":True,
                    "invest.script.evidence_ids":json.dumps(cached.evidence_ids)},record_exception=False,set_status_on_exception=False) as span:
                    span.set_status(Status(StatusCode.OK))
                return cached
        args={"name":interface,"params":params,"offset":offset,"max_rows":500,"cache_mode":"refresh" if do_refresh else "normal"}
        async def native(**kwargs):yield await self.query.call(**kwargs)
        before=len(self.ctx.collector.records);started=perf_counter()
        with trace.get_tracer("agentscope","2.0.12").start_as_current_span("financial_script_data",
            attributes={"gen_ai.operation.name":"financial_script_data","gen_ai.tool.name":interface,"invest.script.interface":interface},
            record_exception=False,set_status_on_exception=False) as span:
            chunk=None
            async for part in self.governance.on_tool_call(self.query,args,native):chunk=part
            recs=self.ctx.collector.records[before:]
            ids=list(dict.fromkeys(r.evidence["id"] for r in recs if (r.evidence or {}).get("id")))
            state="ok" if chunk and chunk.state==ToolResultState.SUCCESS else "failed"
            self.reads.append({"interface":interface,"status":state,"steps":[r.seq for r in recs],
                "evidence_ids":ids,"elapsed_ms":round((perf_counter()-started)*1000,2),"reused":False,"upstream_executed":True})
            span.set_attribute("invest.script.status",state);span.set_attribute("invest.script.evidence_ids",json.dumps(ids))
            span.set_status(Status(StatusCode.OK if state=="ok" else StatusCode.ERROR))
            if state!="ok":return Page([],ids,False,None,0,next((r.error_code for r in recs if r.error_code),"upstream_failed"))
        rows=[];raw=None
        for record in recs:
            evidence=record.evidence or {}
            if evidence.get("empty_result"):return Page([],ids,True,None,0,metadata_verified=True)
            if not evidence.get("source_raw_json"):continue
            try:
                envelope=json.loads(evidence["source_raw_json"]);data,meta=envelope["data"],envelope["meta"]
                if meta.get("interface")!=interface or not isinstance(data,dict):continue
                raw=envelope;cols=data.get("columns") or []
                for row in data.get("rows") or []:
                    if isinstance(row,list) and len(row)==len(cols):row=dict(zip(cols,row))
                    if isinstance(row,dict):rows.append((row,evidence.get("id")))
            except (TypeError,ValueError,KeyError):continue
        if raw is None:return Page([],ids,False,None,0,"no_structured_evidence")
        data,meta=raw["data"],raw["meta"];observed=meta.get("parameters")
        if isinstance(observed,dict) and any(k in observed and observed[k]!=v for k,v in params.items()):
            return Page([],ids,False,None,len(rows),"provider_parameter_mismatch")
        quality=raw.get("quality") or {};contract=quality.get("contract") or {}
        verified=(isinstance(observed,dict) and all(k in observed and observed[k]==v for k,v in params.items())
                  and quality.get("status")=="valid" and not quality.get("warnings") and contract.get("type_status")!="mismatch"
                  and contract.get("field_status") not in {"mismatch","unresolved_variant"})
        page=data.get("page")
        if not isinstance(page,dict):return Page(rows,ids,False,None,len(rows),metadata_verified=verified)
        count,total=page.get("returned_rows"),page.get("total_rows")
        if type(count) is not int or count!=len(rows) or page.get("offset")!=offset or type(total) is not int or total<offset+count:
            return Page(rows,ids,False,None,len(rows),metadata_verified=verified)
        complete=(offset+count==total and page.get("truncated") is False)
        page_result=Page(rows,ids,complete,None if complete or not count else offset+count,len(rows),metadata_verified=verified)
        ttl=(meta.get("cache") or {}).get("ttl_seconds")
        # Reuse only until the original provider snapshot expires, not for
        # another complete TTL from a cache hit.
        lifetime=0
        if type(ttl) is int and ttl>0:
            try:
                fetched=datetime.fromisoformat(meta["retrieved_at"].replace("Z","+00:00"))
                age=(datetime.now(timezone.utc)-fetched).total_seconds()
                if fetched.tzinfo and age>=0:lifetime=max(0,min(90,ttl-age))
            except (KeyError,TypeError,ValueError,AttributeError):
                pass
        if cache_allowed and verified and rows and ids and lifetime>0:
            self.snapshots[key]=(monotonic()+lifetime,page_result,[rec.seq for rec in recs])
            self.snapshots.move_to_end(key)
            if len(self.snapshots)>16:self.snapshots.popitem(last=False)
        return page_result

class FinancialSkillRuntime(MiddlewareBase):
    def __init__(self,ctx,query):
        self.ctx,self.query=ctx,query
        self.available={name:spec for name,spec in scripts().items() if name in ctx.allowed_skills}
        self.activated=set();self.activations=[];self.executions=[];self.rounds=[];self.snapshots=OrderedDict()
    @staticmethod
    def error(code):return {"status":"failed","issues":[code],"records":[],"evidence_ids":[]}
    async def execute(self,requests):
        if "read" not in self.ctx.allowed_permissions or TOOL not in self.ctx.allowed_tools:
            return ToolChunk(content=[TextBlock(text="TOOL_NOT_ALLOWED")],state=ToolResultState.ERROR)
        if not isinstance(requests,list) or not 1<=len(requests)<=8:
            return ToolChunk(content=[TextBlock(text="INVALID_SCRIPT_BATCH")],state=ToolResultState.ERROR)
        outputs=[]
        for req in requests:
            if not isinstance(req,dict):
                outputs.append(self.error("INVALID_SCRIPT_REQUEST"));continue
            skill,name,params=req.get("skill"),req.get("script"),req.get("params")
            if not isinstance(skill,str) or not isinstance(name,str):
                outputs.append(self.error("INVALID_SCRIPT_REQUEST"));continue
            spec=self.available.get(skill,{}).get(name);started=perf_counter();client=None
            try:
                self.ctx.budget.take_tool()
                permitted=True
            except BudgetExceeded as exc:
                result=self.error(str(exc));permitted=False
            if not permitted:pass
            elif spec is None:result=self.error("SCRIPT_NOT_ALLOWED")
            elif skill not in self.activated:result=self.error("ACTIVATE_SKILL_FIRST")
            else:
                try:
                    Draft202012Validator(spec.schema).validate(params)
                    client=ScriptClient(self.ctx,self.query,spec,self.snapshots,refresh=req.get("refresh") is True);remaining=self.ctx.budget.remaining()
                    ceiling=float(getattr(self.ctx.settings,"tool_timeout_seconds",30))
                    with trace.get_tracer("agentscope","2.0.12").start_as_current_span("financial_script",attributes={
                        "gen_ai.operation.name":"financial_script","gen_ai.tool.name":name,"invest.script.skill":skill,"invest.script.name":name},
                        record_exception=False,set_status_on_exception=False) as span:
                        try:
                            async with asyncio.timeout(min(remaining,ceiling)):result=await spec.handler(client,**params)
                        except TimeoutError:result=self.error("SCRIPT_TIMEOUT")
                        except (TypeError,ValueError,KeyError):result=self.error("SCRIPT_PARAMETER_OR_RESULT_INVALID")
                        span.set_attribute("invest.script.status",result.get("status","failed"))
                        span.set_attribute("invest.script.evidence_ids",json.dumps(result.get("evidence_ids",[])))
                        span.set_status(Status(StatusCode.ERROR if result.get("status")=="failed" else StatusCode.OK))
                except ValidationError:result=self.error("INVALID_SCRIPT_PARAMS")
                except BudgetExceeded as exc:result=self.error(str(exc))
                except Exception as exc:
                    log.warning("Financial script failed (%s)",type(exc).__name__);result=self.error("SCRIPT_FAILED")
            if client and result.get("status")=="failed":
                result["evidence_ids"]=list(dict.fromkeys(eid for read in client.reads for eid in read["evidence_ids"]))
            if client:
                reuse=list(dict.fromkeys(eid for read in client.reads if read.get("reused") for eid in read["evidence_ids"]))
                if reuse:
                    result["reused_evidence_ids"]=reuse
                    result["reuse_note"]="同Run相同查询的历史快照；不是新的独立来源或校验。如用户明确需要刷新，可用 refresh=true。"
            safe_skill=skill if skill in self.available else None
            entry={"skill":safe_skill,"script":name if spec else None,"status":result["status"],"tool_call_id":_call_id.get(),
                   "reads":client.reads if client else [],"evidence_ids":result.get("evidence_ids",[]),
                   "elapsed_ms":round((perf_counter()-started)*1000,2)}
            self.executions.append(entry);outputs.append({"skill":safe_skill,"script":name if spec else None,**result})
        limit=max(1000,int(getattr(self.ctx.settings,"tool_result_limit",32000)));per=max(200,limit//len(outputs)-100)
        for out in outputs:
            records=out.get("records")
            while records and len(json.dumps(out,ensure_ascii=False,default=str))>per and len(records)>1:
                records.pop();out["display_truncated"]=True;out["displayed_rows"]=len(records)
        body=json.dumps(outputs,ensure_ascii=False,default=str)
        if len(body)>limit:
            body=json.dumps([{k:v for k,v in out.items() if k not in {"records","units"}} |
                {"display_truncated":True,"issues":[*out.get("issues",[]),"result_limit_reduce_fields_or_range"]} for out in outputs],ensure_ascii=False,default=str)
        if len(body)>limit:
            return ToolChunk(content=[TextBlock(text='{"status":"failed","issues":["result_limit_reduce_batch"]}')],state=ToolResultState.ERROR)
        return ToolChunk(content=[TextBlock(text=body)],state=ToolResultState.ERROR if all(o["status"]=="failed" for o in outputs) else ToolResultState.SUCCESS)
    def tool(self):
        return FunctionTool(self.execute,name=TOOL,
            description="执行已成功读取的金融 Skill 中明确列出的业务 Script，按指南参数填写 requests。可同时提交多个不同业务需求。禁止底层接口名、任意路径或 Python 代码。",
            input_schema={"type":"object","properties":{"requests":{"type":"array","minItems":1,"maxItems":8,"items":{
                "type":"object","properties":{"skill":{"type":"string","enum":sorted(self.available)},
                "script":{"type":"string","pattern":r"^[a-z][a-z0-9_]{0,63}$"},"params":{"type":"object","maxProperties":20},
                "refresh":{"type":"boolean","description":"仅明确要求重新从上游获取时为 true"}},
                "required":["skill","script","params"],"additionalProperties":False}}},"required":["requests"],"additionalProperties":False},
            is_read_only=True,is_concurrency_safe=False,
            permission=PermissionDecision(behavior=PermissionBehavior.ALLOW,message="Deployed Run-bound read-only business script"))
    async def on_acting(self,agent,input_kwargs,next_handler):
        call=input_kwargs.get("tool_call");name=getattr(call,"name",None);token=_call_id.set(getattr(call,"id",None))
        try:
            async for item in next_handler(**input_kwargs):
                if name=="Skill" and isinstance(item,ToolResponse) and item.state==ToolResultState.SUCCESS:
                    try:skill=json.loads(call.input).get("skill")
                    except (TypeError,ValueError):skill=None
                    if skill in self.available:self.activated.add(skill);self.activations.append({"skill":skill,"tool_call_id":call.id})
                yield item
        finally:_call_id.reset(token)
    async def on_model_call(self,agent,input_kwargs,next_handler):
        tools=input_kwargs.get("tools") or []
        self.rounds.append({"tool_count":len(tools),"model_tool_names":[t.get("function",{}).get("name") for t in tools]})
        return await next_handler(**input_kwargs)
    def summary(self):
        return {"available_skills":sorted(self.available),"activated_skills":sorted(self.activated),"activations":self.activations,
                "executions":self.executions,"model_requests":self.rounds,"dynamic_registrations":0,"discovery_calls":0}
