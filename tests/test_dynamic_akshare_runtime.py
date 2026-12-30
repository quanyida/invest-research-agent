"""Native AgentScope regression for dynamic finance tools (stub MCP I/O, real loop)."""
import asyncio
import json
from types import SimpleNamespace
from uuid import uuid4

import pytest
from agentscope.agent import Agent
from agentscope.credential import OpenAICredential
from agentscope.mcp import MCPClient
from agentscope.message import TextBlock, ToolCallBlock, ToolResultState
from agentscope.model import ChatResponse, OpenAIChatModel
from agentscope.tool import MCPTool
from mcp.types import TextContent, Tool, ToolAnnotations

from agent_service.tools.loader import ToolLoader
from agent_service.tools.akshare.toolkit import FALLBACK_GROUP
from tests.test_investment_data_mcp import TOOL_PARAMETERS, ctx_for, envelope
from tests.test_otel_tracing import execute, new_run


class Script(OpenAIChatModel):
    def __init__(self, actions):
        super().__init__(credential=OpenAICredential(api_key="unused"), model="script", stream=False)
        self.actions = iter(actions)
        self.wire_names = []

    async def count_tokens(self, messages, tools=None):
        return 100

    async def __call__(self, messages, tools=None, **kwargs):
        self.wire_names.append({row["function"]["name"] for row in tools or []})
        action = next(self.actions)
        if action:
            name, args = action
            assert name in self.wire_names[-1]
            content = [call(name, args)]
        else:
            content = [TextBlock(text="completed")]
        return ChatResponse(content=content, is_last=True)


def call(name, args):
    return ToolCallBlock(id=uuid4().hex, name=name, input=json.dumps(args))


@pytest.fixture
def bridge(monkeypatch):
    pytest.importorskip("akshare")
    monkeypatch.setenv("INVESTMENT_DATA_MCP_ENABLED", "true")
    monkeypatch.setenv("INVESTMENT_DATA_DYNAMIC_TOOLS_ENABLED", "true")
    monkeypatch.setenv("INVESTMENT_DATA_MCP_URL", "http://127.0.0.1:8093/mcp")
    monkeypatch.setenv("AKTOOLS_MCP_ENABLED", "false")
    monkeypatch.setenv("WEB_SEARCH_ENABLED", "false")
    calls = []

    class Client:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def list_tools(self, **kwargs):
            return SimpleNamespace(tools=[
                Tool(name=name, description=name,
                     inputSchema={"type": "object", "properties": {prop: {} for prop in props}},
                     annotations=ToolAnnotations(readOnlyHint=True))
                for name, props in TOOL_PARAMETERS.items()
            ])

        async def call_tool(self, name, *, arguments, **kwargs):
            calls.append((name, arguments))
            if name == "read_document":
                payload = envelope(
                    {"type": "document_excerpt", "document_id": "doc_01", "next_position": 2,
                     "sections": [{"text": "第一页原文", "page": 1, "locator": "page:1"}]},
                    interface="read_document",
                    source={"title": "年报", "url": "https://example.com/report.pdf",
                            "file_sha256": "c" * 64, "file_version": 1},
                )
            else:
                payload = envelope({"type": "table", "columns": ["value"], "rows": [{"value": 42}]},
                                   interface=arguments["name"])
            return SimpleNamespace(content=[TextContent(type="text", text=json.dumps(payload))],
                                   structured_content=None, is_error=False)

    monkeypatch.setattr(MCPClient, "_create_sdk_client", lambda _: Client())
    return calls


async def make_agent(question=""):
    ctx = ctx_for()
    ctx.run.question = question
    toolkit = await ToolLoader().toolkit(ctx)
    return ctx, Agent(name="probe", system_prompt="probe", model=Script([]), toolkit=toolkit)


def group_of(agent, name):
    return next(group.name for group in agent.toolkit.tool_groups if any(t.name == name for t in group.tools))


async def active_wire(agent):
    wire = await agent._prepare_model_input()
    return {row["function"]["name"] for row in wire["tools"]}


async def invoke(agent, name, args):
    return [part async for part in agent.toolkit.call_tool(call(name, args), agent.state)][-1]


QUOTE = "stock_zh_a_hist_em"
FINANCE = "stock_profit_sheet_by_report_em"


@pytest.mark.asyncio
async def test_native_reply_loop_refreshes_wire_schemas_and_retains_initial(bridge):
    holder = "stock_zh_a_gdhs"
    model = Script([
        (FINANCE, {"symbol": "SH600519"}),
        ("discover_financial_tools", {"query": holder}),
        (holder, {"symbol": "20230930"}),
        None,
    ])
    run = new_run()
    run.question = f"贵州茅台 {FINANCE}，{QUOTE}"
    await execute(run, model)
    first, next_, expanded, last = model.wire_names
    assert {FINANCE, QUOTE} <= first and holder not in first
    assert first == next_ and first < expanded == last
    assert holder in expanded
    for name in ("get_data", "search_interfaces", "describe_interface"):
        assert all("mcp__investment_data__" + name not in row for row in model.wire_names)
    assert [args["name"] for name, args in bridge if name == "get_data"] == [FINANCE, holder]


