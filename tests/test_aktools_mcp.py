from tests.test_investment_data_mcp import platform as investment_platform
import asyncio
import json
from dataclasses import replace
from uuid import uuid4
from types import SimpleNamespace

import pytest
from agentscope.agent import Agent
from agentscope.credential import OpenAICredential
from agentscope.message import TextBlock, ToolCallBlock, ToolResultState
from agentscope.mcp import MCPClient
from agentscope.model import ChatResponse
from agentscope.model import OpenAIChatModel
from agentscope.tool import MCPTool, ToolResponse
from mcp.types import TextContent, Tool, ToolAnnotations

from agent_service.tools.loader import ToolLoader
from agent_service.agents.agentscope_runtime import AgentScopeRunner
from agent_service.agents.run_context import build_run_context
from agent_service.agents.turn_delivery import TurnDeliveryMiddleware
from agent_service.infrastructure.events.persist import _tool_rows

READ_TOOLS = ("search_interfaces", "describe_interface", "get_data")
TOOL_NAMES = {"mcp__aktools__" + name for name in READ_TOOLS}


def ctx_for(permissions=("read",), max_tools=8):
    return build_run_context(
        SimpleNamespace(run_type="chat"),
        SimpleNamespace(tool_allowed_permissions=permissions, tool_max_calls_per_run=max_tools),
    )


class Native:
    input_schema = {
        "type": "object", "properties": {"name": {"type": "string"}, "max_rows": {"type": "integer"}},
        "required": ["name"], "additionalProperties": True,
    }

    def __init__(self, name, *, read=True):
        self.name = name
        self.read = read
        self.empty = self.error = False
        self.delay = 0
        self.extra = ""
        self.calls = []

    async def call(self, **kwargs):
        self.calls.append(kwargs)
        if self.delay:
            await asyncio.sleep(self.delay)
        raw = {"name": kwargs["name"], "rows": [] if self.empty else [
            {"revenue": 100, "extra": self.extra},
        ]}
        return SimpleNamespace(
            content=[TextContent(type="text", text=json.dumps(raw))],
            structured_content=None, is_error=self.error,
        )


@pytest.fixture
def set_server(monkeypatch):
    monkeypatch.setenv("AKTOOLS_MCP_URL", "http://127.0.0.1:8080/mcp")
    monkeypatch.setenv("AKTOOLS_MCP_ENABLED", "true")
    monkeypatch.delenv("AKTOOLS_MCP_TOKEN", raising=False)
    natives = [Native(name) for name in READ_TOOLS] + [Native("save_data")]
    by_name = {tool.name: tool for tool in natives}

    class Client:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

        async def list_tools(self, **kwargs):
            return SimpleNamespace(tools=[
                Tool(name=t.name, description="Official description", inputSchema=t.input_schema,
                     annotations=ToolAnnotations(readOnlyHint=t.read))
                for t in natives
            ])

        async def call_tool(self, name, *, arguments, **kwargs):
            return await by_name[name].call(**arguments)

    def sdk(mcp):
        assert mcp.enable_tools == list(READ_TOOLS)
        assert mcp.is_stateful is False
        return Client()

    monkeypatch.setattr(MCPClient, "_create_sdk_client", sdk)
    return natives


async def agent_for(ctx):
    return Agent(
        name="probe", system_prompt="BASE",
        model=OpenAIChatModel(credential=OpenAICredential(api_key="test"), model="test"),
        toolkit=await ToolLoader().toolkit(ctx),
    )


async def call_mcp(agent, name, /, **args):
    tool = "mcp__aktools__" + name
    request = ToolCallBlock(id=uuid4().hex, name=tool, input=json.dumps(args))
    responses = [part async for part in agent.toolkit.call_tool(request, agent.state)]
    result = responses[-1]
    assert isinstance(result, ToolResponse)
    return result


