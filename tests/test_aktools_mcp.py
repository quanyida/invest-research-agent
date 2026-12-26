import json
from dataclasses import replace
from uuid import uuid4
from types import SimpleNamespace

import pytest
from agentscope.agent import Agent
from agentscope.credential import OpenAICredential
from agentscope.message import TextBlock, ToolCallBlock, ToolResultState
from agentscope.model import ChatResponse
from agentscope.model import OpenAIChatModel
from agentscope.tool import ToolChunk

from agent_service.tools.loader import ToolLoader
from agent_service.agents.agentscope_runtime import AgentScopeRunner
from agent_service.agents.run_context import build_run_context
from agent_service.agents.turn_delivery import TurnDeliveryMiddleware
from agent_service.infrastructure.events.persist import _tool_rows
from agent_service.tools.mcp import client

READ_TOOLS = ("search_interfaces", "describe_interface", "get_data")
TOOL_NAMES = {"mcp__aktools__" + name for name in READ_TOOLS}


def ctx_for(permissions=("read",), max_tools=8):
    return build_run_context(
        SimpleNamespace(run_type="chat"),
        SimpleNamespace(tool_allowed_permissions=permissions, tool_max_calls_per_run=max_tools),
    )


class Native:
    description = "Official description"
    input_schema = {
        "type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"],
    }

    def __init__(self, name, *, read=True, empty=False, error=False):
        self.name = "mcp__aktools__" + name
        self.is_read_only = read
        self.empty = empty
        self.error = error
        self.calls = []

    async def call(self, **kwargs):
        self.calls.append(kwargs)
        raw = {"name": kwargs["name"], "rows": [] if self.empty else [{"revenue": 100}]}
        return ToolChunk(
            content=[TextBlock(text=json.dumps(raw))],
            state=ToolResultState.ERROR if self.error else ToolResultState.RUNNING,
        )


@pytest.fixture
def set_server(monkeypatch):
    monkeypatch.setenv("AKTOOLS_MCP_URL", "http://127.0.0.1:8080/mcp")
    monkeypatch.delenv("AKTOOLS_MCP_TOKEN", raising=False)
    natives = [Native(name) for name in READ_TOOLS] + [Native("save_data", read=False)]

    class Client:
        def __init__(self, **options):
            assert options["enable_tools"] == list(READ_TOOLS)
            assert options["is_stateful"] is False

        async def list_tools(self):
            return natives

    monkeypatch.setattr(client, "MCPClient", Client)
    return natives


@pytest.mark.asyncio
async def test_default_and_permissions_do_not_contact_mcp(monkeypatch, set_server):
    monkeypatch.delenv("AKTOOLS_MCP_URL")
    assert await ToolLoader().mcp_tools(ctx_for()) == []
    monkeypatch.setenv("AKTOOLS_MCP_URL", "http://127.0.0.1:8080/mcp")
    assert await ToolLoader().mcp_tools(ctx_for(permissions=())) == []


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
    assert not {"get_financial_facts", "mcp__aktools__save_data"}.intersection(specs)
    assert "web_search" not in specs
    assert wire["messages"][0].get_text_content() == "BASE"


@pytest.mark.asyncio
async def test_official_calls_consume_budget_and_only_data_gets_evidence(set_server):
    ctx = ctx_for(max_tools=2)
    tools = {tool.name: tool for tool in await ToolLoader().mcp_tools(ctx)}
    search = tools["mcp__aktools__search_interfaces"]
    get = tools["mcp__aktools__get_data"]
    assert (await search.call(name="search")).state == ToolResultState.SUCCESS
    assert not ctx.collector.public_evidences()
    result = await get.call(name="report")
    assert "[E1-2]" in result.content[0].text
    assert ctx.collector.public_evidences()[0]["source_tool"] == get.name
    denied = await get.call(name="report")
    assert denied.state == ToolResultState.ERROR
    assert len(set_server[2].calls) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("error", [False, True])