@pytest.mark.asyncio
async def test_independent_run_rebuild_and_inactive_calls(bridge, monkeypatch):
    monkeypatch.setenv("INVESTMENT_DATA_TOOL_INITIAL_LIMIT", "1")
    (_, first), (_, second) = await asyncio.gather(make_agent(QUOTE), make_agent(FINANCE))
    assert first.toolkit is not second.toolkit
    assert {QUOTE, FINANCE}.intersection(await active_wire(first)) == {QUOTE}
    assert {QUOTE, FINANCE}.intersection(await active_wire(second)) == {FINANCE}
    assert (await invoke(first, FINANCE, {})).state == ToolResultState.ERROR
    assert not bridge
    await invoke(first, "discover_financial_tools", {"query": FINANCE})
    assert {QUOTE, FINANCE} <= await active_wire(first)
    assert QUOTE not in await active_wire(second)
    _, recreated = await make_agent(QUOTE)
    assert await active_wire(recreated) == await active_wire(second) - {FINANCE} | {QUOTE}


@pytest.mark.asyncio
@pytest.mark.parametrize("name, params", [
    (QUOTE, {}),
    (FINANCE, {"symbol": "SH600519"}),
    ("stock_cash_flow_sheet_by_report_em", {"symbol": "SH600519"}),
    ("stock_hk_indicator_eniu", {}),
    ("stock_fund_flow_main_em", {"symbol": "全部股票"}),
    ("stock_zh_a_gdhs", {"symbol": "20230930"}),
])
async def test_native_direct_execution_feeds_same_evidence_governance(bridge, name, params):
    ctx, agent = await make_agent(name)
    assert name in await active_wire(agent)
    result = await invoke(agent, name, params)
    assert result.state == ToolResultState.SUCCESS
    [(action, request)] = bridge
    assert action == "get_data" and request["name"] == name
    assert all(request["params"][key] == value for key, value in params.items())
    [record] = ctx.collector.records
    assert record.evidence and record.evidence["source_interface"] == name
    assert record.evidence["id"] in result.content[0].text and ctx.budget.tools_used == 1


@pytest.mark.asyncio
async def test_generic_query_requires_explicit_fallback_and_produces_native_evidence(bridge):
    ctx, agent = await make_agent(QUOTE)
    _, other_agent = await make_agent()
    generic = "mcp__investment_data__get_data"
    assert group_of(agent, generic) == FALLBACK_GROUP
    assert isinstance(await agent.toolkit.get_tool(generic), MCPTool)
    arguments = {"name": QUOTE, "params": {"symbol": "600519"}, "offset": 40}
    refused = await invoke(agent, generic, arguments)
    assert refused.state == ToolResultState.ERROR and not bridge
    assert (await invoke(agent, "reset_tools", {FALLBACK_GROUP: True})).state == ToolResultState.SUCCESS
    assert {QUOTE, generic} <= await active_wire(agent)
    assert generic not in await active_wire(other_agent)
    result = await invoke(agent, generic, arguments)
    assert result.state == ToolResultState.SUCCESS
    assert bridge == [("get_data", arguments)]
    [record] = ctx.collector.records
    assert record.evidence["source_interface"] == QUOTE
    await invoke(agent, "reset_tools", {})
    assert QUOTE in await active_wire(agent) and generic not in await active_wire(agent)


@pytest.mark.asyncio
async def test_document_read_remains_native_and_produces_evidence_without_reset(bridge):
    ctx, agent = await make_agent()
    read = "mcp__investment_data__read_document"
    assert isinstance(await agent.toolkit.get_tool(read), MCPTool)
    assert read in await active_wire(agent)
    result = await invoke(agent, read, {"document_id": "doc_01"})
    assert result.state == ToolResultState.SUCCESS
    assert bridge == [("read_document", {"document_id": "doc_01"})]
    [record] = ctx.collector.records
    assert record.evidence["id"] in result.content[0].text


@pytest.mark.asyncio
async def test_dynamic_flag_off_keeps_legacy_tools(bridge, monkeypatch):
    monkeypatch.delenv("INVESTMENT_DATA_DYNAMIC_TOOLS_ENABLED", raising=False)
    _, agent = await make_agent()
    wire = await active_wire(agent)
    assert "mcp__investment_data__get_data" in wire
    assert "mcp__investment_data__read_document" in wire
    assert "reset_tools" not in wire
    assert QUOTE not in wire and FINANCE not in wire


