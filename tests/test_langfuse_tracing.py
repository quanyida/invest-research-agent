import asyncio
from dataclasses import replace
from types import SimpleNamespace
import json
import uuid

import pytest
from agentscope.credential import OpenAICredential
from agentscope.message import TextBlock, ToolCallBlock
from agentscope.model import ChatResponse, OpenAIChatModel
from opentelemetry import trace
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from agent_service.agents import langfuse_tracing as tracing
from agent_service.agents.agentscope_runtime import AgentScopeRunner
from tests.test_aktools_mcp import set_server

SECRET = "CONFIDENTIAL_TEST_VALUE_NOT_FOR_OTLP"


class Script(OpenAIChatModel):
    def __init__(self, actions):
        super().__init__(credential=OpenAICredential(api_key="fake-local"), model="test-model", stream=False)
        self.actions = iter(actions)

    async def count_tokens(self, messages, tools=None):
        return 100

    async def __call__(self, messages, **kwargs):
        await asyncio.sleep(0)
        action = next(self.actions)
        if isinstance(action, Exception):
            raise action
        if action:
            name, args = action
            content = [ToolCallBlock(id=uuid.uuid4().hex, name=name, input=json.dumps(args))]
        else:
            content = [TextBlock(text=SECRET)]
        return ChatResponse(content=content, is_last=True)


def new_run():
    return SimpleNamespace(
        question=SECRET, conversation_id=uuid.uuid4(), message_id=uuid.uuid4(),
        request_id=uuid.uuid4(), run_id=uuid.uuid4(), user_id=uuid.uuid4(), run_type="chat",
    )


async def execute(run, model):
    runner = AgentScopeRunner()
    runner.settings = replace(runner.settings, memory_service_url="", user_profile_enabled=False)
    runner._model = lambda: model
    chat = SimpleNamespace(scope_messages=lambda: [], history_source="api",
                           history_complete=True, history_pages=0, recent_turns=[])
    return [item async for item in runner.stream(run, chat=chat)]


@pytest.fixture
def captured(monkeypatch):
    exporter = InMemorySpanExporter()
    provider = tracing._PrivateProvider(tracing.TraceConfig("", "", "", True, True, True, True))
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    monkeypatch.setattr(trace, "get_tracer_provider", lambda: provider)
    monkeypatch.setattr(tracing, "_setup", lambda cfg: True)
    monkeypatch.setenv("LANGFUSE_ENABLED", "true")
    monkeypatch.setenv("WEB_SEARCH_ENABLED", "false")
    yield exporter
    provider.shutdown()


@pytest.mark.asyncio
async def test_run_tree_has_mcp_native_and_structured_failure(captured, set_server):
    set_server[2].extra = SECRET
    run = new_run()
    await execute(run, Script([
        ("mcp__aktools__get_data", {"name": "stock_zygc_em", "params": {"symbol": "SH603893",
                                                                      "password": SECRET}}),
        ("calculate_evidence", {"operation": "divide", "inputs": [{"evidence_id": "E99-1"}, {"evidence_id": "E99-2"}]}),
        None,
    ]))
    spans = captured.get_finished_spans()
    [root] = [s for s in spans if s.parent is None]
    assert root.attributes["langfuse.trace.metadata.run_id"] == str(run.run_id)
    assert root.attributes["langfuse.trace.metadata.conversation_id"] == str(run.conversation_id)
    assert root.attributes["langfuse.trace.metadata.message_id"] == str(run.message_id)
    assert root.attributes["user.id"] != str(run.user_id)
    assert all(s.parent.span_id == root.context.span_id and s.context.trace_id == root.context.trace_id
               and root.start_time <= s.start_time <= s.end_time <= root.end_time
               for s in spans if s is not root)
    models = [s for s in spans if s.attributes["langfuse.observation.type"] == "generation"]
    assert len(models) == 3
    assert all(s.attributes["invest.token_usage"] == "unavailable" for s in models)
    tools = {s.name: s for s in spans if s.attributes["langfuse.observation.type"] == "tool"}
    assert set(tools) == {"execute_tool mcp__aktools__get_data", "execute_tool calculate_evidence"}
    assert tools["execute_tool calculate_evidence"].status.status_code is trace.StatusCode.ERROR
    ok = tools["execute_tool mcp__aktools__get_data"]
    assert ok.status.status_code is trace.StatusCode.OK
    assert json.loads(ok.attributes["langfuse.observation.input"])["symbol"] == "SH603893"
    assert all(SECRET not in s.to_json() and not s.events for s in spans)