@pytest.mark.asyncio
async def test_default_and_permissions_do_not_contact_mcp(monkeypatch, set_server):
    def unexpected(*args):
        pytest.fail("MCP discovery should not run")
    monkeypatch.setattr(MCPClient, "_create_sdk_client", unexpected)
    monkeypatch.delenv("AKTOOLS_MCP_URL")
    toolkit = await ToolLoader().toolkit(ctx_for())
    assert TOOL_NAMES.isdisjoint({row["function"]["name"] for row in await toolkit.get_tool_schemas()})
    monkeypatch.setenv("AKTOOLS_MCP_URL", "http://127.0.0.1:8080/mcp")
    toolkit = await ToolLoader().toolkit(ctx_for(permissions=()))
    assert TOOL_NAMES.isdisjoint({row["function"]["name"] for row in await toolkit.get_tool_schemas()})


@pytest.mark.asyncio
async def test_model_receives_official_schema_without_skill_or_custom_tool(set_server, monkeypatch):
    monkeypatch.setenv('WEB_SEARCH_ENABLED', 'false')
    ctx = ctx_for()
    agent = Agent(
        name="probe", system_prompt="BASE",
        model=OpenAIChatModel(credential=OpenAICredential(api_key="test"), model="test"),
        toolkit=await ToolLoader().toolkit(ctx),
    )
    wire = await agent._prepare_model_input()
    specs = {row["function"]["name"]: row["function"] for row in wire["tools"]}
    assert set(specs).intersection(TOOL_NAMES) == TOOL_NAMES
    assert specs["mcp__aktools__get_data"]["parameters"] == Native.input_schema
    assert isinstance(await agent.toolkit.get_tool("mcp__aktools__get_data"), MCPTool)
    assert not {"get_financial_facts", "mcp__aktools__save_data"}.intersection(specs)
    assert "web_search" not in specs
    assert wire["messages"][0].get_text_content() == "BASE"


@pytest.mark.asyncio
async def test_official_calls_consume_budget_and_only_data_gets_evidence(set_server):
    ctx = ctx_for(max_tools=3)
    agent = await agent_for(ctx)
    assert (await call_mcp(agent, "search_interfaces", name="search")).state == ToolResultState.SUCCESS
    assert (await call_mcp(agent, "describe_interface", name="report")).state == ToolResultState.SUCCESS
    assert not ctx.collector.public_evidences()
    result = await call_mcp(agent, "get_data", name="report")
    assert "[E1-3]" in result.content[0].text
    assert ctx.collector.public_evidences()[0]["source_tool"] == "mcp__aktools__get_data"
    denied = await call_mcp(agent, "get_data", name="report")
    assert denied.state == ToolResultState.ERROR
    assert len(set_server[2].calls) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("error", [False, True])
async def test_empty_or_failed_data_does_not_get_citation(set_server, error):
    set_server[2].empty = not error
    set_server[2].error = error
    ctx = ctx_for()
    result = await call_mcp(await agent_for(ctx), "get_data", name="report")
    assert result.state == (ToolResultState.ERROR if error else ToolResultState.SUCCESS)
    assert not ctx.collector.public_evidences()
    assert "[E1-" not in result.content[0].text


@pytest.mark.asyncio
async def test_unreachable_mcp_leaves_existing_tools(monkeypatch, set_server):
    def broken(*args):
        raise RuntimeError("Unavailable")

    monkeypatch.setattr(MCPClient, "_create_sdk_client", broken)
    toolkit = await ToolLoader().toolkit(ctx_for())
    schemas = await toolkit.get_tool_schemas()
    assert TOOL_NAMES.isdisjoint({row["function"]["name"] for row in schemas})


@pytest.mark.asyncio
async def test_sdk_and_audit_receive_same_repaired_typed_arguments(set_server):
    ctx = ctx_for()
    agent = await agent_for(ctx)
    result = await call_mcp(agent, "get_data", name="report", max_rows="2")
    assert result.state == ToolResultState.SUCCESS
    sent = {"name": "report", "max_rows": 2}
    assert set_server[2].calls == [sent]
    assert ctx.collector.audits()[-1]["args"] == sent


