import json
from types import SimpleNamespace

import pytest
from agentscope.agent import Agent
from agentscope.credential import OpenAICredential
from agentscope.message import TextBlock, ToolResultState
from agentscope.model import OpenAIChatModel
from agentscope.tool import ToolChunk

from agent_service.agents.agentscope_runtime import AgentScopeRunner
from agent_service.agents.run_context import build_run_context
from agent_service.agents.turn_delivery import TurnDeliveryMiddleware
from agent_service.skills import aktools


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
    natives = [Native(name) for name in aktools.READ_TOOLS] + [Native("save_data", read=False)]

    class Client:
        def __init__(self, **options):
            assert options["enable_tools"] == list(aktools.READ_TOOLS)
            assert options["is_stateful"] is False

        async def list_tools(self):
            return natives

    monkeypatch.setattr(aktools, "MCPClient", Client)
    return natives


@pytest.mark.asyncio
async def test_default_and_permissions_do_not_contact_mcp(monkeypatch, set_server):
    monkeypatch.delenv("AKTOOLS_MCP_URL")
    assert await aktools.functions(ctx_for()) == []
    monkeypatch.setenv("AKTOOLS_MCP_URL", "http://127.0.0.1:8080/mcp")
    assert await aktools.functions(ctx_for(permissions=())) == []


@pytest.mark.asyncio
async def test_model_receives_official_schema_without_skill_or_custom_tool(set_server, monkeypatch):
    monkeypatch.setenv('WEB_SEARCH_ENABLED', 'false')
    ctx = ctx_for()
    tools = await aktools.functions(ctx)
    ctx.allowed_tools.extend(tool.name for tool in tools)
    agent = Agent(
        name="probe", system_prompt="BASE",
        model=OpenAIChatModel(credential=OpenAICredential(api_key="test"), model="test"),
        toolkit=AgentScopeRunner._toolkit(None, ctx, tools),
    )
    wire = await agent._prepare_model_input()
    specs = {row["function"]["name"]: row["function"] for row in wire["tools"]}
    assert set(specs).intersection(aktools.TOOL_NAMES) == aktools.TOOL_NAMES
    assert specs["mcp__aktools__get_data"]["parameters"] == Native.input_schema
    assert not {"get_financial_facts", "mcp__aktools__save_data"}.intersection(specs)
    assert "web_search" not in specs
    assert wire["messages"][0].get_text_content() == "BASE"
    assert "mcp__aktools__search_interfaces" in TurnDeliveryMiddleware(ctx)._hint(wire["tools"], None)


@pytest.mark.asyncio
async def test_official_calls_consume_budget_and_only_data_gets_evidence(set_server):
    ctx = ctx_for(max_tools=2)
    tools = {tool.name: tool for tool in await aktools.functions(ctx)}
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
    tools = await aktools.functions(ctx)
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

    monkeypatch.setattr(aktools, "MCPClient", Broken)
    assert await aktools.functions(ctx_for()) == []
