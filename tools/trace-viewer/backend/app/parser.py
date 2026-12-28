"""Decode official OTLP Protobuf into safe, bounded storage rows."""
from __future__ import annotations

import hashlib
import hmac
import json
import re
import time
import uuid

from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest

# Attribute names alone are not safe: accept only each key's expected scalar shape.
IDENT = re.compile(r"[A-Za-z0-9_.:/-]{1,96}\Z")
SYMBOL = re.compile(r"(?i)(?:[A-Z]{2})?[0-9]{5,6}(?:\.[A-Z]{2})?\Z")
INTERFACE = re.compile(r"[a-z][a-z0-9_]{0,100}\Z")
TAG_SET = frozenset("财报 年报 季报 利润 营收 资产 估值 行情 指数 股票 分析 公告 业务 行业 现金流 新闻 复盘".split())
CREDENTIAL = re.compile(r"(?i)(?:bearer|password|passwd|secret|credential|api[_-]?key|authorization|sk[-_]|gh[pousr]_|xox[bpars]-|AKIA|eyJ)")
STATES = frozenset("ok success completed failed error failure cancelled interrupted denied timeout unset unavailable".split())
GEN_OPS = {"invoke_agent": "agent", "chat": "generation", "execute_tool": "tool"}
IDS = frozenset({"invest.run_id", "invest.conversation_id", "invest.message_id",
                 "gen_ai.tool.call.id", "agentscope.agent.reply_id"})
COUNTS = frozenset({"invest.attempt", "gen_ai.usage.input_tokens", "gen_ai.usage.output_tokens",
                    "agentscope.usage.cache_input_tokens", "agentscope.usage.cache_creation_input_tokens"})
IDENTS = frozenset({"gen_ai.agent.name", "gen_ai.request.model", "gen_ai.response.model",
                    "gen_ai.provider.name", "gen_ai.tool.name", "error.type", "exception.type"})
SUMMARY_KEYS = frozenset({"invest.tool_args_summary", "invest.tool_result_summary",
                          "invest.input_summary", "invest.output_summary"})
SUMMARY_COUNTS = frozenset({"chars", "message_count", "field_count", "max_rows", "offset", "row_count", "result_count"})
MAX_NS = 9_223_372_036_854_775_807
MAX_FUTURE_NS = 300 * 10**9

def safe_ident(value):
    if not isinstance(value, str) or not IDENT.fullmatch(value) or CREDENTIAL.search(value):
        return None
    # Drop token-shaped unsegmented high-entropy strings.
    if re.search(r"[A-Za-z0-9]{28,}", value):
        return None
    return value

def safe_uuid(value):
    if not isinstance(value, str) or len(value) not in (32,36):
        return None
    try:
        return str(uuid.UUID(value))
    except ValueError:
        return None

def safe_label(value):
    if not isinstance(value,str) or len(value)>24:
        return None
    tags=value.split(" / ")
    return value if 1<=len(tags)<=3 and len(tags)==len(set(tags)) and all(t in TAG_SET for t in tags) else None

def scalar(value):
    kind=value.WhichOneof("value")
    if kind in {"string_value","int_value","bool_value"}:
        return getattr(value,kind)

def summary(value, tool_name):
    if not isinstance(value,str) or len(value)>1024:
        return None
    try:
        src=json.loads(value)
    except (ValueError,RecursionError):
        return None
    if not isinstance(src,dict):
        return None
    dst={k:v for k,v in src.items() if k in SUMMARY_COUNTS and type(v)is int and 0<=v<=100_000_000}
    state=src.get("state")
    if isinstance(state,str) and state in STATES:
        dst["state"]=state
    if tool_name=="mcp__aktools__get_data":
        for k,check in (("interface",INTERFACE),("symbol",SYMBOL)):
            v=src.get(k)
            if isinstance(v,str) and check.fullmatch(v) and not CREDENTIAL.search(v):
                dst[k]=v
    return json.dumps(dst,ensure_ascii=False,sort_keys=True,separators=(",",":")) if dst else None