@pytest.mark.asyncio
async def test_token_only_reaches_native_http_config(monkeypatch, set_server):
    token = "fixture-mcp-token"
    monkeypatch.setenv("AKTOOLS_MCP_TOKEN", token)
    ctx = ctx_for()
    agent = await agent_for(ctx)
    tool = await agent.toolkit.get_tool("mcp__aktools__get_data")
    assert tool._client_gen.__self__.mcp_config.headers == {"Authorization": "Bearer " + token}
    result = await call_mcp(agent, "get_data", name="report")
    assert result.state == ToolResultState.SUCCESS
    assert token not in repr(ctx.collector.audits())
    assert token not in repr(await agent.toolkit.get_tool_schemas())
    assert token not in result.content[0].text
    assert set_server[2].calls == [{"name": "report"}]


@pytest.mark.asyncio
async def test_transport_exception_is_sanitized_and_audited(monkeypatch, set_server):
    async def broken(**kwargs):
        raise RuntimeError("detail-from-upstream-that-must-not-leak")

    monkeypatch.setattr(set_server[2], "call", broken)
    ctx = ctx_for()
    result = await call_mcp(await agent_for(ctx), "get_data", name="report")
    assert result.state == ToolResultState.ERROR
    assert "AKTOOLS_MCP_ERROR" in result.content[0].text
    assert "detail-from-upstream-that-must-not-leak" not in result.content[0].text
    assert ctx.collector.audits()[-1]["args"] == {"name": "report"}
    assert not ctx.collector.public_evidences()


@pytest.mark.asyncio
async def test_registry_rejects_non_readonly_even_if_allowlisted(set_server):
    set_server[1].read = False
    toolkit = await ToolLoader().toolkit(ctx_for())
    schemas = {row["function"]["name"] for row in await toolkit.get_tool_schemas()}
    assert "mcp__aktools__describe_interface" not in schemas
    assert "mcp__aktools__search_interfaces" in schemas


@pytest.mark.asyncio
async def test_native_mcp_timeout_and_result_limit(set_server):
    ctx = ctx_for()
    ctx.settings.tool_timeout_seconds = 0.02
    ctx.settings.tool_result_limit = 180
    agent = await agent_for(ctx)
    set_server[2].delay = 0.4
    denied = await call_mcp(agent, "get_data", name="report")
    assert denied.state == ToolResultState.ERROR
    assert ctx.collector.audits()[-1]["error_code"] == "TOOL_TIMEOUT"
    set_server[2].delay = 0
    set_server[2].extra = "x" * 3000
    result = await call_mcp(agent, "get_data", name="report")
    assert result.state == ToolResultState.SUCCESS
    assert len(result.content[0].text) <= 180


@pytest.mark.asyncio
async def test_two_run_toolkits_use_independent_stateless_clients(set_server):
    a, b = ctx_for(), ctx_for()
    first, second = await agent_for(a), await agent_for(b)
    name = "mcp__aktools__get_data"
    tool_a = await first.toolkit.get_tool(name)
    tool_b = await second.toolkit.get_tool(name)
    assert isinstance(tool_a, MCPTool) and isinstance(tool_b, MCPTool)
    assert tool_a is not tool_b
    assert tool_a._client_gen.__self__ is not tool_b._client_gen.__self__
    assert tool_a._session is None and tool_b._session is None
    assert (await call_mcp(first, "get_data", name="first")).state == ToolResultState.SUCCESS
    assert (await call_mcp(second, "get_data", name="second")).state == ToolResultState.SUCCESS
    assert [r["args"]["name"] for r in a.collector.audits()] == ["first"]
    assert [r["args"]["name"] for r in b.collector.audits()] == ["second"]


@pytest.mark.asyncio
async def test_aktools_audits_real_args_hashes_and_persistence(set_server):
    ctx = ctx_for()
    native = set_server[2]
    agent = await agent_for(ctx)
    a = {"name": "index_zh_daily_sina", "params": {"symbol": "sh000001"}, "offset": -2}
    b = {**a, "params": {"symbol": "sh000300"}}
    for args in (a, b, a):
        assert (await call_mcp(agent, "get_data", **args)).state == ToolResultState.SUCCESS
    native.error = True
    c = {**a, "params": {"symbol": "sz399001", "api_key": "not-for-the-audit"}}
    assert (await call_mcp(agent, "get_data", **c)).state == ToolResultState.ERROR
    assert native.calls == [a, b, a, c]
    audits = ctx.collector.audits()
    assert [x["args"] for x in audits] == [
        a, b, a, {**c, "params": {"symbol": "sz399001", "api_key": "[REDACTED]"}},
    ]
    assert audits[0]["args_hash"] == audits[2]["args_hash"] != audits[1]["args_hash"]
    assert len(TurnDeliveryMiddleware(ctx).successful_queries()) == 2
    for audit in audits:
        rows = _tool_rows(*(uuid4() for _ in range(5)), audit)
        assert all(row.args == audit["args"] and row.args_hash == audit["args_hash"] for row in rows)
    assert audits[-1]["error_code"] == "AKTOOLS_UPSTREAM_ERROR"
    assert "not-for-the-audit" not in repr(audits)


