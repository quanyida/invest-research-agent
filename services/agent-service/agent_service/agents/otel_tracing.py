"""Process-local AgentScope tracing; allowlisted span copies reach the local OTLP queue."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import time
from contextlib import aclosing, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from functools import lru_cache
from threading import Lock
from urllib.parse import urlsplit

from requests import Session

from agentscope.event import ToolResultEndEvent, ToolResultStartEvent
from agentscope.middleware import MiddlewareBase, TracingMiddleware
from agentscope.tool import ToolChunk, ToolResponse
from opentelemetry import context, trace
from opentelemetry.sdk.trace import ReadableSpan, SpanProcessor, TracerProvider
from opentelemetry.trace import ProxyTracerProvider, Status, StatusCode

from packages.env import env_bool

log = logging.getLogger(__name__)
_discovery_parent = ContextVar("invest_discovery_parent", default=None)
_DISCOVERY_STAGES = {'tool_discovery', 'tool_deduplication', 'dynamic_tool_registration', 'akshare_search', 'official_contract_validation', 'independent_tool_generation', 'skill_metadata'}
_DISCOVERY_COUNTS = {'invest.discovery.question_chars','invest.discovery.requirement_count','invest.discovery.processed_requirement_count','invest.discovery.deferred_requirement_count','invest.discovery.pending_requirement_count', 'invest.discovery.contract_failed', 'invest.discovery.selected_count', 'invest.discovery.registered_count', 'invest.discovery.duplicate_count', 'invest.discovery.candidate_count', 'invest.discovery.lookup_count', 'invest.discovery.generated_count'}
_ids = ContextVar("invest_trace_ids", default=None)
_init_lock = Lock()
_IDENTIFIER = re.compile(r"[A-Za-z0-9_./:-]{1,200}\Z")
_SECRET_MARKERS = re.compile(
    r"(?i)(?:bearer|password|passwd|secret|credential|api[_-]?key|authorization|"
    r"sk[-_]|gh[pousr]_|xox[bpars]-|AKIA|eyJ|[A-Za-z0-9]{28,})"
)
_TICKER = re.compile(r"(?i)(?:[A-Z]{2})?[0-9]{5,6}(?:\.[A-Z]{2})?\Z")
_MAX_INSPECT = 16_384
_STATE = {"success", "done", "finished", "ok", "running", "pending",
          "error", "failed", "failure", "cancelled", "interrupted", "denied"}
_FAILURES = {"error", "failed", "failure", "cancelled", "interrupted", "denied"}
# A curated label is searchable without storing user-supplied text.
_QUESTION_TAGS = ("财报", "年报", "季报", "利润", "营收", "资产", "估值", "行情",
                  "指数", "股票", "分析", "公告", "业务", "行业", "现金流", "新闻", "复盘")
_SAFE = {
    "gen_ai.operation.name", "gen_ai.agent.name", "gen_ai.tool.name",
    "gen_ai.tool.call.id", "gen_ai.request.model", "gen_ai.provider.name",
    "gen_ai.usage.input_tokens", "gen_ai.usage.output_tokens",
    "agentscope.usage.cache_input_tokens", "agentscope.usage.cache_creation_input_tokens",
    "agentscope.agent.reply_id", "invest.tool.state",
    "invest.selector.input_tool_count", "invest.selector.selected_tool_count",
    "invest.selector.attempts", "gen_ai.usage.total_tokens",
    "invest.selector.duration_ms", "invest.selector.registered_tool_count",
    *_DISCOVERY_COUNTS, "invest.discovery.phase", "invest.skill.metadata_count",
    "invest.selector.question_count", "invest.selector.batch_count", "invest.selector.scored_tool_count", "invest.selector.protocol",
    "invest.skill.result_bytes", "invest.discovery.actual_lookup_count", "invest.discovery.lookup_cache_hits",
}
_META = {"conversation_id", "message_id", "run_id", "user_id", "attempt", "mode"}


@dataclass(frozen=True)
class TraceConfig:
    base_url: str = "http://127.0.0.1:4318"
    service_name: str = "invest-research-agent"
    protocol: str = "http/protobuf"
    capture_input: bool = False
    capture_output: bool = False
    capture_tool_args: bool = False
    capture_tool_results: bool = False

    @classmethod
    def from_env(cls):
        return cls(
            os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT", cls.base_url).strip(),
            os.getenv("OTEL_SERVICE_NAME", cls.service_name).strip(),
            os.getenv("OTEL_EXPORTER_OTLP_PROTOCOL", cls.protocol).strip(),
            *(env_bool("OBSERVABILITY_CAPTURE_" + name, False) for name in
              ("INPUT", "OUTPUT", "TOOL_ARGS", "TOOL_RESULTS")),
        )


def _endpoint(cfg):
    url = urlsplit(cfg.base_url)
    host = {"localhost": "127.0.0.1", "127.0.0.1": "127.0.0.1", "::1": "[::1]"}.get(url.hostname)
    if (cfg.protocol != "http/protobuf" or not host or url.scheme != "http"
            or url.username is not None or url.password is not None or url.path not in {"", "/"}
            or url.query or url.fragment or not _safe_identifier(cfg.service_name)):
        raise ValueError("Requires local loopback OTLP base URL and http/protobuf")
    port = url.port if url.port is not None else 80
    if not port:
        raise ValueError("Invalid OTLP port")
    return f"http://{host}:{port}/v1/traces"


class _LoopbackSession(Session):
    def __init__(self):
        super().__init__()
        self.trust_env = False  # Never forward traces through a system proxy or attach netrc.

    def request(self, *args, **kwargs):
        kwargs["allow_redirects"] = False
        # The SDK can merge OTEL_EXPORTER_OTLP_HEADERS into its session.
        # Strip them from both places; preserve only standard transport headers.
        allowed = {"accept", "content-type", "content-encoding", "user-agent"}
        for headers in (self.headers, kwargs.get("headers") or {}):
            for key in tuple(headers):
                if key.lower() not in allowed:
                    del headers[key]
        response = super().request(*args, **kwargs)
        if 300 <= response.status_code < 400:
            response.status_code = 400  # Do not acknowledge a redirect as a successful export.
        return response



def _object(value):
    if isinstance(value, str) and len(value) <= _MAX_INSPECT:
        try:
            value = json.loads(value)
        except (ValueError, RecursionError):
            return {}
    return value if isinstance(value, dict) else {}


def _safe_identifier(value):
    return (isinstance(value, str) and _IDENTIFIER.fullmatch(value) is not None
            and _SECRET_MARKERS.search(value) is None)


def _safe_scalar(value):
    return (type(value) is int and value >= 0) or _safe_identifier(value)


def _length(value):
    return len(value) if isinstance(value, str) else 0


def _arguments(value, name, capture):
    result = {"chars": _length(value)}
    if not capture:
        return result
    data = _object(value)
    result["field_count"] = len(data)
    if name == "mcp__aktools__get_data":
        if _safe_identifier(data.get("name")) and re.fullmatch(r"[a-z][a-z0-9_]{0,100}", data["name"]):
            result["interface"] = data["name"]
        params = _object(data.get("params"))
        if isinstance(params.get("symbol"), str) and _TICKER.fullmatch(params["symbol"]):
            result["symbol"] = params["symbol"]
        for key in ("max_rows", "offset"):
            if type(data.get(key)) is int and 0 <= data[key] <= 1_000_000:
                result[key] = data[key]
    return result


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


# Trace search intent only as a fixed vocabulary and verified endpoint IDs.
# Raw user queries may contain private portfolio information or credentials.
_SEARCH_TAGS = (*_QUESTION_TAGS, "利润表", "资产负债表", "现金流量表", "主营", "股东",
                "机构持仓", "分红", "融资", "资金流", "板块", "研报", "预测",
                "历史", "日线", "分钟", "市盈率", "市净率", "市值", "目标价",
                "涨跌", "成交", "股息率", "报告期", "港股", "美股", "A股", "ESG")


def _interface_name(value):
    return (isinstance(value, str)
            and re.fullmatch(r"(?:stock|index)_[a-zA-Z0-9_]{1,60}", value) is not None
            and _SECRET_MARKERS.search(value) is None)


def safe_discovery_terms(query, definitions):
    names = [n for n in re.findall(r"\b(?:stock|index)_[A-Za-z0-9_]{3,60}\b", query)
             if n in definitions and _interface_name(n)]
    return list(dict.fromkeys([*names, *(tag for tag in _SEARCH_TAGS if tag in query)]))[:16]


def _safe_list(value, validator, max_items):
    try:
        raw = json.loads(value) if isinstance(value, str) and len(value) <= 10000 else None
        return raw if isinstance(raw, list) and len(raw) <= max_items and all(validator(v) for v in raw) else None
    except (ValueError, TypeError, RecursionError):
        return None

def _clean(span, cfg):
    raw = span.attributes or {}
    operation = raw.get("gen_ai.operation.name")
    kind = {"invoke_agent": "agent", "chat": "generation", "execute_tool": "tool",
            "invest_run": "agent", "tool_selector": "generation", "jev_selector": "generation",
            "jev_catalog_recall": "generation"}.get(operation)
    if operation in _DISCOVERY_STAGES:
        kind = "tool"
    if getattr(span.instrumentation_scope, "name", None) != "agentscope" or kind is None:
        return None
    attrs = {key: value for key, value in raw.items()
             if key in _SAFE and (_safe_scalar(value) or (
                 key in {"gen_ai.tool.call.id", "agentscope.agent.reply_id"}
                 and isinstance(value, str)
                 and re.fullmatch(r"(?:[a-f0-9]{32}|[a-f0-9-]{36})", value)
             ))}
    attrs["invest.span_type"] = kind
    if operation in {"akshare_search", "jev_catalog_recall"}:
        detail = _discovery_candidates(raw.get("invest.discovery.candidates"))
        if detail is not None:
            attrs["invest.discovery.candidates"] = detail
    if operation in {"tool_selector", "jev_selector", "jev_catalog_recall"}:
        for key in ("invest.selector.selection_success", "invest.selector.fallback_used"):
            if type(raw.get(key)) is bool:
                attrs[key] = raw[key]
        if raw.get("invest.selector.selection_outcome") in {"selected","no_candidates","no_qualified_tools","technical_failure"}:
            attrs["invest.selector.selection_outcome"] = raw["invest.selector.selection_outcome"]
        reason = raw.get("invest.selector.fallback_reason")
        if reason in _SELECTOR_FALLBACKS:
            attrs["invest.selector.fallback_reason"] = reason
        detail = _selector_detail(raw.get("invest.selector.detail"))
        if detail:
            attrs["invest.selector.detail"] = detail
    if operation in {"akshare_search", "dynamic_tool_registration", "skill_metadata", "execute_tool"}:
        from agent_service.tools.akshare.catalog import GROUP_SKILLS
        valid_skills = set(GROUP_SKILLS.values())
        skill = raw.get("invest.skill.name")
        if isinstance(skill, str) and skill in valid_skills:
            attrs["invest.skill.name"] = skill
        stage = raw.get("invest.skill.stage")
        if stage in ("metadata", "body_read", "reference_read"):
            attrs["invest.skill.stage"] = stage
        reference = raw.get("invest.skill.reference")
        if reference in ("interface-index.md", "data-guide.md"):
            attrs["invest.skill.reference"] = reference
        if type(raw.get("invest.skill.reused")) is bool:
            attrs["invest.skill.reused"] = raw["invest.skill.reused"]
        candidates = _safe_list(raw.get("invest.skill.candidates"), _interface_name, 8)
        if candidates is not None:
            attrs["invest.skill.candidates"] = json.dumps(candidates)
        status_value = raw.get("invest.skill.status")
        if status_value in ("success", "error"):
            attrs["invest.skill.status"] = status_value
        skill_names = _safe_list(raw.get("invest.skill.names"), lambda v: isinstance(v, str) and v in valid_skills, 9)
        if skill_names is not None:
            attrs["invest.skill.names"] = json.dumps(skill_names)
        if operation == "akshare_search":
            terms = _safe_list(raw.get("invest.discovery.search_terms"),
                lambda v: isinstance(v, list) and len(v) <= 16 and all(
                    isinstance(t, str) and (t in _SEARCH_TAGS or _interface_name(t)) for t in v), 32)
            if terms is not None:
                attrs["invest.discovery.search_terms"] = json.dumps(terms, ensure_ascii=False)
        if operation == "dynamic_tool_registration":
            registered = _safe_list(raw.get("invest.discovery.registered"), _interface_name, 32)
            if registered is not None:
                attrs["invest.discovery.registered"] = json.dumps(registered)
    status = span.status
    if kind == "agent":
        for key in _META:
            name = "invest." + key
            value = raw.get(name)
            if key == "user_id":
                if isinstance(value, str) and re.fullmatch(r"[a-f0-9]{64}", value):
                    attrs[name] = value
            elif _safe_scalar(value):
                attrs[name] = value
        label = raw.get("invest.question_label")
        if isinstance(label, str):
            tags = label.split(" / ")
            if 0 < len(tags) <= 3 and all(tag in _QUESTION_TAGS for tag in tags):
                attrs["invest.question_label"] = label
    if kind == "generation":
        attrs["invest.token_usage"] = (
            "available" if all("gen_ai.usage." + key + "_tokens" in attrs
                               and type(attrs["gen_ai.usage." + key + "_tokens"]) is int
                               for key in ("input", "output")) else "unavailable"
        )
    if kind == "tool" and operation not in _DISCOVERY_STAGES:
        name = attrs.setdefault("gen_ai.tool.name", "unreported_tool")
        attrs["invest.tool_kind"] = "mcp" if isinstance(name, str) and name.startswith("mcp__") else "local"
        args = _arguments(raw.get("gen_ai.tool.call.arguments"), name, cfg.capture_tool_args)
        result = {"chars": _length(raw.get("gen_ai.tool.call.result"))}
        state = attrs.pop("invest.tool.state", None)
        if isinstance(state, str) and state in _STATE:
            attrs["invest.tool.state"] = state
            if cfg.capture_tool_results:
                result["state"] = state
            if state in _FAILURES:
                status = Status(StatusCode.ERROR)
        attrs["invest.tool_args_summary"] = json.dumps(args)
        attrs["invest.tool_result_summary"] = json.dumps(result)
    elif operation not in _DISCOVERY_STAGES:
        for direction, detailed in (("input", cfg.capture_input), ("output", cfg.capture_output)):
            value = raw.get("gen_ai." + direction + "_messages")
            summary = {"chars": _length(value)}
            if detailed and isinstance(value, str) and len(value) <= _MAX_INSPECT:
                try:
                    parsed = json.loads(value)
                    if isinstance(parsed, list):
                        summary["message_count"] = len(parsed)
                except (ValueError, RecursionError):
                    pass
            attrs["invest." + direction + "_summary"] = json.dumps(summary)
    if status.status_code is StatusCode.ERROR:
        # Keep an exception's class, not arbitrary messages or a stack trace.
        for event in span.events:
            error = (event.attributes or {}).get("exception.type")
            if event.name == "exception" and isinstance(error, str) and _safe_scalar(error):
                attrs["error.type"] = error
                break
        status = Status(StatusCode.ERROR)

    suffix = attrs.get({"agent": "gen_ai.agent.name", "generation": "gen_ai.request.model",
                        "tool": "gen_ai.tool.name"}[kind], "")
    return ReadableSpan(
        name=f"{operation} {suffix}".rstrip(), context=span.context, parent=span.parent,
        resource=span.resource, attributes=attrs, kind=span.kind, status=status,
        start_time=span.start_time, end_time=span.end_time,
        instrumentation_scope=span.instrumentation_scope,
    )


class _PrivacyBoundary(SpanProcessor):
    def __init__(self, downstream, config):
        self._downstream = downstream
        self._config = config

    def on_start(self, span, parent_context=None):
        if not span.parent and (ids := _ids.get()) is not None:
            if (span.attributes or {}).get("gen_ai.operation.name") == "invoke_agent":
                span.set_attributes(ids)

    def on_end(self, span):
        try:
            clean = _clean(span, self._config)
            if clean is not None:
                self._downstream.on_end(clean)
        except Exception:
            log.warning("OTLP span dropped at privacy boundary")

    def shutdown(self):
        return self._downstream.shutdown()

    def force_flush(self, timeout_millis=30_000):
        return self._downstream.force_flush(timeout_millis)


class _PrivateProvider(TracerProvider):
    def __init__(self, config):
        self._trace_config = config
        # Do not attach environment-supplied OTel resource attributes.
        from opentelemetry.sdk.resources import Resource
        super().__init__(resource=Resource({"service.name": config.service_name}))

    def add_span_processor(self, span_processor):
        super().add_span_processor(_PrivacyBoundary(span_processor, self._trace_config))


def _make_processor(cfg):
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
    from opentelemetry.sdk.trace.export import BatchSpanProcessor

    # Avoid inheriting environment credentials, custom headers, or proxy routing.
    from opentelemetry.exporter.otlp.proto.http import Compression
    exporter = OTLPSpanExporter(endpoint=_endpoint(cfg), timeout=3, headers={"Accept": "application/x-protobuf"},
                                compression=Compression.NoCompression, session=_LoopbackSession(),
                                max_request_size=1024 * 1024)
    return BatchSpanProcessor(exporter, max_queue_size=1024, max_export_batch_size=128,
                              schedule_delay_millis=2000)


@lru_cache(maxsize=1)
def _setup(cfg):
    provider = None
    try:
        if not isinstance(trace.get_tracer_provider(), ProxyTracerProvider):
            log.warning("OTLP tracing disabled: existing global OTel provider cannot enforce privacy")
            return None
        provider = _PrivateProvider(cfg)
        provider.add_span_processor(_make_processor(cfg))
        trace.set_tracer_provider(provider)
        if trace.get_tracer_provider() is not provider:
            provider.shutdown()
            return None
        return provider
    except Exception as error:
        if provider is not None:
            try:
                provider.shutdown()
            except Exception:
                pass
        log.warning("OTLP tracing disabled: setup failed (%s)", type(error).__name__)
        return None


class _RunTracing(TracingMiddleware):
    def __init__(self, run):
        self.ids = {}
        self.parent_context = None
        for key in ("conversation_id", "message_id", "run_id", "attempt"):
            value = getattr(run, key, None)
            if value is not None:
                self.ids["invest." + key] = str(value)
        self.ids["invest.mode"] = str(getattr(run, "run_type", "chat"))
        question = getattr(run, "question", "")
        if isinstance(question, str):
            tags = [tag for tag in _QUESTION_TAGS if tag in question[:4096]][:3]
            if tags:
                self.ids["invest.question_label"] = " / ".join(tags)
        if getattr(run, "user_id", None) is not None:
            scoped = f"{getattr(run, 'tenant_id', '')}:{run.user_id}"
            self.ids["invest.user_id"] = hashlib.sha256(scoped.encode()).hexdigest()

    async def on_reply(self, agent, input_kwargs, next_handler):
        # A Reply is its own trace, not a child of a previous Run or worker span.
        # Like upstream middleware, never retain a context token across a yield.
        async with aclosing(super().on_reply(agent, input_kwargs, next_handler)) as upstream:
            while True:
                outer = context.attach(self.parent_context if self.parent_context is not None else context.Context())
                ids = _ids.set(self.ids)
                try:
                    item = await anext(upstream)
                except StopAsyncIteration:
                    return
                finally:
                    _ids.reset(ids)
                    context.detach(outer)
                yield item


class _ToolState(MiddlewareBase):
    def __init__(self):
        self.executed = set()

    async def on_acting(self, agent, input_kwargs, next_handler):
        # AgentScope 2.0.12 yields raw ToolChunks/ToolResponse here.
        call_id = getattr(input_kwargs.get("tool_call"), "id", None)
        if call_id:
            self.executed.add(call_id)
        async for item in next_handler(**input_kwargs):
            if call_id and isinstance(item, (ToolChunk, ToolResponse)):
                state = str(getattr(item.state, "value", item.state)).lower()
                trace.get_current_span().set_attribute("invest.tool.state", state)
            yield item

    async def on_reply(self, agent, input_kwargs, next_handler):
        # Framework-denied/invalid calls can return structured events without
        # ever reaching on_acting. Record only these unrepresented attempts.
        starts = {}
        self.executed.clear()
        async with aclosing(next_handler(**input_kwargs)) as stream:
            async for item in stream:
                if isinstance(item, ToolResultStartEvent):
                    starts[item.tool_call_id] = (time.time_ns(), str(item.tool_call_name))
                elif isinstance(item, ToolResultEndEvent):
                    started = starts.pop(item.tool_call_id, None)
                    executed = item.tool_call_id in self.executed
                    self.executed.discard(item.tool_call_id)
                    state = str(getattr(item.state, "value", item.state)).lower()
                    if started and not executed and state in {"error", "denied", "interrupted"}:
                        start, name = started
                        span = trace.get_tracer("agentscope", "2.0.12").start_span(
                            "execute_tool " + name, start_time=start, attributes={
                                "gen_ai.operation.name": "execute_tool",
                                "gen_ai.tool.name": name, "gen_ai.tool.call.id": item.tool_call_id,
                                "invest.tool.state": state,
                            },
                        )
                        span.end()
                yield item


def tracing_middlewares(run):
    if not env_bool("OBSERVABILITY_ENABLED", False):
        return []
    with _init_lock:
        provider = _setup(TraceConfig.from_env())
    return [_RunTracing(run), _ToolState()] if provider is not None else []


@contextmanager
def financial_run_trace(ctx, chain):
    """Explicit parent links; never attach a context token across a stream yield."""
    tracer_middleware = next((m for m in chain if isinstance(m, _RunTracing)), None)
    if (tracer_middleware is None
            or not env_bool("INVESTMENT_DATA_DYNAMIC_TOOLS_ENABLED", False)):
        yield
        return
    tracer = trace.get_tracer("agentscope", "2.0.12")
    root = tracer.start_span("invest_run", context=context.Context(), attributes={
        "gen_ai.operation.name": "invest_run", "gen_ai.agent.name": "research_run",
        **tracer_middleware.ids,
    })
    parent = trace.set_span_in_context(root, context.Context())
    previous = tracer_middleware.parent_context
    tracer_middleware.parent_context = parent
    ctx.selector_trace_context = parent
    try:
        yield
    except BaseException:
        root.set_status(Status(StatusCode.ERROR))
        raise
    finally:
        root.end()
        tracer_middleware.parent_context = previous
        ctx.selector_trace_context = None


@contextmanager
def discovery_root(ctx, initial=True):
    parent = getattr(ctx, "selector_trace_context", None) if initial else context.get_current()
    if parent is None or not trace.get_current_span(parent).get_span_context().is_valid:
        yield
        return
    with trace.get_tracer("agentscope", "2.0.12").start_as_current_span(
            "tool_discovery", context=parent, attributes={
                "gen_ai.operation.name": "tool_discovery",
                "invest.discovery.phase": "initial" if initial else "extension"},
            record_exception=False, set_status_on_exception=False) as span:
        token = _discovery_parent.set(trace.set_span_in_context(span))
        try:
            yield
            span.set_status(Status(StatusCode.OK))
        except BaseException:
            span.set_status(Status(StatusCode.ERROR))
            raise
        finally:
            _discovery_parent.reset(token)


@contextmanager
def discovery_stage(ctx, name, initial):
    parent = _discovery_parent.get()
    if parent is None:
        yield lambda *_: None
        return
    with trace.get_tracer("agentscope", "2.0.12").start_as_current_span(
            name, context=parent, attributes={"gen_ai.operation.name": name,
                "invest.discovery.phase": "initial" if initial else "extension"},
            record_exception=False, set_status_on_exception=False) as span:
        try:
            yield span.set_attribute
            failed = name == "jev_catalog_recall" and span.attributes.get("invest.selector.selection_success") is False
            span.set_status(Status(StatusCode.ERROR if failed else StatusCode.OK))
        except BaseException:
            span.set_status(Status(StatusCode.ERROR))
            raise


@contextmanager
def selector_trace(ctx, discovery):
    parent = _discovery_parent.get() or getattr(ctx, "selector_trace_context", None)
    if parent is None:
        yield
        return
    span = trace.get_tracer("agentscope", "2.0.12").start_span(
        "jev_selector", context=parent, attributes={"gen_ai.operation.name": "jev_selector",
            "gen_ai.request.model": ctx.settings.investment_tool_selector_model})
    try:
        yield
    finally:
        info = discovery.selector or {}
        for source, target in (("input_tool_count", "invest.selector.input_tool_count"),
                               ("selected_tool_count", "invest.selector.selected_tool_count"),
                               ("attempts", "invest.selector.attempts"),
                               ("registered_tool_count", "invest.selector.registered_tool_count"),
                               ("question_count", "invest.selector.question_count"),
                               ("batch_count", "invest.selector.batch_count"),
                               ("scored_tool_count", "invest.selector.scored_tool_count"),
                               ("input_tokens", "gen_ai.usage.input_tokens"),
                               ("output_tokens", "gen_ai.usage.output_tokens"),
                               ("total_tokens", "gen_ai.usage.total_tokens")):
            value = info.get(source)
            if type(value) is int:
                span.set_attribute(target, value)
        if info.get("protocol") in {"decisions", "chat_completions"}:
            span.set_attribute("invest.selector.protocol", info["protocol"])
        if type(info.get("duration_ms")) in {int, float}:
            span.set_attribute("invest.selector.duration_ms", round(info["duration_ms"]))
        for key in ("selection_success", "fallback_used", "fallback_reason", "selection_outcome"):
            if info.get(key) is not None:
                span.set_attribute("invest.selector." + key, info[key])
        span.set_attribute("invest.selector.detail", json.dumps({
            key: info.get(key, [] if key != "exclusions" else {})
            for key in ("rankings", "selected", "registered", "exclusions")
        }, separators=(",", ":")))
        span.set_status(Status(StatusCode.OK if info.get("selection_success") else StatusCode.ERROR))
        span.end()
