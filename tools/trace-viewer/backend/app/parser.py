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
_SCRIPT_SKILLS = frozenset(['stock-board', 'stock-financial', 'stock-flow', 'stock-holder', 'stock-issuance', 'stock-other', 'stock-quote', 'stock-research', 'stock-valuation'])
_SCRIPT_NAMES = frozenset(['analyst_rank', 'company_statement', 'concept_index', 'concept_snapshot', 'connect_flow', 'connect_holdings', 'current_quote', 'current_valuation', 'disclosure_schedule', 'exchange_rate', 'goodwill', 'historical_quote', 'historical_valuation', 'holder_statistics', 'individual_flow', 'industry_history', 'industry_quote', 'industry_valuation', 'institution_research', 'ipo_return', 'ipo_subscription', 'market_dividend_yield', 'market_valuation', 'order_book', 'period_statement', 'shareholder_count', 'technical_breakout', 'valuation_percentile'])
_SCRIPT_INTERFACES = frozenset(['stock_a_gxl_lg', 'stock_analyst_rank_em', 'stock_balance_sheet_by_report_em', 'stock_bid_ask_em', 'stock_board_concept_index_ths', 'stock_board_concept_info_ths', 'stock_board_industry_hist_em', 'stock_cash_flow_sheet_by_report_em', 'stock_dxsyl_em', 'stock_fund_flow_individual_hist_em', 'stock_gdfx_holding_statistics_em', 'stock_hk_hist_em', 'stock_hk_indicator_eniu', 'stock_hk_valuation_baidu', 'stock_hsgt_hist_em', 'stock_hsgt_stock_statistics_em', 'stock_industry_pe_ratio_cninfo', 'stock_ipo_ths', 'stock_jgdy_tj_em', 'stock_lrb_em', 'stock_market_pb_lg', 'stock_market_pe_lg', 'stock_profit_sheet_by_report_em', 'stock_rank_cxg_ths', 'stock_sector_spot', 'stock_sgt_reference_exchange_rate_szse', 'stock_sy_jz_em', 'stock_us_hist_em', 'stock_us_valuation_baidu', 'stock_value_em', 'stock_xjll_em', 'stock_yysj_em', 'stock_zcfz_bj_em', 'stock_zcfz_em', 'stock_zh_a_gdhs', 'stock_zh_a_hist_em', 'stock_zh_a_spot_em', 'stock_zh_valuation_baidu'])
_SCRIPT_OPS = {"financial_script","financial_script_data"}
GEN_OPS = {"financial_script":"tool","financial_script_data":"tool","invoke_agent": "agent", "chat": "generation", "execute_tool": "tool",
           "invest_run": "agent", "tool_selector": "generation", "jev_selector": "generation", **{k: "tool" for k in ('tool_discovery', 'akshare_search', 'tool_deduplication', 'official_contract_validation', 'dynamic_tool_registration')}}
IDS = frozenset({"invest.run_id", "invest.conversation_id", "invest.message_id",
                 "gen_ai.tool.call.id", "agentscope.agent.reply_id"})
COUNTS = frozenset({'invest.discovery.candidate_count','invest.discovery.question_chars','invest.discovery.requirement_count','invest.discovery.processed_requirement_count','invest.discovery.deferred_requirement_count','invest.discovery.pending_requirement_count','invest.discovery.selected_count','invest.discovery.contract_failed','invest.discovery.registered_count','invest.discovery.duplicate_count',"invest.attempt", "gen_ai.usage.input_tokens", "gen_ai.usage.output_tokens",
                    "agentscope.usage.cache_input_tokens", "agentscope.usage.cache_creation_input_tokens",
                    "gen_ai.usage.total_tokens", "invest.selector.input_tool_count",
                    "invest.selector.selected_tool_count", "invest.selector.attempts",
                    "invest.selector.duration_ms", "invest.selector.registered_tool_count",
                    "invest.selector.question_count", "invest.selector.batch_count", "invest.selector.scored_tool_count"})
IDENTS = frozenset({"gen_ai.agent.name", "gen_ai.request.model", "gen_ai.response.model",
                    "gen_ai.provider.name", "gen_ai.tool.name", "error.type", "exception.type", "invest.selector.protocol"})
SUMMARY_KEYS = frozenset({"invest.tool_args_summary", "invest.tool_result_summary",
                          "invest.input_summary", "invest.output_summary"})
SUMMARY_COUNTS = frozenset({'invest.discovery.candidate_count','invest.discovery.question_chars','invest.discovery.requirement_count','invest.discovery.processed_requirement_count','invest.discovery.deferred_requirement_count','invest.discovery.pending_requirement_count','invest.discovery.selected_count','invest.discovery.contract_failed','invest.discovery.registered_count','invest.discovery.duplicate_count',"chars", "message_count", "field_count", "max_rows", "offset", "row_count", "result_count"})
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

_SELECTOR_FALLBACKS = {"budget_exhausted", "invalid_output", "no_verified_selection", "timeout",
                      "request_or_catalog_error", "registration_empty"}
_SELECTOR_EXCLUSIONS = {"contract_rejected", "already_active", "below_minimum",
                        "equivalent_fields_function_parameters", "top_k_limit", "redundant_requirement"}