async def test_empty_or_failed_data_does_not_get_citation(set_server, error):
    set_server[2].empty = not error
    set_server[2].error = error
    ctx = ctx_for()
    tools = await ToolLoader().mcp_tools(ctx)
    get = next(tool for tool in tools if tool.name.endswith("__get_data"))
    result = await get.call(name="report")
    assert result.state == (ToolResultState.ERROR if error else ToolResultState.SUCCESS)
    assert not ctx.collector.public_evidences()
    assert "[E1-" not in result.content[0].text


@pytest.mark.asyncio
async def test_unreachable_mcp_leaves_existing_tools(monkeypatch, set_server):
    class Broken:
        def __init__(self, **kwargs):
            pass

        async def list_tools(self):
            raise RuntimeError("Unavailable")

    monkeypatch.setattr(client, "MCPClient", Broken)
    assert await ToolLoader().mcp_tools(ctx_for()) == []


@pytest.mark.asyncio
async def test_aktools_audits_real_args_hashes_and_persistence(set_server):
    ctx = ctx_for()
    native = set_server[2]
    get = next(tool for tool in await ToolLoader().mcp_tools(ctx) if tool.name.endswith("__get_data"))
    a = {"name": "index_zh_daily_sina", "params": {"symbol": "sh000001"}, "offset": -2}
    b = {**a, "params": {"symbol": "sh000300"}}
    for args in (a, b, a):
        assert (await get.call(**args)).state == ToolResultState.SUCCESS
    native.error = True
    c = {**a, "params": {"symbol": "sz399001", "api_key": "not-for-the-audit"}}
    assert (await get.call(**c)).state == ToolResultState.ERROR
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
@pytest.mark.parametrize("partial", [False, True])
async def test_run_two_aktools_queries_keep_pairs_and_one_original_question(set_server, monkeypatch, partial):
    monkeypatch.setenv("WEB_SEARCH_ENABLED", "false")
    monkeypatch.setenv("MEMORY_SERVICE_URL", "")
    question = "Compare the two indexes"
    queries = [
        {"name": "index_zh_daily_sina", "params": {"symbol": symbol}}
        for symbol in ("sh000001", "sh000300")
    ]
    prompts = []
    native = set_server[2]
    original_call = native.call

    async def call_with_optional_failure(**kwargs):
        native.error = partial and kwargs.get("params", {}).get("symbol") == "sh000300"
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

    async def persist(*args, **kwargs):
        return False

    monkeypatch.setattr(runner, "_persist", persist)
    run = SimpleNamespace(question=question, conversation_id="c", message_id="m",
                          request_id="r", run_type="chat")
    chat = SimpleNamespace(scope_messages=lambda: [], history_source="api",
                           history_complete=True, history_pages=0, recent_turns=[])
    ctx = build_run_context(run, runner.settings)
    events = [event async for event in runner.stream(run, ctx=ctx, chat=chat)]
    assert len(prompts) == 3
    for i, messages in enumerate(prompts):
        assert sum(m.get_text_content() == question for m in messages) == 1
        for block_type in ("tool_call", "tool_result"):
            assert [b.id for m in messages for b in m.get_content_blocks(block_type)] == [
                f"q{n}" for n in range(i)
            ]
        assert all("<current-time>" in block.hint for m in messages for block in m.get_content_blocks("hint"))
    assert set_server[2].calls == queries
    assert [a["args"] for a in ctx.collector.audits()] == queries
    assert len(TurnDeliveryMiddleware(ctx).successful_queries()) == (1 if partial else 2)
    assert "[E1-1]" in events[-1][1]["answer"]
    steps = [data for name, data in events if name == "research_progress"]
    assert any(s["stage_status"] == "running" for step in steps for s in step["stages"])
    assert steps[-1]["task_status"] == "completed"
    assert steps[-1]["data_status"] == ("partial" if partial else "complete")
    assert steps[-1]["answer_status"] == "generated"
    collect = next(s for s in steps[-1]["stages"] if s["stage_id"] == "collect")
    assert collect["evidence_refs"] == (["E1-1"] if partial else ["E1-1", "E1-2"])
    assert [m["title"] for m in collect["missing_items"]] == (["沪深300日线"] if partial else [])
