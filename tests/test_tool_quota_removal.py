import asyncio
from types import SimpleNamespace

import pytest

from agentscope.agent import Agent, ReActConfig
from agentscope.event import ReplyEndEvent
from agentscope.message import Msg, TextBlock, ToolCallBlock, UserMsg
from agentscope.model import ChatResponse
from agentscope.tool import Toolkit
from agentscope.types import ReplyFinishedReason

from agent_service.agents.budget import Budget, BudgetExceeded
from agent_service.agents.context import build_agent_system_prompt
from agent_service.agents.evidence_collector import EvidenceCollector
from agent_service.agents.agentscope_runtime import AgentScopeRunner
from agent_service.agents.run_context import build_run_context

from agent_service.tools.loader import ToolLoader
from agent_service.tools.tool.http import function
from packages.tool_manifest import operation
import httpx


def _web_search_context(monkeypatch):
    async def fake(self, method, url, **kwargs):
        return httpx.Response(200, request=httpx.Request(method, url),
                              json={"results": [{"title": "ok", "url": "https://example.com", "content": "test"}]})
    monkeypatch.setenv("TAVILY_API_KEY", "fake")
    monkeypatch.setattr(httpx.AsyncClient, "request", fake)
    ctx = SimpleNamespace(
        allowed_tools=["web_search"], allowed_permissions=("read",),
        settings=SimpleNamespace(), budget=Budget(timeout_seconds=60),
        collector=EvidenceCollector(turn=1),
        operations={"web_search": operation(ToolLoader().load().tools["web_search"][0])},
    )
    return ctx, function(ctx, ctx.operations["web_search"])


async def invoke(tool, **args):
    return [chunk async for chunk in await tool(**args)][0]


def test_budget_allows_more_than_four_tool_calls():
    budget = Budget(timeout_seconds=60)

    for _ in range(10):
        budget.take_tool()

    assert budget.tools_used == 10

def test_budget_only_stops_on_timeout():
    budget = Budget(timeout_seconds=0)

    with pytest.raises(BudgetExceeded):
        budget.take_tool()

def test_react_config_uses_profile_steps():
    """聊天和研究是两个 Agent，步数各按自己的 profile 取。"""

    settings = SimpleNamespace(max_steps=3, research_max_steps=10)
    runner = AgentScopeRunner()
    runner.settings = settings

    chat_ctx = SimpleNamespace(
        settings=settings,
        profile=None,
        run=SimpleNamespace(run_type="chat"),
    )
    research_ctx = SimpleNamespace(
        settings=settings,
        profile=None,
        run=SimpleNamespace(run_type="research"),
    )

    assert AgentScopeRunner._react_config(runner, chat_ctx).max_iters == 3
    assert AgentScopeRunner._react_config(runner, research_ctx).max_iters == 10

def test_default_chat_uses_framework_ceiling_and_keeps_run_budgets(monkeypatch):
    from agent_service.core import config

    monkeypatch.setattr(config, "load_dotenv", lambda *a, **kw: None)
    for name in ("MAX_STEPS", "RESEARCH_MAX_STEPS", "CHAT_MAX_TOOLS", "CHAT_TIMEOUT_SECONDS",
                 "TOOL_MAX_CALLS_PER_TURN", "TOOL_MAX_CALLS_PER_RUN"):
        monkeypatch.delenv(name, raising=False)
    config.get_settings.cache_clear()
    try:
        settings = config.get_settings()
        chat_ctx = build_run_context(SimpleNamespace(run_type="chat"), settings, with_capabilities=False)
        research_ctx = build_run_context(SimpleNamespace(run_type="research"), settings, with_capabilities=False)
        runner = AgentScopeRunner()
        assert runner._react_config(chat_ctx).max_iters == ReActConfig().max_iters == 50
        assert settings.chat_max_tools == 0
        assert chat_ctx.budget.max_tools is None
        assert research_ctx.budget.max_tools == 15
        assert chat_ctx.budget.timeout_seconds == 180
        assert runner._react_config(research_ctx).max_iters == 10
    finally:
        config.get_settings.cache_clear()


