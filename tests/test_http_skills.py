import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import pytest
from agentscope.message import ToolResultState
from agentscope.tool import FunctionTool

from agent_service.agents.budget import Budget
from agent_service.agents.evidence_collector import EvidenceCollector
from agent_service.tools.tool.http import function
from agent_service.tools.loader import ToolLoader
from packages.local_tools import parse_operations
from packages.tool_manifest import operation

def functions(ctx):
    for op in ctx.operations.values():
        tool = function(ctx, op)
        if tool is not None:
            yield tool


def context(user="alice"):
    declared = ToolLoader().load().tools
    ops = {name: operation(spec) for name, (spec, *_) in declared.items()
           if spec["category"] == "memory-recall"}
    ops = {"web_search": operation(declared["web_search"][0]), **ops}
    return SimpleNamespace(
        operations=ops, allowed_tools=list(ops), allowed_permissions=("read",), memory_hits=0,
        settings=SimpleNamespace(memory_service_url="http://memory", api_service_url="http://api",
                                 agent_internal_token="private", tool_timeout_seconds=2),
        run=SimpleNamespace(user_id=user, tenant_id="t-" + user, conversation_id=str(uuid4())),
        budget=Budget(timeout_seconds=60), collector=EvidenceCollector(turn=1),
    )


async def run(tool, **args):
    assert isinstance(tool, FunctionTool)
    return [chunk async for chunk in await tool(**args)][0]


@pytest.fixture
def client(monkeypatch):
    mock = AsyncMock()
    monkeypatch.setattr(httpx.AsyncClient, "request", mock)
    monkeypatch.setenv("TAVILY_API_KEY", "very-secret")
    return mock


def reply(status=200, **data):
    return httpx.Response(status, request=httpx.Request("POST", "https://example.org"), json=data)


@pytest.mark.asyncio
async def test_search_evidence_and_deduplication(client):
    ctx = context()
    tool = next(functions(ctx))
    client.return_value = reply(results=[
        dict(title="公告", url="https://a.org", content="报告", published_date="2026-05-02"),
        dict(title="年报", url="https://b.org", content="摘要")])
    one, two = await asyncio.gather(run(tool, query="报告"), run(tool, query="报告"))
    assert one.state == two.state == ToolResultState.SUCCESS
    assert client.await_count == 1
    assert client.call_args.args == ("POST", "https://api.tavily.com/search")
    assert client.call_args.kwargs["json"] == {"query": "报告", "topic": "general", "max_results": 5}
    assert "very-secret" not in str(ctx.collector.records) + str(one) + str(tool.input_schema)
    ev = ctx.collector.public_evidences()
    assert ev[0]["source_published_at"] == "2026-05-02"
    assert "报告" in ev[0]["raw_text"] and ev[1]["source_url"] == "https://b.org"
    assert "[E1-1]" in one.content[0].text and "[E1-2]" in one.content[0].text
    assert len(ev) == 2
    assert any(r.cached for r in ctx.collector.records)


@pytest.mark.asyncio
async def test_document_search_preserves_table_rows_beyond_the_lead(client):
    ctx = context()
    text = "标题 " * 280 + "\n| 年度 | 当季 |\n| 120 | 30 |"
    client.return_value = reply(results=[
        dict(title="原表", url="https://example.org/report", content=text),
        dict(title="新闻", url="https://example.org/news", content="摘要")])
    result = await run(next(functions(ctx)), query="收入 报告", search_depth="advanced")
    assert result.state == ToolResultState.SUCCESS
    assert client.call_args.kwargs["json"]["search_depth"] == "advanced"
    assert "| 120 | 30 |" in result.content[0].text
    assert "| 120 | 30 |" in ctx.collector.public_evidences()[0]["raw_excerpt"]


@pytest.mark.asyncio
async def test_search_failures_empty_and_budget(client, monkeypatch):
    ctx = context()
    tool = next(functions(ctx))
    for args in ({}, {"query": "q", "max_results": 11}, {"query": "q", "user_id": "victim"}):
        assert (await run(tool, **args)).state == ToolResultState.ERROR
    monkeypatch.delenv("TAVILY_API_KEY")
    text = (await run(tool, query="q")).content[0].text
    assert "TOOL_CREDENTIAL_MISSING" in text and "本次调用失败" in text
    client.assert_not_called()
    monkeypatch.setenv("TAVILY_API_KEY", "key")
    client.side_effect = [reply(429, error="secret"), httpx.ReadTimeout("secret"), reply(results=[])]
    for code in ["HTTP_429", "TOOL_TIMEOUT"]:
        text = (await run(tool, query="q")).content[0].text
        assert code in text and "本次调用失败" in text
    assert (await run(tool, query="q")).state == ToolResultState.SUCCESS
    assert not ctx.collector.public_evidences()
    ctx.budget.max_tools = ctx.budget.tools_used
    text = (await run(tool, query="q")).content[0].text
    assert "TOOL_LIMIT" in text and "本次调用失败" in text
    assert "secret" not in str(ctx.collector.records)


@pytest.mark.asyncio
async def test_cancellation_and_timeout(client):
    ctx = context()
    tool = next(functions(ctx))
    async def wait(*args, **kwargs):
        await asyncio.sleep(2)
    client.side_effect = wait
    task = asyncio.create_task(run(tool, query="cancel"))
    await asyncio.sleep(0.01)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    ctx.settings.tool_timeout_seconds = 0.01
    text = (await run(tool, query="timeout")).content[0].text
    assert "TOOL_TIMEOUT" in text and "本次调用失败" in text
    assert not ctx.collector.public_evidences()


