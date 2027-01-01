"""One fixed Run-bound executor for deployment-owned financial scripts."""
from __future__ import annotations
import asyncio,json,logging
from copy import deepcopy
from contextvars import ContextVar
from time import perf_counter
from agentscope.middleware import MiddlewareBase
from agentscope.message import TextBlock, ToolResultState
from agentscope.permission import PermissionBehavior, PermissionDecision
from agentscope.tool import FunctionTool,ToolChunk,ToolResponse
from jsonschema import Draft202012Validator,ValidationError
from opentelemetry import trace
from opentelemetry.trace import Status,StatusCode
from agent_service.agents.budget import BudgetExceeded
from agent_service.tools.mcp.middleware import MCPGovernance
from .contracts import scripts,SKILL_NAMES,HIDDEN,PREFIX
log=logging.getLogger(__name__)
TOOL="run_financial_skill"
SKILL_TEMPLATE="""<agent-skills>
Read a relevant Skill with the native Skill tool before calling its approved business scripts.
{% for skill in skills %}<skill><name>{{ skill.name }}</name><description>{{ skill.description }}</description></skill>
{% endfor %}</agent-skills>"""
_call_id=ContextVar("financial_script_call_id",default=None)

class ScriptClient:
    """Thin Run-bound business dispatcher, no provider names, raw rows or routing."""
    def __init__(self,ctx,query,spec,snapshots,refresh=False,offset=0,limit=24):
        self.ctx,self.query,self.spec,self.snapshots=ctx,query,spec,snapshots
        self.refresh,self.offset,self.limit=refresh,offset,limit
        self.governance=MCPGovernance(ctx,internal_tools={query.name});self.reads=[]

    async def execute(self,params):
        request={"view":self.spec.view,**params}
        args={"request":request,"offset":self.offset,"limit":self.limit,"refresh":self.refresh}
        key=(self.spec.endpoint,json.dumps(request,ensure_ascii=False,sort_keys=True,separators=(",",":")),self.offset,self.limit)
        if self.refresh:
            # The same business family may share a provider snapshot across
            # views. Conservatively remove its cached projections.
            for k in list(self.snapshots):
                if k[0]==self.spec.endpoint:del self.snapshots[k]
        started=perf_counter()
        with trace.get_tracer("agentscope","2.0.12").start_as_current_span("financial_script_data",
            attributes={"gen_ai.operation.name":"financial_script_data","gen_ai.tool.name":self.spec.endpoint,
                        "invest.script.interface":self.spec.endpoint,"invest.script.reused":key in self.snapshots},
            record_exception=False,set_status_on_exception=False) as span:
            if key in self.snapshots:
                result,reads=deepcopy(self.snapshots[key])
                self.reads=[{**read,"reused":True,"upstream_executed":False,"platform_request":False} for read in reads]
            else:
                async def native(**kwargs):yield await self.query.call(**kwargs)
                before=len(self.ctx.collector.records);chunk=None
                async for part in self.governance.on_tool_call(self.query,args,native):chunk=part
                metadata=(chunk.metadata or {}) if chunk else {}
                result=metadata.get("business_result")
                if not isinstance(result,dict):
                    records=self.ctx.collector.records[before:]
                    issue=next((r.error_code for r in records if r.error_code),"business_query_failed")
                    result={"status":"failed","issues":[issue],"records":[],"evidence_ids":[]}
                raw_reads=metadata.get("business_reads") or [{"interface":self.spec.endpoint,
                            "status":"failed" if result.get("status")=="failed" else "ok",
                            "steps":[r.seq for r in self.ctx.collector.records[before:]],"evidence_ids":result.get("evidence_ids",[]),
                            "reused":False,"upstream_executed":True}]
                self.reads=[{**r,"platform_request":i==0,"business_endpoint":self.spec.endpoint} for i,r in enumerate(raw_reads)]
                if (result.get("status")=="ok" and result.get("records") and result.get("evidence_ids")
                        and not result.get("issues") and all(r.get("status")=="ok" for r in self.reads)):
                    self.snapshots[key]=deepcopy((result,self.reads))
            elapsed=round((perf_counter()-started)*1000,2)
            for r in self.reads:r.setdefault("elapsed_ms",elapsed)
            span.set_attribute("invest.script.status",result.get("status","failed"))
            span.set_attribute("invest.script.evidence_ids",json.dumps(result.get("evidence_ids",[])))
            span.set_status(Status(StatusCode.ERROR if result.get("status")=="failed" else StatusCode.OK))
            return result

class FinancialSkillRuntime(MiddlewareBase):
    def __init__(self,ctx,queries):
        self.ctx,self.queries=ctx,queries
        self.available={name:{k:s for k,s in specs.items() if PREFIX+s.endpoint in queries}
                        for name,specs in scripts().items() if name in ctx.allowed_skills}
        self.available={name:specs for name,specs in self.available.items() if specs}
        self.activated=set();self.activations=[];self.executions=[];self.rounds=[];self.snapshots={}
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
                    offset,limit=req.get("offset",0),req.get("limit",24)
                    if type(offset) is not int or not 0<=offset<=10000 or type(limit) is not int or not 1<=limit<=100:
                        raise ValueError("invalid_business_page")
                    client=ScriptClient(self.ctx,self.queries[PREFIX+spec.endpoint],spec,self.snapshots,
                                        refresh=req.get("refresh") is True,offset=offset,limit=limit);remaining=self.ctx.budget.remaining()
                    ceiling=float(getattr(self.ctx.settings,"tool_timeout_seconds",30))
                    with trace.get_tracer("agentscope","2.0.12").start_as_current_span("financial_script",attributes={
                        "gen_ai.operation.name":"financial_script","gen_ai.tool.name":name,"invest.script.skill":skill,"invest.script.name":name},
                        record_exception=False,set_status_on_exception=False) as span:
                        try:
                            async with asyncio.timeout(min(remaining,ceiling)):result=await client.execute(params)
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
                    result["reuse_note"]="同一Run相同业务查询的原始证据复用；不是新的实时读数或独立来源。明确需要再次获取时，使用 refresh=true。"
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
                "refresh":{"type":"boolean","description":"仅明确要求重新从上游获取时为 true"},
                "offset":{"type":"integer","minimum":0,"maximum":10000,"description":"过滤后结果的分页偏移"},
                "limit":{"type":"integer","minimum":1,"maximum":100,"description":"过滤后返回行数，默认24"}},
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