@pytest.mark.parametrize("name, expected", [("CHAT_MAX_TOOLS", 8), ("TOOL_MAX_CALLS_PER_RUN", 8)])
def test_chat_preserves_explicit_tool_limits(monkeypatch, name, expected):
    from agent_service.core import config

    monkeypatch.setattr(config, "load_dotenv", lambda *a, **kw: None)
    for key in ("CHAT_MAX_TOOLS", "TOOL_MAX_CALLS_PER_TURN", "TOOL_MAX_CALLS_PER_RUN"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv(name, str(expected))
    config.get_settings.cache_clear()
    try:
        ctx = build_run_context(SimpleNamespace(run_type="chat"), config.get_settings(), with_capabilities=False)
        assert ctx.budget.max_tools == expected
        for _ in range(expected):
            ctx.budget.take_tool()
        with pytest.raises(BudgetExceeded, match="TOOL_LIMIT"):
            ctx.budget.take_tool()
    finally:
        config.get_settings.cache_clear()


def test_system_prompt_has_no_single_turn_tool_quota():
    for raw_mode in (False, True):
        ctx = SimpleNamespace(
            settings=SimpleNamespace(max_tool_calls=4, raw_passthrough=raw_mode),
            turn=2,
            allowed_tools=["ifind.stock_financials"],
        )

        prompt = build_agent_system_prompt(ctx)

        assert "最多调用" not in prompt
        assert "BUDGET_EXCEEDED" not in prompt
        # 工具目录不下发到提示词，交给 Toolkit
        assert "可用工具" not in prompt
        assert "stock_financials" not in prompt

def test_native_tool_executes_more_than_four_distinct_calls(monkeypatch):
    ctx, tool = _web_search_context(monkeypatch)

    for index in range(6):
        asyncio.run(invoke(tool, query=f"query-{index}"))

    assert ctx.budget.tools_used == 6
    assert len(ctx.collector.records) == 6

class _AlwaysToolCallModel:
    model = "fake-tool-model"
    stream = False
    context_size = 1_000_000
    formatter = SimpleNamespace(supported_input_media_types=set())

    def __init__(self, required_tools=None) -> None:
        self.required_tools = required_tools
        self.calls = 0
        self.tool_call_requests = 0
        self.forced_finalization_calls = 0

    async def count_tokens(self, messages, tools=None):
        return 1

    async def __call__(self, messages, tools=None, tool_choice=None, **kwargs):
        self.calls += 1
        if getattr(tool_choice, "mode", None) == "none":
            self.forced_finalization_calls += 1
            return ChatResponse(
                content=[TextBlock(text="达到迭代上限后的收尾答案")],
                is_last=True,
            )
        if self.tool_call_requests == self.required_tools:
            return ChatResponse(content=[TextBlock(text="第五次取证后的最终答案")], is_last=True)
        self.tool_call_requests += 1
        return ChatResponse(
            content=[
                ToolCallBlock(
                    id=f"call-{self.tool_call_requests}",
                    name="web_search",
                    input=f'{{"query":"q-{self.tool_call_requests}"}}',
                )
            ],
            is_last=True,
        )

def test_react_loop_terminates_at_max_iters(monkeypatch):
    ctx, audit_tool = _web_search_context(monkeypatch)
    model = _AlwaysToolCallModel()
    runner_ctx = SimpleNamespace(
        settings=SimpleNamespace(max_steps=6, max_tool_calls=4),
        profile=None,
        run=SimpleNamespace(run_type="chat"),
    )
    config = AgentScopeRunner._react_config(
        AgentScopeRunner(), runner_ctx
    ).model_copy(update={"max_iters": 3})
    agent = Agent(
        name="max_iters_probe",
        system_prompt="test",
        model=model,
        toolkit=Toolkit(tools=[audit_tool]),
        react_config=config,
    )

    final = None
    reason = None

    async def run():
        nonlocal final, reason
        async for item in agent.reply_stream(
            UserMsg(name="user", content="test"), yield_final_msg=True
        ):
            if isinstance(item, Msg):
                final = item
            elif isinstance(item, ReplyEndEvent):
                reason = item.finished_reason

    asyncio.run(run())

    assert config.max_iters == 3
    assert model.calls == 4
    assert model.tool_call_requests == 3
    assert model.forced_finalization_calls == 1
    assert ctx.budget.tools_used == 3
    assert reason == ReplyFinishedReason.EXCEED_MAX_ITERS
    assert str(reason) == "exceed_max_iters"
    assert final is not None
    assert final.get_text_content() == "达到迭代上限后的收尾答案"


def test_default_chat_completes_after_ten_tool_rounds(monkeypatch):
    audit_ctx, tool = _web_search_context(monkeypatch)
    model = _AlwaysToolCallModel(required_tools=10)
    runner = AgentScopeRunner()
    runner.settings = SimpleNamespace()
    run = SimpleNamespace(run_type="chat")
    ctx = build_run_context(run, runner.settings, with_capabilities=False)
    audit_ctx.budget = ctx.budget
    config = runner._react_config(ctx)
    agent = Agent(
        name="chat_longer_probe", system_prompt="test", model=model,
        toolkit=Toolkit(tools=[tool]), react_config=config,
    )

    async def collect():
        return [item async for item in agent.reply_stream(
            UserMsg(name="user", content="test"), yield_final_msg=True,
        )]

    events = asyncio.run(collect())
    assert model.calls == 11
    assert model.forced_finalization_calls == 0
    assert ctx.budget.tools_used == 10
    assert all(r.status == "ok" for r in audit_ctx.collector.records)
    assert len(audit_ctx.collector.records) == 10
    final = next(item for item in events if isinstance(item, Msg))
    assert final.get_text_content() == "第五次取证后的最终答案"
    assert next(item.finished_reason for item in events if isinstance(item, ReplyEndEvent)) == ReplyFinishedReason.COMPLETED


class _TwoRoundModel:
    model = "fake-two-round"
    stream = False
    context_size = 1_000_000
    formatter = SimpleNamespace(supported_input_media_types=set())

    def __init__(self) -> None:
        self.calls = 0

    async def count_tokens(self, messages, tools=None):
        return 1

    async def __call__(self, messages, tools=None, tool_choice=None, **kwargs):
        self.calls += 1
        if self.calls == 1:
            return ChatResponse(
                content=[
                    ToolCallBlock(
                        id="call-1",
                        name="web_search",
                        input='{"query":"q"}',
                    )
                ],
                is_last=True,
            )
        return ChatResponse(content=[TextBlock(text="最终回答")], is_last=True)


def test_native_tool_call_loop_returns_final_answer(monkeypatch):
    ctx, tool = _web_search_context(monkeypatch)
    model = _TwoRoundModel()
    agent = Agent(
        name="two_round_probe",
        system_prompt="test",
        model=model,
        toolkit=Toolkit(tools=[tool]),
    )
    final = None
    reason = None

    async def run():
        nonlocal final, reason
        async for item in agent.reply_stream(
            UserMsg(name="user", content="test"), yield_final_msg=True
        ):
            if isinstance(item, Msg):
                final = item
            elif isinstance(item, ReplyEndEvent):
                reason = item.finished_reason

    asyncio.run(run())

    assert model.calls == 2
    assert ctx.budget.tools_used == 1
    assert len(ctx.collector.records) == 1
    assert final is not None
    assert "最终回答" in final.get_text_content()
    assert reason is not None

def test_budget_stops_at_configured_tool_limit():
    budget = Budget(timeout_seconds=60, max_tools=2)

    budget.take_tool()
    budget.take_tool()

    with pytest.raises(BudgetExceeded) as caught:
        budget.take_tool()

    assert str(caught.value) == "TOOL_LIMIT"
