"""Process-local AgentScope tracing; only allowlisted span copies reach Langfuse."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import time
from contextlib import aclosing
from contextvars import ContextVar
from dataclasses import dataclass, field
from functools import lru_cache
from threading import Lock
from urllib.parse import urlsplit

from agentscope.event import ToolResultEndEvent, ToolResultStartEvent
from agentscope.middleware import MiddlewareBase, TracingMiddleware
from agentscope.tool import ToolChunk, ToolResponse
from opentelemetry import context, trace
from opentelemetry.sdk.trace import ReadableSpan, SpanProcessor, TracerProvider
from opentelemetry.trace import ProxyTracerProvider, Status, StatusCode

from packages.env import env_bool

log = logging.getLogger(__name__)
_ids = ContextVar("invest_trace_ids", default=None)
_init_lock = Lock()
_IDENTIFIER = re.compile(r"[A-Za-z0-9_./:-]{1,200}\Z")
_TICKER = re.compile(r"(?i)(?:[A-Z]{2})?[0-9]{5,6}(?:\.[A-Z]{2})?\Z")
_MAX_INSPECT = 16_384
_SAFE = {
    "gen_ai.operation.name", "gen_ai.agent.name", "gen_ai.tool.name",
    "gen_ai.tool.call.id", "gen_ai.request.model", "gen_ai.provider.name",
    "gen_ai.usage.input_tokens", "gen_ai.usage.output_tokens",
    "agentscope.usage.cache_input_tokens", "agentscope.usage.cache_creation_input_tokens",
    "agentscope.agent.reply_id", "invest.tool.state",
}
_META = {"conversation_id", "message_id", "run_id", "user_id", "attempt", "mode"}


@dataclass(frozen=True)
class TraceConfig:
    base_url: str
    public_key: str = field(repr=False)
    secret_key: str = field(repr=False)
    capture_input: bool = False
    capture_output: bool = False
    capture_tool_args: bool = False
    capture_tool_results: bool = False

    @classmethod
    def from_env(cls):
        return cls(
            os.getenv("LANGFUSE_BASE_URL", "").strip().rstrip("/"),
            os.getenv("LANGFUSE_PUBLIC_KEY", "").strip(),
            os.getenv("LANGFUSE_SECRET_KEY", "").strip(),
            *(env_bool("LANGFUSE_CAPTURE_" + name, False) for name in
              ("INPUT", "OUTPUT", "TOOL_ARGS", "TOOL_RESULTS")),
        )


def _object(value):
    if isinstance(value, str) and len(value) <= _MAX_INSPECT:
        try:
            value = json.loads(value)
        except (ValueError, RecursionError):
            return {}
    return value if isinstance(value, dict) else {}


def _safe_scalar(value):
    return ((type(value) is int and value >= 0) or
            (isinstance(value, str) and _IDENTIFIER.fullmatch(value) is not None))


def _length(value):
    return len(value) if isinstance(value, str) else 0


def _arguments(value, name, capture):
    result = {"chars": _length(value)}
    if not capture:
        return result
    data = _object(value)
    result["field_count"] = len(data)
    if name == "mcp__aktools__get_data":
        if isinstance(data.get("name"), str) and re.fullmatch(r"[a-z][a-z0-9_]{0,100}", data["name"]):
            result["interface"] = data["name"]
        params = _object(data.get("params"))
        if isinstance(params.get("symbol"), str) and _TICKER.fullmatch(params["symbol"]):
            result["symbol"] = params["symbol"]
        for key in ("max_rows", "offset"):
            if type(data.get(key)) is int and 0 <= data[key] <= 1_000_000:
                result[key] = data[key]
    return result


def _clean(span, cfg):
    raw = span.attributes or {}
    operation = raw.get("gen_ai.operation.name")
    kind = {"invoke_agent": "agent", "chat": "generation", "execute_tool": "tool"}.get(operation)
    if getattr(span.instrumentation_scope, "name", None) != "agentscope" or kind is None:
        return None
    attrs = {key: value for key, value in raw.items()
             if key in _SAFE and _safe_scalar(value)}
    attrs["langfuse.observation.type"] = kind
    status = span.status
    if kind == "agent":
        attrs["langfuse.internal.is_app_root"] = True
        for key in _META:
            value = raw.get("invest." + key)
            if _safe_scalar(value):
                attrs["langfuse.trace.metadata." + key] = value
        if "invest.user_id" in raw:
            attrs["user.id"] = attrs.get("langfuse.trace.metadata.user_id", "")
        if "invest.conversation_id" in raw:
            attrs["session.id"] = attrs.get("langfuse.trace.metadata.conversation_id", "")
    if kind == "generation":
        if "gen_ai.request.model" in attrs:
            attrs["langfuse.observation.model.name"] = attrs["gen_ai.request.model"]
        usage = {k: attrs["gen_ai.usage." + k + "_tokens"] for k in ("input", "output")
                 if type(attrs.get("gen_ai.usage." + k + "_tokens")) is int}
        if usage:
            attrs["langfuse.observation.usage_details"] = json.dumps(usage)
        usage_status = "available" if len(usage) == 2 else "unavailable"
        attrs["invest.token_usage"] = usage_status
        attrs["langfuse.observation.metadata.token_usage_status"] = json.dumps(usage_status)
    if kind == "tool":
        name = attrs.get("gen_ai.tool.name", "")
        args = _arguments(raw.get("gen_ai.tool.call.arguments"), name, cfg.capture_tool_args)
        result = {"chars": _length(raw.get("gen_ai.tool.call.result"))}
        state = attrs.get("invest.tool.state")
        if cfg.capture_tool_results and state:
            result["state"] = state
        attrs["langfuse.observation.input"] = json.dumps(args)
        attrs["langfuse.observation.output"] = json.dumps(result)
        if state in {"error", "failed", "failure", "cancelled", "interrupted", "denied"}:
            status = Status(StatusCode.ERROR)
            attrs["langfuse.observation.status_message"] = "Tool returned state: " + state
    else:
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
            attrs["langfuse.observation." + direction] = json.dumps(summary)
    if status.status_code is StatusCode.ERROR:
        # OTel exceptions contain unsanitized messages and stacktraces. Export
        # only the class, never the description or the actual exception event.
        for event in span.events:
            error = (event.attributes or {}).get("exception.type")
            if event.name == "exception" and _safe_scalar(error):
                attrs["error.type"] = error
                attrs.setdefault("langfuse.observation.status_message", "Exception: " + error)
                break
        attrs["langfuse.observation.level"] = "ERROR"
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
            log.warning("Langfuse span dropped at privacy boundary")

    def shutdown(self):
        return self._downstream.shutdown()

    def force_flush(self, timeout_millis=30_000):
        return self._downstream.force_flush(timeout_millis)


class _PrivateProvider(TracerProvider):
    def __init__(self, config):
        self._trace_config = config
        self.has_processor = False
        # Do not attach environment-supplied OTel resource attributes.
        from opentelemetry.sdk.resources import Resource
        super().__init__(resource=Resource({"service.name": "invest-agent"}))

    def add_span_processor(self, span_processor):
        super().add_span_processor(_PrivacyBoundary(span_processor, self._trace_config))
        self.has_processor = True


def _accept_span(span):
    return getattr(span.instrumentation_scope, "name", None) == "agentscope"


@lru_cache(maxsize=1)
def _setup(cfg):
    provider = None
    try:
        url = urlsplit(cfg.base_url)
        if (url.scheme not in {"http", "https"} or not url.hostname or url.username is not None
                or url.password is not None or url.query or url.fragment or
                not cfg.public_key or not cfg.secret_key):
            log.warning("Langfuse disabled: configure explicit self-hosted URL and project keys")
            return None
        if not isinstance(trace.get_tracer_provider(), ProxyTracerProvider):
            log.warning("Langfuse disabled: existing global OTel provider cannot enforce privacy")
            return None
        from langfuse import Langfuse

        provider = _PrivateProvider(cfg)
        client = Langfuse(
            public_key=cfg.public_key, secret_key=cfg.secret_key, base_url=cfg.base_url,
            tracer_provider=provider, should_export_span=_accept_span,
            timeout=3, flush_at=128, flush_interval=2, sample_rate=1, debug=False,
            otel_compression="none",
        )
        if not provider.has_processor:
            provider.shutdown()
            log.warning("Langfuse disabled: SDK tracing was not enabled")
            return None
        trace.set_tracer_provider(provider)
        if trace.get_tracer_provider() is not provider:
            provider.shutdown()
            return None
        return client
    except Exception as error:
        if provider is not None:
            try:
                provider.shutdown()
            except Exception:
                pass
        log.warning("Langfuse disabled: setup failed (%s)", type(error).__name__)
        return None


class _RunTracing(TracingMiddleware):
    def __init__(self, run):
        self.ids = {}
        for key in ("conversation_id", "message_id", "run_id", "attempt"):
            value = getattr(run, key, None)
            if value is not None:
                self.ids["invest." + key] = str(value)
        self.ids["invest.mode"] = str(getattr(run, "run_type", "chat"))
        if getattr(run, "user_id", None) is not None:
            scoped = f"{getattr(run, 'tenant_id', '')}:{run.user_id}"
            self.ids["invest.user_id"] = hashlib.sha256(scoped.encode()).hexdigest()

    async def on_reply(self, agent, input_kwargs, next_handler):
        # A Reply is its own trace, not a child of a previous Run or worker span.
        # Like upstream middleware, never retain a context token across a yield.
        async with aclosing(super().on_reply(agent, input_kwargs, next_handler)) as upstream:
            while True:
                outer = context.attach(context.Context())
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
    if not env_bool("LANGFUSE_ENABLED", False):
        return []
    with _init_lock:
        client = _setup(TraceConfig.from_env())
    return [_RunTracing(run), _ToolState()] if client is not None else []