@pytest.mark.asyncio
async def test_distinct_runs_and_error_and_disabled(captured, monkeypatch):
    first, second, failure = new_run(), new_run(), new_run()
    ambient = trace.get_tracer("other-instrumentation")
    with ambient.start_as_current_span("ambient"):
        await asyncio.gather(execute(first, Script([None])), execute(second, Script([None])))
        with pytest.raises(Exception):
            await execute(failure, Script([RuntimeError(SECRET)]))
    records = captured.get_finished_spans()
    roots = [s for s in records if s.parent is None]
    assert len(roots) == 3
    assert len({s.context.trace_id for s in roots}) == 3
    assert {s.attributes["langfuse.trace.metadata.run_id"] for s in roots} == {
        str(run.run_id) for run in (first, second, failure)}
    assert sum(s.status.status_code is trace.StatusCode.ERROR for s in records) >= 2
    assert all(SECRET not in s.to_json() for s in records)
    monkeypatch.setenv("LANGFUSE_ENABLED", "false")
    await execute(new_run(), Script([None]))
    assert captured.get_finished_spans() == records


def test_sanitizer_preserves_real_token_counts_and_drops_all_unknown_fields():
    attrs = {"gen_ai.operation.name": "chat", "gen_ai.usage.input_tokens": 1024,
             "gen_ai.usage.output_tokens": 256, "gen_ai.input.messages": SECRET,
             "custom_metadata": SECRET, "gen_ai.tool.definitions": SECRET}
    exporter = InMemorySpanExporter()
    provider = tracing._PrivateProvider(tracing.TraceConfig("", "", ""))
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    with provider.get_tracer("agentscope").start_as_current_span("chat", attributes=attrs):
        pass
    [span] = exporter.get_finished_spans()
    assert json.loads(span.attributes["langfuse.observation.usage_details"]) == {"input": 1024, "output": 256}
    assert span.attributes["invest.token_usage"] == "available"
    assert SECRET not in span.to_json()
    provider.shutdown()


def test_missing_config_does_not_initialize_telemetry(monkeypatch):
    monkeypatch.setenv("LANGFUSE_ENABLED", "true")
    for name in ("BASE_URL", "PUBLIC_KEY", "SECRET_KEY"):
        monkeypatch.delenv("LANGFUSE_" + name, raising=False)
    try:
        assert tracing.tracing_middlewares(new_run()) == []
    finally:
        tracing._setup.cache_clear()



def test_sdk_sends_clean_protobuf_in_batches():
    """Real Langfuse SDK and OTel HTTP exporter; loopback sink, no app/backend mock."""
    import gzip
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from threading import Event, Thread
    from langfuse import Langfuse
    from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest

    received = []
    enqueued = Event()

    class Sink(BaseHTTPRequestHandler):
        def do_POST(self):
            raw = self.rfile.read(int(self.headers["Content-Length"]))
            if self.headers.get("Content-Encoding") == "gzip":
                raw = gzip.decompress(raw)
            received.append((self.path, raw))
            self.send_response(200)
            self.send_header("Content-Length", "0")
            self.end_headers()
            enqueued.set()

        def log_message(self, *_):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Sink) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        url = f"http://127.0.0.1:{server.server_port}"
        cfg = tracing.TraceConfig(url, "pk-test-tracing", "sk-test-tracing")
        provider = tracing._PrivateProvider(cfg)
        try:
            Langfuse(public_key=cfg.public_key, secret_key=cfg.secret_key, base_url=url,
                     tracer_provider=provider, flush_at=2, flush_interval=5, timeout=2,
                     should_export_span=tracing._accept_span)
            otel = provider.get_tracer("agentscope")
            with otel.start_as_current_span("agent " + SECRET, attributes={
                "gen_ai.operation.name": "invoke_agent", "gen_ai.agent.name": "fixture",
                "gen_ai.input.messages": SECRET,
            }) as root:
                with otel.start_as_current_span("tool " + SECRET, attributes={
                    "gen_ai.operation.name": "execute_tool", "gen_ai.tool.name": "fixture_tool",
                    "gen_ai.tool.call.result": SECRET, "invest.tool.state": "error",
                }):
                    pass
            assert enqueued.wait(5)
            [request] = received
            assert request[0] == "/api/public/otel/v1/traces"
            assert SECRET.encode() not in request[1]
            batch = ExportTraceServiceRequest.FromString(request[1])
            spans = [s for r in batch.resource_spans for scope in r.scope_spans for s in scope.spans]
            assert len(spans) == 2
            child = next(s for s in spans if s.parent_span_id)
            assert child.parent_span_id == root.context.span_id.to_bytes(8, "big")
            assert child.status.code == 2
        finally:
            provider.shutdown()
            server.shutdown()
            thread.join(timeout=5)


@pytest.mark.asyncio
async def test_invalid_call_that_never_reaches_acting_is_not_lost(captured):
    await execute(new_run(), Script([
        ("calculate_evidence", {"operation": "divide", "inputs": []}), None,
    ]))
    [failure] = [s for s in captured.get_finished_spans() if s.name == "execute_tool calculate_evidence"]
    assert failure.status.status_code is trace.StatusCode.ERROR
    assert failure.parent is not None
    assert failure.attributes["invest.tool.state"] == "error"
