"""Delivery tests using the real runner, with model and persistence isolated."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
from agentscope.message import AssistantMsg
from agentscope.types import ReplyFinishedReason
from openai import APITimeoutError

from agent_service.agents import agentscope_runtime as runtime
from agent_service.agents.evidence_collector import ToolOutcome


@pytest.fixture
def turn(monkeypatch):
    runner = runtime.AgentScopeRunner()
    run = SimpleNamespace(question="那毛利呢？", conversation_id="c", request_id="r",
                          message_id="m", run_id="id", run_type="chat")
    ctx = runtime.build_run_context(run, runner.settings)
    saved = AsyncMock(return_value=True)
    monkeypatch.setattr(runner, "_persist", saved)
    monkeypatch.setattr(runner, "_model", lambda: None)
    monkeypatch.setattr(runner, "_toolkit", lambda ctx, external_tools=(): None)
    monkeypatch.setattr(runner, "_load_history_context", AsyncMock(return_value=([], {})))
    agent = Mock()
    factory = Mock(return_value=agent)
    monkeypatch.setattr(runtime, "Agent", factory)

    async def execute(answer, reason=ReplyFinishedReason.COMPLETED):
        async def reply(*args, **kwargs):
            if isinstance(answer, BaseException):
                raise answer
            if answer is None:
                await asyncio.sleep(1)
            yield AssistantMsg(name="agent", content=answer, finished_reason=reason)
        agent.reply_stream = reply
        events = dict([item async for item in runner.stream(run, ctx=ctx)])
        factory.assert_called_once()
        saved.assert_awaited_once()
        data = saved.await_args.kwargs
        assert events["done"]["answer"] == data["answer"]
        if data["meta"]["repaired"]:
            assert events["delta_reset"]["reason"] == "local_repair"
            assert events["delta"]["text"] == data["answer"]
        assert events["done"]["status"] == data["status"] == "done"
        assert events["verify"]["answer_quality"] == data["meta"]["answer_quality"]
        assert not data["meta"]["revision_triggered"] and not data["meta"]["fallback_triggered"]
        assert set(events["memory_context"]) == {"chars", "recall_chars"}
        return data

    return ctx, saved, execute


@pytest.mark.asyncio
@pytest.mark.parametrize("answer", ["市盈率是股价与每股收益的比值。", "你的阈值是30%。", "沿用上轮的年度口径。"])
async def test_direct_answers(turn, answer):
    ctx, _, execute = turn
    ctx.memory_hits = int("阈值" in answer)
    data = await execute(answer)
    assert data["answer"] == answer and data["meta"]["answer_quality"] == "normal"


@pytest.mark.asyncio
@pytest.mark.parametrize("code", ["HTTP_429", "HTTP_401", "TOOL_TIMEOUT", None])
async def test_data_gap_is_completed(turn, code):
    ctx, _, execute = turn
    if code:
        ctx.collector.add_error("web_search", {}, code, "secret")
    else:
        ctx.collector.add_outcome("web_search", {}, ToolOutcome(
            "ok", None, None, 1, False, "", [], '{"results":[]}'), channel="web")
    data = await execute("暂未获取到该期原始数据，无法判断。")
    assert data["meta"]["answer_quality"] == "insufficient_evidence"
    assert data["meta"]["errors"] == ([code] if code else [])
    assert "secret" not in str(data["meta"])


@pytest.mark.asyncio
async def test_partial_and_invalid_citation(turn):
    ctx, _, execute = turn
    ctx.collector.add_error("web_search", {}, "HTTP_429", "")
    ctx.collector.add_outcome("web_search", {}, ToolOutcome(
        "ok", None, None, 1, False, "", [], '{"results":[{"title":"A","url":"https://example.org"}]}'),
        channel="web")
    data = await execute("已披露[E1-2]，其他待确认[E1-9]。")
    assert data["answer"] == "已披露[E1-2]，其他待确认。"
    assert data["meta"]["answer_quality"] == "unverified"
    assert len(data["meta"]["quality_issues"]) >= 2
    assert data["meta"]["repaired"]


@pytest.mark.asyncio
async def test_model_timeout_no_digest(turn):
    ctx, saved, execute = turn
    ctx.collector.add_outcome("tool", {}, ToolOutcome("ok", {"facts": [
        {"metric": "营业收入", "value": "261.40", "unit": "亿元"}]}, None, 1, False, "", []))
    with pytest.raises(APITimeoutError):
        await execute(APITimeoutError(request=httpx.Request("GET", "https://example.org")))
    saved.assert_not_awaited()


@pytest.mark.asyncio
async def test_task_timeout_no_digest(turn):
    ctx, saved, execute = turn
    ctx.budget.timeout_seconds = 0.01
    with pytest.raises(TimeoutError):
        await execute(None)
    saved.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("answer, reason, error", [
    ("  ", ReplyFinishedReason.COMPLETED, RuntimeError),
    ("只写了半句", ReplyFinishedReason.INTERRUPTED, TimeoutError),
    ("异常残稿", ReplyFinishedReason.ERROR, RuntimeError),
    (asyncio.CancelledError(), ReplyFinishedReason.COMPLETED, asyncio.CancelledError),
])
async def test_no_raw_web_digest_or_partial_success(turn, answer, reason, error):
    ctx, saved, execute = turn
    ctx.collector.add_outcome("web_search", {}, ToolOutcome(
        "ok", None, None, 1, False, "", [], '{"results":[{"title":"扫码加群","url":"https://example.org"}]}'),
        channel="web")
    with pytest.raises(error) as exc:
        await execute(answer, reason)
    assert "扫码" not in str(exc.value)
    saved.assert_not_awaited()


@pytest.mark.asyncio
async def test_memory_receives_only_persisted_final_answer(turn, monkeypatch):
    ctx, saved, execute = turn
    ctx.run.user_id = "user"
    monkeypatch.setenv("MEMORY_SERVICE_URL", "http://memory.invalid")
    writer = AsyncMock()
    monkeypatch.setattr(runtime, "MemoryServiceMiddleware", Mock(return_value=writer))
    data = await execute("只保留正文[E2-9]。")
    assert data["answer"] == "只保留正文。"
    writer.write_turn.assert_awaited_once_with("user", ctx.run.question, data["answer"])
    saved.side_effect = RuntimeError("fenced")
    with pytest.raises(RuntimeError, match="fenced"):
        await execute("取消前的草稿")
    assert writer.write_turn.await_count == 1