def _selector_detail(value):
    if not isinstance(value, str) or len(value) > 80000:
        return None
    try:
        raw = json.loads(value)
        if not isinstance(raw, dict):
            return None
        rows = raw.get("rankings", [])
        selected = raw.get("selected", [])
        registered = raw.get("registered", [])
        exclusions = raw.get("exclusions", {})
        def name_ok(name):
            return isinstance(name, str) and re.fullmatch(r"(?:stock|index)_[a-zA-Z0-9_]{1,60}", name) is not None and not re.search(r"[A-Za-z0-9]{28,}", name)
        if not isinstance(rows, list) or len(rows) > 392 or not all(
            isinstance(row, list) and len(row) == 6 and name_ok(row[0])
            and all(type(v) is int and 0 <= v <= 100 for v in row[2:])
            and type(row[1]) in {int, float} and row[1] == (4*row[2]+3*row[3]+2*row[4]+row[5])/10
            for row in rows
        ):
            return None
        if not all(isinstance(items, list) and len(items) <= 10 and all(name_ok(n) for n in items)
                   for items in (selected, registered)):
            return None
        if not isinstance(exclusions, dict) or len(exclusions) > 392 or not all(
            name_ok(n) and r in _SELECTOR_EXCLUSIONS for n, r in exclusions.items()
        ):
            return None
        return json.dumps({"rankings": rows, "selected": selected, "registered": registered,
                           "exclusions": exclusions}, separators=(",", ":"))
    except (ValueError, TypeError, RecursionError):
        return None


def _discovery_candidates(value):
    if not isinstance(value, str) or len(value) > 10000:
        return None
    try:
        rows = json.loads(value)
        if not isinstance(rows, list) or len(rows) > 32:
            return None
        for i, row in enumerate(rows, 1):
            if (not isinstance(row, dict) or set(row) != {"name", "rank", "score"}
                    or not isinstance(row["name"], str)
                    or not re.fullmatch(r"(?:stock|index)_[a-zA-Z0-9_]{1,60}", row["name"])
                    or re.search(r"[A-Za-z0-9]{28,}", row["name"])
                    or type(row["rank"]) is not int or row["rank"] != i
                    or type(row["score"]) not in (int,float) or not 0 <= row["score"] <= 1000000):
                return None
        return json.dumps(rows, separators=(",", ":"))
    except (ValueError, TypeError, RecursionError):
        return None



def _script_attribute(key,value):
    if key=="invest.script.skill":
        return value if isinstance(value,str) and value in _SCRIPT_SKILLS else None
    if key=="invest.script.name":
        return value if isinstance(value,str) and value in _SCRIPT_NAMES else None
    if key=="invest.script.interface":
        return value if isinstance(value,str) and value in _SCRIPT_INTERFACES else None
    if key=="invest.script.status":
        return value if isinstance(value,str) and value in {"ok","partial","failed","insufficient","no_match"} else None
    if key=="invest.script.reused":
        return value if type(value) is bool else None
    if key=="invest.script.evidence_ids":
        try:
            ids=json.loads(value) if isinstance(value,str) and len(value)<4096 else None
            if isinstance(ids,list) and len(ids)<=80 and all(isinstance(x,str) and re.fullmatch(r"E[0-9]{1,8}-[0-9]{1,8}",x) for x in ids):
                return json.dumps(ids,separators=(",",":"))
        except (TypeError,ValueError,RecursionError):pass
    return None

def attrs(rows,user_hash_salt):
    values={r.key:scalar(r.value) for r in rows[:64]}
    result={}
    for k,v in values.items():
        cleaned=None
        if k in IDS:
            cleaned=safe_uuid(v) if k.startswith("invest.") else (safe_uuid(v) or safe_ident(v))
        elif k in COUNTS and type(v)is int and 0<=v<=100_000_000:
            cleaned=v
        elif values.get("gen_ai.operation.name") in _SCRIPT_OPS and k=="gen_ai.tool.name":
            cleaned=v if isinstance(v,str) and (v in _SCRIPT_NAMES or v in _SCRIPT_INTERFACES) else None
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
        elif values.get("gen_ai.operation.name") in {"tool_selector", "jev_selector"} and k in {"invest.selector.selection_success", "invest.selector.fallback_used"} and type(v) is bool:
            cleaned=v
        elif values.get("gen_ai.operation.name") in {"tool_selector", "jev_selector"} and k=="invest.selector.selection_outcome" and v in {"selected","no_candidates","no_qualified_tools","technical_failure"}:
            cleaned=v
        elif values.get("gen_ai.operation.name") in {"tool_selector", "jev_selector"} and k=="invest.selector.fallback_reason" and v in _SELECTOR_FALLBACKS:
            cleaned=v
        elif values.get("gen_ai.operation.name") in {"tool_selector", "jev_selector"} and k=="invest.selector.detail":
            cleaned=_selector_detail(v)
        elif k=="invest.discovery.phase" and v in {"initial","extension"}:
            cleaned=v
        elif k=="invest.discovery.candidates" and values.get("gen_ai.operation.name")=="akshare_search":
            cleaned=_discovery_candidates(v)
        elif values.get("gen_ai.operation.name") in _SCRIPT_OPS and k.startswith("invest.script."):
            cleaned=_script_attribute(k,v)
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