@pytest.mark.asyncio
@pytest.mark.parametrize("outcome", ["complete", "upstream_error", "invalid_args"])
async def test_run_two_aktools_queries_keep_pairs_and_one_original_question(set_server, monkeypatch, outcome):
    partial = outcome != "complete"
    monkeypatch.setenv("WEB_SEARCH_ENABLED", "false")
    monkeypatch.setenv("MEMORY_SERVICE_URL", "")
    question = "Compare the two indexes"
    queries = [
        {"name": "index_zh_daily_sina", "params": {"symbol": symbol}}
        for symbol in ("sh000001", "sh000300")
    ]
    if outcome == "invalid_args":
        queries[1].pop("name")
    prompts = []
    native = set_server[2]
    original_call = native.call

    async def call_with_optional_failure(**kwargs):
        native.error = outcome == "upstream_error" and kwargs.get("params", {}).get("symbol") == "sh000300"
        return await original_call(**kwargs)

    monkeypatch.setattr(native, "call", call_with_optional_failure)

    class ScriptedModel:
        model = "test"
        stream = False
        context_size = 100_000
        formatter = SimpleNamespace(supported_input_media_types=set())

        async def count_tokens(self, messages, tools=None):
            return 100

        async def __call__(self, messages, **kwargs):
            prompts.append([m.model_copy(deep=True) for m in messages])
            i = len(prompts) - 1
            if i < len(queries):
                return ChatResponse(content=[ToolCallBlock(
                    id=f"q{i}", name="mcp__aktools__get_data", input=json.dumps(queries[i]),
                )], is_last=True)
            return ChatResponse(content=[TextBlock(
                text=("The first index returned data [E1-1]; the second is unavailable." if partial
                      else "Both index queries returned data [E1-1][E1-2]."),
            )], is_last=True)

    runner = AgentScopeRunner()
    runner.settings = replace(runner.settings, memory_service_url="", user_profile_enabled=False)
    monkeypatch.setattr(runner, "_model", ScriptedModel)

    delivered = []

    async def persist(result):
        delivered.append(result)
        return False

    run = SimpleNamespace(question=question, conversation_id="c", message_id="m",
                          request_id="r", run_id="test-run", run_type="chat")
    chat = SimpleNamespace(scope_messages=lambda: [], history_source="api",
                           history_complete=True, history_pages=0, recent_turns=[])
    ctx = build_run_context(run, runner.settings)
    events = [event async for event in runner.stream(run, ctx=ctx, chat=chat, deliver_result=persist)]
    assert len(prompts) == 3
    for i, messages in enumerate(prompts):
        assert sum(m.get_text_content() == question for m in messages) == 1
        for block_type in ("tool_call", "tool_result"):
            assert [b.id for m in messages for b in m.get_content_blocks(block_type)] == [
                f"q{n}" for n in range(i)
            ]
        assert all("<current-time>" in block.hint for m in messages for block in m.get_content_blocks("hint"))
    assert set_server[2].calls == (queries[:1] if outcome == "invalid_args" else queries)
    if outcome == "invalid_args":
        assert ctx.collector.audits()[-1]["error_code"] == "INVALID_ARGUMENTS"
    assert [a["args"] for a in ctx.collector.audits()] == queries
    assert len(TurnDeliveryMiddleware(ctx).successful_queries()) == (1 if partial else 2)
    assert "[E1-1]" in events[-1][1]["answer"]
    [run_result] = delivered
    assert run_result.answer == events[-1][1]["answer"]
    expected_ids = ["E1-1"] if partial else ["E1-1", "E1-2"]
    assert [item["id"] for item in run_result.evidences] == expected_ids
    verify = run_result.meta["verify"]
    assert verify["cited_evidence_ids"] == expected_ids
    assert "claims" not in verify and "claim_checks" not in verify
    assert verify["calculation_checks"] == []
    steps = [data for name, data in events if name == "research_progress"]
    assert any(s["stage_status"] == "running" for step in steps for s in step["stages"])
    assert steps[-1]["task_status"] == "completed"
    assert steps[-1]["data_status"] == ("partial" if partial else "complete")
    assert steps[-1]["answer_status"] == "generated"
    collect = next(s for s in steps[-1]["stages"] if s["stage_id"] == "collect")
    assert collect["evidence_refs"] == (["E1-1"] if partial else ["E1-1", "E1-2"])
    missing = [m["title"] for m in collect["missing_items"]]
    assert len(missing) == int(partial)
    if outcome == "upstream_error":
        assert missing == ["沪深300日线"]