def attrs(rows,user_hash_salt):
    values={r.key:scalar(r.value) for r in rows[:64]}
    result={}
    for k,v in values.items():
        cleaned=None
        if k in IDS:
            cleaned=safe_uuid(v) if k.startswith("invest.") else (safe_uuid(v) or safe_ident(v))
        elif k in COUNTS and type(v)is int and 0<=v<=100_000_000:
            cleaned=v
        elif k in IDENTS:
            cleaned=safe_ident(v)
        elif k=="invest.user_id" and isinstance(v,str) and re.fullmatch(r"[A-Fa-f0-9-]{8,64}",v):
            cleaned=hmac.new(user_hash_salt,v.encode(),hashlib.sha256).hexdigest()[:20]
        elif k=="gen_ai.operation.name" and isinstance(v,str) and v in GEN_OPS:
            cleaned=v
        elif k=="invest.mode" and isinstance(v,str) and v in {"chat","research","deep_research","normal"}:
            cleaned=v
        elif k=="invest.span_type" and isinstance(v,str) and v in {"agent","generation","tool"}:
            cleaned=v
        elif k=="invest.tool_kind" and isinstance(v,str) and v in {"mcp","local"}:
            cleaned=v
        elif k=="invest.token_usage" and isinstance(v,str) and v in {"available","unavailable"}:
            cleaned=v
        elif k=="invest.tool.state" and isinstance(v,str) and v in STATES:
            cleaned=v
        elif k=="invest.question_label":
            cleaned=safe_label(v)
        elif k in SUMMARY_KEYS:
            cleaned=summary(v,values.get("gen_ai.tool.name"))
        if cleaned is not None:
            result[k]=cleaned
    return result

def events(rows,start,end,user_hash_salt):
    result=[]
    for e in rows[:20]:
        # Only a safe event envelope/deidentified exception class is useful; never store
        # error messages, stack traces or raw process/user/tool event names.
        name=e.name if e.name in {"exception","retry","tool.start","tool.end","cancelled","cache.hit","cache.miss"} else "event"
        if not start<=e.time_unix_nano<=end:
            continue
        values=attrs(e.attributes,user_hash_salt)
        result.append(dict(name=name,time_ns=e.time_unix_nano,
                           attributes={k:values[k] for k in ("exception.type","error.type","invest.tool.state","invest.attempt") if k in values}))
    return result

def parse(body: bytes,batch_cap: int,user_hash_salt: bytes):
    request=ExportTraceServiceRequest.FromString(body)
    result=[]
    rejected=0
    now=min(time.time_ns()+MAX_FUTURE_NS,MAX_NS)
    for ri,r in enumerate(request.resource_spans):
        service=next((safe_ident(scalar(v.value)) for v in r.resource.attributes[:32]
                      if v.key=="service.name"),None)
        for si,s in enumerate(r.scope_spans):
            scope_name=safe_ident(s.scope.name)
            scope_ver=safe_ident(s.scope.version)
            for span in s.spans:
                start,end=span.start_time_unix_nano,span.end_time_unix_nano
                parent=span.parent_span_id or None
                if (ri>=64 or si>=64 or len(result)>=batch_cap
                        or len(span.trace_id)!=16 or not any(span.trace_id) or len(span.span_id)!=8
                        or not any(span.span_id) or parent and (len(parent)!=8 or not any(parent) or parent==span.span_id)
                        or not 0<start<=end<=now):
                    rejected+=1
                    continue
                safe=attrs(span.attributes,user_hash_salt)
                op=safe.get("gen_ai.operation.name")
                typ=GEN_OPS.get(op) or safe.get("invest.span_type","other")
                suffix=safe.get({"agent":"gen_ai.agent.name","generation":"gen_ai.request.model",
                                 "tool":"gen_ai.tool.name"}.get(typ,""),"")
                # Never copy arbitrary model-controlled names verbatim; derive the name
                # from approved component identifiers, or use a generic label.
                name=f"{op or typ} {suffix}".strip() if typ!="other" else "span"
                status={1:"ok",2:"error"}.get(span.status.code,"unset")
                result.append(dict(trace_id=span.trace_id.hex(),span_id=span.span_id.hex(),
                    parent_span_id=parent.hex() if parent else None,span_name=name,span_type=typ,
                    span_kind={1:"internal",2:"server",3:"client",4:"producer",5:"consumer"}.get(span.kind,"unspecified"),
                    start_ns=start,end_ns=end,status=status,attributes=safe,
                    events=events(span.events,start,end,user_hash_salt),
                    resource={"service.name":service} if service else {},
                    scope={k:v for k,v in (("name",scope_name),("version",scope_ver)) if v}))
    return result,rejected
