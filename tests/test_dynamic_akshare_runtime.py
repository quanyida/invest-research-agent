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


async def make_agent():
    ctx = ctx_for()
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
async def test_native_reply_loop_refreshes_wire_schemas_and_retains_both_groups(bridge):
    _, agent = await make_agent()
    quote, finance = group_of(agent, QUOTE), group_of(agent, FINANCE)
    assert quote != finance
    model = Script([
        ("reset_tools", {finance: True}),
        (FINANCE, {"symbol": "SH600519"}),
        ("reset_tools", {finance: True, quote: True}),
        (QUOTE, {}),
        None,
    ])
    run = new_run()
    run.question = "你好"
    await execute(run, model)
    before, only_fin, after_fin, both, after_quote = model.wire_names
    assert "reset_tools" in before and QUOTE not in before and FINANCE not in before
    assert FINANCE in only_fin and QUOTE not in only_fin
    assert only_fin == after_fin and both == after_quote
    assert {QUOTE, FINANCE} <= both
    assert all("mcp__investment_data__get_data" not in wire for wire in model.wire_names)
    assert {
        "mcp__investment_data__search_interfaces",
        "mcp__investment_data__describe_interface",
        "mcp__investment_data__search_research_reports",
        "mcp__investment_data__search_disclosures",
        "mcp__investment_data__download_document",
        "mcp__investment_data__grep_document",
        "mcp__investment_data__read_document",
    } <= before
    assert [arguments["name"] for name, arguments in bridge if name == "get_data"] == [FINANCE, QUOTE]


@pytest.mark.asyncio
async def test_preactivation_on_first_native_model_request(bridge):
    model = Script([(QUOTE, {}), None])
    run = new_run()
    run.question = "请查一下贵州茅台的历史行情和股价走势"
    await execute(run, model)
    assert QUOTE in model.wire_names[0] and FINANCE not in model.wire_names[0]
    assert [args["name"] for _, args in bridge] == [QUOTE]


@pytest.mark.asyncio
async def test_inactive_calls_blocked_and_reset_isolation_same_worker(bridge):
    (_, first), (_, second) = await asyncio.gather(make_agent(), make_agent())
    assert first.toolkit is not second.toolkit
    assert first.state.tool_context.activated_groups is not second.state.tool_context.activated_groups
    quote, finance = group_of(first, QUOTE), group_of(first, FINANCE)
    result = await invoke(first, QUOTE, {})
    assert result.state == ToolResultState.ERROR
    assert "ToolGroupInactiveError" in result.content[0].text
    assert bridge == []

    left, right = await asyncio.gather(
        invoke(first, "reset_tools", {quote: True}), invoke(second, "reset_tools", {finance: True})
    )
    assert left.state == right.state == ToolResultState.SUCCESS
    assert QUOTE in await active_wire(first) and FINANCE not in await active_wire(first)
    assert FINANCE in await active_wire(second) and QUOTE not in await active_wire(second)
    assert (await invoke(first, "reset_tools", {finance: True})).state == ToolResultState.SUCCESS
    assert QUOTE not in await active_wire(first)
    await invoke(first, "reset_tools", {})
    assert FINANCE not in await active_wire(first) and FINANCE in await active_wire(second)
    _, recreated = await make_agent()
    assert QUOTE not in await active_wire(recreated) and FINANCE not in await active_wire(recreated)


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
    ctx, agent = await make_agent()
    assert (await invoke(agent, "reset_tools", {group_of(agent, name): True})).state == ToolResultState.SUCCESS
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
    ctx, agent = await make_agent()
    _, other_agent = await make_agent()
    generic = "mcp__investment_data__get_data"
    quote = group_of(agent, QUOTE)
    assert group_of(agent, generic) == FALLBACK_GROUP
    assert isinstance(await agent.toolkit.get_tool(generic), MCPTool)
    arguments = {"name": QUOTE, "params": {"symbol": "600519"}, "offset": 40}
    refused = await invoke(agent, generic, arguments)
    assert refused.state == ToolResultState.ERROR
    assert "ToolGroupInactiveError" in refused.content[0].text and not bridge

    assert (await invoke(agent, "reset_tools", {quote: True})).state == ToolResultState.SUCCESS
    assert QUOTE in await active_wire(agent) and generic not in await active_wire(agent)
    activated = await invoke(agent, "reset_tools", {quote: True, FALLBACK_GROUP: True})
    assert activated.state == ToolResultState.SUCCESS
    assert {QUOTE, generic} <= await active_wire(agent)
    assert generic not in await active_wire(other_agent)
    result = await invoke(agent, generic, arguments)
    assert result.state == ToolResultState.SUCCESS
    assert bridge == [("get_data", arguments)]
    [record] = ctx.collector.records
    assert record.evidence and record.evidence["source_interface"] == QUOTE
    assert record.evidence["id"] in result.content[0].text
    assert (await invoke(agent, "reset_tools", {quote: True})).state == ToolResultState.SUCCESS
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
async def test_rejected_oversized_native_reset_keeps_prior_state(bridge):
    _, agent = await make_agent()
    quote = group_of(agent, QUOTE)
    assert (await invoke(agent, "reset_tools", {quote: True})).state == ToolResultState.SUCCESS
    previous = await active_wire(agent)
    requested = {group.name: True for group in agent.toolkit.tool_groups if group.name != "basic"}
    result = await invoke(agent, "reset_tools", requested)
    assert result.state == ToolResultState.ERROR
    assert agent.state.tool_context.activated_groups == [quote]
    assert await active_wire(agent) == previous
    assert bridge == []


async def _independent_worker(name, result_path):
    from pathlib import Path
    with pytest.MonkeyPatch.context() as monkeypatch:
        bridge.__wrapped__(monkeypatch)
        _, agent = await make_agent()
        before = await active_wire(agent)
        result = await invoke(agent, "reset_tools", {group_of(agent, name): True})
        assert result.state == ToolResultState.SUCCESS
        after = await active_wire(agent)
        Path(result_path).write_text(json.dumps([sorted(before), sorted(after)]), encoding="utf8")


def test_native_groups_are_reconstructed_in_separate_worker_processes(tmp_path):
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
            before, after = json.loads(path.read_text(encoding="utf8"))
            assert not {QUOTE, FINANCE}.intersection(before)
            assert {QUOTE, FINANCE}.intersection(after) == {name}
    finally:
        for proc, _, _ in children:
            if proc.poll() is None:
                proc.kill()
            proc.wait(timeout=10)