@pytest.mark.asyncio
async def test_search_cap_and_no_results_leave_tools_unchanged(bridge, monkeypatch):
    monkeypatch.setenv("INVESTMENT_DATA_TOOL_MAX_ACTIVE", "1")
    _, agent = await make_agent(QUOTE)
    previous = await active_wire(agent)
    assert agent.toolkit.financial_discovery.active == {QUOTE: "stock_quote"}
    await invoke(agent, "discover_financial_tools", {"query": FINANCE})
    assert await active_wire(agent) == previous
    _, empty = await make_agent("zzzzxzxyy")
    assert not empty.toolkit.financial_discovery.active
    assert bridge == []


@pytest.mark.asyncio
async def test_optional_dependency_unavailable_preserves_legacy_mcp(bridge, monkeypatch):
    from agent_service.tools.akshare import toolkit
    def missing():
        raise ModuleNotFoundError("akshare")
    monkeypatch.setattr(toolkit, "official_registry", missing)
    _, agent = await make_agent(QUOTE)
    assert "mcp__investment_data__get_data" in await active_wire(agent)
    assert "discover_financial_tools" not in await active_wire(agent)


async def _independent_worker(name, result_path):
    from pathlib import Path
    with pytest.MonkeyPatch.context() as monkeypatch:
        bridge.__wrapped__(monkeypatch)
        monkeypatch.setenv("INVESTMENT_DATA_TOOL_INITIAL_LIMIT", "1")
        _, agent = await make_agent(name)
        Path(result_path).write_text(json.dumps(sorted(await active_wire(agent))), encoding="utf8")


def test_native_tools_reconstructed_in_separate_worker_processes(tmp_path):
    import os
    from pathlib import Path
    import subprocess
    import sys

    root = Path(__file__).resolve().parents[1]
    code = "import asyncio,sys; from tests.test_dynamic_akshare_runtime import _independent_worker; asyncio.run(_independent_worker(*sys.argv[1:]))"
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    env["PYTHONPATH"] = os.pathsep.join((str(root), str(root / "services/agent-service"), env.get("PYTHONPATH", "")))
    children = []
    try:
        for name in (QUOTE, FINANCE):
            path = tmp_path / f"{name}.json"
            proc = subprocess.Popen([sys.executable, "-c", code, name, str(path)],
                                    cwd=root, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            children.append((proc, name, path))
        for proc, name, path in children:
            stdout, stderr = proc.communicate(timeout=85)
            assert proc.returncode == 0, (stdout, stderr)
            assert {QUOTE, FINANCE}.intersection(json.loads(path.read_text(encoding="utf8"))) == {name}
    finally:
        for proc, _, _ in children:
            if proc.poll() is None:
                proc.kill()
            proc.wait(timeout=10)


@pytest.mark.asyncio
async def test_preactivation_guidance_and_covered_then_missing(bridge):
    from agent_service.agents.context import build_agent_system_prompt

    ctx, agent = await make_agent(QUOTE)
    discovery = agent.toolkit.financial_discovery
    assert "不是固定前置步骤" in build_agent_system_prompt(ctx)
    assert discovery.events[0]["phase"] == "initial"
    assert QUOTE in discovery.events[0]["added"]
    await invoke(agent, QUOTE, {})
    await invoke(agent, "discover_financial_tools", {"query": QUOTE})
    duplicate = discovery.events[-1]
    assert duplicate["duplicate_count"] >= 1
    assert duplicate["prior_financial_calls"] == 1
    assert duplicate["added"] == []
    before = await active_wire(agent)
    await invoke(agent, "discover_financial_tools", {"query": FINANCE})
    assert before < await active_wire(agent)
    assert FINANCE in discovery.events[-1]["added"]
    assert discovery.events[-1]["trigger_context"] == "after_financial_call"


@pytest.mark.asyncio
async def test_empty_initial_allows_extension_and_private_query_not_recorded(bridge):
    ctx, agent = await make_agent("zzzzxzxyy")
    discovery = agent.toolkit.financial_discovery
    assert discovery.events[0]["status"] == "no_new_tools"
    assert not discovery.events[0]["added"]
    await invoke(agent, "discover_financial_tools", {"query": FINANCE})
    assert FINANCE in await active_wire(agent)
    assert discovery.events[-1]["prior_financial_calls"] == 0
    secret = "PRIVATE_SENTINEL_xyz"
    await invoke(agent, "discover_financial_tools", {"query": secret})
    assert secret not in json.dumps(discovery.events)
    assert discovery.events[-1]["query_length"] == len(secret)


def test_discovery_guidance_only_when_tool_available():
    from agent_service.agents.context import build_agent_system_prompt
    from agent_service.agents.profiles import get_profile
    for profile in ("chat", "research"):
        ctx = SimpleNamespace(profile=get_profile(profile), allowed_tools=[])
        assert "discover_financial_tools" not in build_agent_system_prompt(ctx)
        ctx.allowed_tools.append("discover_financial_tools")
        assert "不是固定前置步骤" in build_agent_system_prompt(ctx)