@pytest.mark.asyncio
async def test_ordinary_evidence_citation_does_not_run_fact_checker(set_server, monkeypatch):
    # Selected date/close fields from a two-row official AKTools response
    # captured locally on 2026-12-28. No upstream or model network at test time.
    data = {"name": "index_zh_daily_sina", "rows": [
        {"date": "2026-12-24T00:00:00.000", "close": 3583.724},
        {"date": "2026-12-25T00:00:00.000", "close": 3557.737},
    ]}

    async def official_fixture(**_):
        return SimpleNamespace(content=[TextContent(type="text", text=json.dumps(data))],
                               structured_content=None, is_error=False)

    monkeypatch.setattr(set_server[2], "call", official_fixture)
    monkeypatch.setenv("WEB_SEARCH_ENABLED", "false")
    answer = "上证指数2026-12-25收盘点位为3557.737点[E1-1]。上证指数2025-12-25收盘点位为3557.737点[E1-1]。"

    class ScriptedModel:
        model = "test"
        stream = False
        context_size = 100_000
        formatter = SimpleNamespace(supported_input_media_types=set())
        calls = 0

        async def count_tokens(self, messages, tools=None):
            return 100

        async def __call__(self, messages, **kwargs):
            self.calls += 1
            if self.calls == 1:
                return ChatResponse(content=[ToolCallBlock(
                    id="price", name="mcp__aktools__get_data",
                    input=json.dumps({"name": data["name"], "params": {"symbol": "sh000001"}}),
                )], is_last=True)
            return ChatResponse(content=[TextBlock(text=answer)], is_last=True)

    runner = AgentScopeRunner()
    runner.settings = replace(runner.settings, memory_service_url="", user_profile_enabled=False)
    monkeypatch.setattr(runner, "_model", ScriptedModel)
    delivered = []

    async def persist(result):
        delivered.append(result)
        return False

    run = SimpleNamespace(question="帮我核对上证指数收盘点位", conversation_id="c", message_id="m",
                          request_id="r", run_id="claim-check", run_type="chat")
    chat = SimpleNamespace(scope_messages=lambda: [], history_source="api",
                           history_complete=True, history_pages=0, recent_turns=[])
    ctx = build_run_context(run, runner.settings)
    events = [event async for event in runner.stream(run, ctx=ctx, chat=chat, deliver_result=persist)]
    [result] = delivered
    assert result.answer == events[-1][1]["answer"] == answer
    assert result.evidences[0]["id"] == "E1-1" and "facts" not in result.evidences[0]
    verify = result.meta["verify"]
    assert "claims" not in verify and "claim_checks" not in verify
    assert verify["cited_evidence_ids"] == ["E1-1"] and verify["calculation_checks"] == []
    assert verify["answer_quality"] == "normal"
    sse = next(data for name, data in events if name == "verify")
    assert sse["calculation_checks"] == verify["calculation_checks"]



