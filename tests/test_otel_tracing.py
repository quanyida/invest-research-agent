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

from agent_service.agents import otel_tracing as tracing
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
    provider = tracing._PrivateProvider(tracing.TraceConfig(capture_input=True, capture_output=True, capture_tool_args=True, capture_tool_results=True))
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    monkeypatch.setattr(trace, "get_tracer_provider", lambda: provider)
    monkeypatch.setattr(tracing, "_setup", lambda cfg: True)
    monkeypatch.setenv("OBSERVABILITY_ENABLED", "true")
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
    assert root.attributes["invest.run_id"] == str(run.run_id)
    assert root.attributes["invest.conversation_id"] == str(run.conversation_id)
    assert root.attributes["invest.message_id"] == str(run.message_id)
    assert root.attributes["invest.user_id"] != str(run.user_id)
    assert all(s.parent.span_id == root.context.span_id and s.context.trace_id == root.context.trace_id
               and root.start_time <= s.start_time <= s.end_time <= root.end_time
               for s in spans if s is not root)
    models = [s for s in spans if s.attributes["invest.span_type"] == "generation"]
    assert len(models) == 3
    assert all(s.attributes["invest.token_usage"] == "unavailable" for s in models)
    tools = {s.name: s for s in spans if s.attributes["invest.span_type"] == "tool"}
    assert set(tools) == {"execute_tool mcp__aktools__get_data", "execute_tool calculate_evidence"}
    assert tools["execute_tool calculate_evidence"].status.status_code is trace.StatusCode.ERROR
    assert tools["execute_tool calculate_evidence"].attributes["invest.tool_kind"] == "local"
    ok = tools["execute_tool mcp__aktools__get_data"]
    assert ok.status.status_code is trace.StatusCode.OK
    assert ok.attributes["invest.tool_kind"] == "mcp"
    assert json.loads(ok.attributes["invest.tool_args_summary"])["symbol"] == "SH603893"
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
    assert {s.attributes["invest.run_id"] for s in roots} == {
        str(run.run_id) for run in (first, second, failure)}
    assert sum(s.status.status_code is trace.StatusCode.ERROR for s in records) >= 2
    assert all(SECRET not in s.to_json() for s in records)
    monkeypatch.setenv("OBSERVABILITY_ENABLED", "false")
    await execute(new_run(), Script([None]))
    assert captured.get_finished_spans() == records


def test_sanitizer_preserves_real_token_counts_and_drops_all_unknown_fields():
    attrs = {"gen_ai.operation.name": "chat", "gen_ai.usage.input_tokens": 1024,
             "gen_ai.usage.output_tokens": 256, "gen_ai.input.messages": SECRET,
             "custom_metadata": SECRET, "gen_ai.tool.definitions": SECRET}
    exporter = InMemorySpanExporter()
    provider = tracing._PrivateProvider(tracing.TraceConfig())
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    with provider.get_tracer("agentscope").start_as_current_span("chat", attributes=attrs):
        pass
    [span] = exporter.get_finished_spans()
    assert span.attributes["gen_ai.usage.input_tokens"] == 1024
    assert span.attributes["gen_ai.usage.output_tokens"] == 256
    assert span.attributes["invest.token_usage"] == "available"
    assert SECRET not in span.to_json()
    provider.shutdown()


def test_remote_config_does_not_initialize_telemetry(monkeypatch):
    monkeypatch.setenv("OBSERVABILITY_ENABLED", "true")
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "https://example.com/redirect")
    try:
        assert tracing.tracing_middlewares(new_run()) == []
    finally:
        tracing._setup.cache_clear()



def test_sdk_sends_clean_protobuf_in_batches(monkeypatch):
    """Real OTel HTTP exporter; check serialized wire data at a loopback sink."""
    import gzip
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from threading import Event, Thread
    from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest

    received = []
    enqueued = Event()

    class Sink(BaseHTTPRequestHandler):
        def do_POST(self):
            raw = self.rfile.read(int(self.headers["Content-Length"]))
            if self.headers.get("Content-Encoding") == "gzip":
                raw = gzip.decompress(raw)
            received.append((self.path, raw, dict(self.headers)))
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
        cfg = tracing.TraceConfig(url)
        monkeypatch.setenv("OTEL_EXPORTER_OTLP_HEADERS", "authorization=" + SECRET + ",x-secret=" + SECRET)
        monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:8")
        monkeypatch.setenv("NO_PROXY", "")
        monkeypatch.setenv("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT", "http://127.0.0.1:8/v1/traces")
        provider = tracing._PrivateProvider(cfg)
        try:
            provider.add_span_processor(tracing._make_processor(cfg))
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
            assert request[0] == "/v1/traces"
            assert SECRET not in str(request[2]) and "Authorization" not in request[2]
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

@pytest.mark.parametrize("url", [
    "http://192.168.0.2:4318", "http://localhost.evil.invalid:4318", "http://localhost:4318/other",
    "http://someone:secret@127.0.0.1:4318", "http://127.0.0.1:0", "http://[::1]:4318?key=1",
])
def test_only_loopback_base_url(url):
    with pytest.raises(ValueError):
        tracing._endpoint(tracing.TraceConfig(url))


@pytest.mark.asyncio
async def test_only_curated_question_labels_are_exported(captured):
    run = new_run()
    run.question = SECRET + "请分析最近行情及利润和年报"
    await execute(run, Script([None]))
    [root] = [s for s in captured.get_finished_spans() if s.parent is None]
    assert root.attributes["invest.question_label"] == "年报 / 利润 / 行情"
    assert SECRET not in root.to_json()


def test_credential_like_tool_names_and_interfaces_never_reach_queue():
    token = "sk-" + "4a" * 22
    exporter = InMemorySpanExporter()
    provider = tracing._PrivateProvider(tracing.TraceConfig(capture_tool_args=True))
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    tracer = provider.get_tracer("agentscope")
    for name in (token, "mcp__aktools__get_data"):
        with tracer.start_as_current_span(token, attributes={
            "gen_ai.operation.name": "execute_tool", "gen_ai.tool.name": name,
            "gen_ai.tool.call.arguments": json.dumps({"name": "sk_" + "4a" * 22}),
        }):
            pass
    assert len(exporter.get_finished_spans()) == 2
    assert all(token not in s.to_json() and token.replace("-", "_") not in s.to_json()
               for s in exporter.get_finished_spans())
    provider.shutdown()