@pytest.mark.asyncio
async def test_memory_scope_six_operations_and_empty_hits(client):
    for user in ("alice", "bob"):
        ctx = context(user)
        tools = {tool.name: tool for tool in functions(ctx)}
        assert len(tools) == 7
        for field in ("user_id", "tenant_id", "conversation_id"):
            result = await run(tools["memory_search"], query="a", **{field: "another"})
            assert result.state == ToolResultState.ERROR
        client.assert_not_called()
        client.side_effect = [reply(hits=[]), reply(pages=[]), reply(pages=[{"title": "private"}]),
                              reply(topics=[], turn_count=0), reply(items=[]), reply(items=[]),
                              reply(items=[{"content": "original"}]), httpx.ConnectError("offline")]
        await run(tools["memory_search"], query="history", kinds=["fact"])
        body = client.call_args.kwargs["json"]
        assert body["user_id"] == user and body["tenant_id"] == "t-" + user
        await run(tools["knowledge_search"], query="a")
        assert ctx.memory_hits == 0
        await run(tools["memory_page"], page_key="p")
        await run(tools["session_overview"])
        assert client.call_args.kwargs["json"]["conversation_id"] == ctx.run.conversation_id
        await run(tools["conversation_search"], query="a")
        assert client.call_args.kwargs["json"]["conversation_id"] == ctx.run.conversation_id
        await run(tools["conversation_search"], query="a", scope="all")
        assert "conversation_id" not in client.call_args.kwargs["json"]
        result = await run(tools["conversation_read"], message_ids=[str(uuid4())])
        assert "original" in result.content[0].text
        assert client.call_args.kwargs["headers"] == {"x-user-id": user, "x-tenant-id": "t-" + user,
                                                      "x-internal-token": "private"}
        assert (await run(tools["memory_search"], query="offline")).state == ToolResultState.ERROR
        assert ctx.memory_hits == 2
        assert "original" not in str(ctx.collector.audits())
        assert not hasattr(ctx, "recalled_text")
        assert not ctx.collector.public_evidences()
        assert "original" not in str(ctx.collector.records)
        client.reset_mock()


@pytest.mark.parametrize("path", ["//evil.test", "https://evil.test", "/../search", "/%2e/", "/search?key=x"])
def test_reject_dynamic_urls(path):
    op = context().operations["web_search"]
    with pytest.raises(ValueError):
        parse_operations({"version": 1, "operations": [dict({k: v for k, v in op.items() if k != "execution"}, path=path)]})


def test_unauthorized_connection_not_registered():
    ctx = context()
    ctx.operations["web_search"]["path"] = "/admin"
    assert "web_search" not in {t.name for t in functions(ctx)}


@pytest.mark.asyncio
async def test_native_permissions_and_missing_identity(client):
    from agentscope.permission import PermissionBehavior

    ctx = context()
    ctx.allowed_permissions = ()
    tool = next(functions(ctx))
    assert (await tool.check_permissions({}, None)).behavior == PermissionBehavior.DENY
    assert (await run(tool, query="q")).state == ToolResultState.ERROR
    ctx.allowed_permissions = ("read",)
    ctx.run.tenant_id = ""
    tool = next(t for t in functions(ctx) if t.name == "conversation_search")
    assert (await run(tool, query="q")).state == ToolResultState.ERROR
    client.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("code", ["TOOL_NOT_ALLOWED", "TOOL_PERMISSION_DENIED"])
async def test_permission_diagnostics(client, code):
    ctx = context()
    if code == "TOOL_NOT_ALLOWED":
        ctx.allowed_tools = ()
    else:
        ctx.allowed_permissions = ()
    tool = next(functions(ctx))
    assert (await tool.check_permissions({}, None)).message == code
    text = (await run(tool, query="q")).content[0].text
    assert code in text and "本次调用失败" in text
    assert ctx.collector.errors == [code]
    client.assert_not_called()


@pytest.mark.asyncio
async def test_failure_observation_distinguishes_failure_from_no_result(client, monkeypatch):
    """任务三回归：工具失败返回语义化 observation，模型不得把失败误读成“检索无结果/无数据”。"""
    ctx = context()
    tool = next(functions(ctx))
    # 失败：凭证缺失
    monkeypatch.delenv("TAVILY_API_KEY")
    failed = await run(tool, query="q")
    ftxt = failed.content[0].text
    assert failed.state == ToolResultState.ERROR
    assert "TOOL_CREDENTIAL_MISSING" in ftxt
    assert "本次调用失败" in ftxt and "不能声称检索无结果" in ftxt
    assert ftxt != "TOOL_CREDENTIAL_MISSING"  # 不是裸错误码
    # 成功但空结果：语义与失败不同，明确说“没有命中”
    monkeypatch.setenv("TAVILY_API_KEY", "key")
    client.side_effect = [reply(results=[])]
    empty = await run(tool, query="q")
    etxt = empty.content[0].text
    assert empty.state == ToolResultState.SUCCESS
    assert "没有命中任何结果" in etxt
    assert "本次调用失败" not in etxt
    assert "status=\"empty\"" in etxt