@pytest.mark.asyncio
@pytest.mark.parametrize("committed", [False, True])
@pytest.mark.parametrize(("reported", "expected_status"), [("50","recomputed"),("49","mismatch")])
async def test_run_can_calculate_from_mcp_evidence_then_replay(investment_platform, monkeypatch, committed, reported, expected_status):
    from tests.test_investment_data_mcp import business_payload, envelope
    _, payloads = investment_platform
    monkeypatch.setenv("INVESTMENT_DATA_MCP_ENABLED", "true")
    monkeypatch.setenv("INVESTMENT_DATA_NATIVE_MCP_ENABLED", "true")
    monkeypatch.setenv("WEB_SEARCH_ENABLED", "false")
    params={"symbol":"600519","statement":"income"}
    data=[{"code":"600519","name":"贵州茅台","period":"2023年","profit":20},
          {"code":"600519","name":"贵州茅台","period":"2024年","profit":30}]
    part=envelope({"type":"table","columns":list(data[0]),"rows":data},interface="stock_fixture")
    part["meta"]["numeric_schema"]={"version":1,"entity_field":"name","entity_id_field":"code",
        "period_field":"period","scope":{"market":"A","basis":"annual","report_scope":"as_reported"},
        "fields":{"profit":{"metric":"归母净利润","unit":"元","kind":"source_value"}}}
    payloads["get_financial_statements"]=business_payload("get_financial_statements",params,part)
    final = f"贵州茅台2024年归母净利润同比变动为{reported}%[E1-2]。"

    class Scripted:
        model = "test"
        stream = False
        context_size = 100_000
        formatter = SimpleNamespace(supported_input_media_types=set())
        calls = 0

        async def count_tokens(self, messages, tools=None):
            return 100

        async def __call__(self, messages, **kwargs):
            self.calls += 1
            if self.calls == 1:
                name, args = "mcp__investment_data__get_financial_statements", {"request":{"view":"company_history",**params}}
            elif self.calls == 2:
                name, args = "calculate_evidence", {"operation": "percentage_change", "inputs": [
                    {"evidence_id": "E1-1", "field_path":"data.rows.profit","row_index":1},
                    {"evidence_id": "E1-1", "field_path":"data.rows.profit","row_index":0},
                ]}
            else:
                return ChatResponse(content=[TextBlock(text=final)], is_last=True)
            return ChatResponse(content=[ToolCallBlock(
                id=f"step{self.calls}", name=name, input=json.dumps(args),
            )], is_last=True)

    runner = AgentScopeRunner()
    runner.settings = replace(runner.settings, memory_service_url="", user_profile_enabled=False)
    monkeypatch.setattr(runner, "_model", Scripted)
    delivered = []

    async def persist(result):
        delivered.append(result)
        return committed

    run = SimpleNamespace(question="核对上证指数两天的差额", conversation_id="c", message_id="m",
                          request_id="r", run_id=uuid4(), run_type="chat")
    chat = SimpleNamespace(scope_messages=lambda: [], history_source="api",
                           history_complete=True, history_pages=0, recent_turns=[])
    ctx = build_run_context(run, runner.settings)
    receipt_events = []
    verify_events = []
    async for name, payload in runner.stream(run, ctx=ctx, chat=chat, deliver_result=persist):
        if name == "verify":
            verify_events.append(payload)
        if name == "evidence" and payload["evidence"].get("evidence_type") == "calculation_receipt":
            assert delivered and committed
            receipt_events.append(payload["evidence"])
    [result] = delivered
    verify = result.meta["verify"]
    assert "claims" not in verify and "claim_checks" not in verify
    [check] = verify["calculation_checks"]
    assert check["status"] == expected_status and check["evidence_id"] == "E1-2"
    assert check["receipt_verified"] is True
    assert verify["answer_quality"] == ("normal" if expected_status == "recomputed" else "unverified")
    assert verify["passed"] is (expected_status == "recomputed")
    assert verify_events[-1]["calculation_checks"] == verify["calculation_checks"]
    assert result.answer == final and len(receipt_events) == int(committed)
    receipt = result.evidences[1]["calculation_receipt"]
    assert receipt["input_evidence_ids"] == ["E1-1"] and receipt["output"] == "50"
