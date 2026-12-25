from types import SimpleNamespace

import pytest
from agentscope.agent import Agent
from agentscope.credential import OpenAICredential
from agentscope.model import OpenAIChatModel

from agent_service.agents.agentscope_runtime import AgentScopeRunner
from agent_service.agents.run_context import build_run_context
from agent_service.agents.turn_delivery import TurnDeliveryMiddleware
from agent_service.core.config import get_settings
from agent_service.skills.aktools import TOOL_NAMES


@pytest.mark.asyncio
@pytest.mark.parametrize("enabled", [False, True])
async def test_web_search_flag_controls_model_tools(monkeypatch, enabled):
    monkeypatch.setenv("WEB_SEARCH_ENABLED", "1" if enabled else "0")
    monkeypatch.setenv("MEMORY_SERVICE_URL", "http://127.0.0.1:8765")
    get_settings.cache_clear()
    try:
        settings = get_settings()
        assert settings.web_search_enabled is enabled
        ctx = build_run_context(SimpleNamespace(run_type="chat"), settings)
        agent = Agent(name="test", system_prompt="BASE",
                      model=OpenAIChatModel(credential=OpenAICredential(api_key="test"), model="test"),
                      toolkit=AgentScopeRunner._toolkit(None, ctx))
        payload = await agent._prepare_model_input()
        names = {tool["function"]["name"] for tool in payload["tools"]}
        assert ("web_search" in names) is enabled
        assert ("web_search" in ctx.allowed_tools) is enabled
        assert {"memory_search", "search_conversation_messages"} <= names
        assert payload["messages"][0].get_text_content() == "BASE"
    finally:
        get_settings.cache_clear()


@pytest.mark.parametrize("web_available", [False, True])
def test_aktools_hint_routes_metrics_and_filing_without_mandatory_web(web_available):
    ctx = build_run_context(SimpleNamespace(run_type="chat"), SimpleNamespace(web_search_enabled=web_available))
    ctx.allowed_tools.extend(sorted(TOOL_NAMES))
    names = set(TOOL_NAMES) | ({"web_search"} if web_available else set())
    tools = [{"function": {"name": name}} for name in names]
    middleware = TurnDeliveryMiddleware(ctx)
    hint = middleware._hint(tools, None)
    assert "标准指标" in hint and "stock_financial_report_sina" in hint
    assert "stock_zh_a_disclosure_report_cninfo" in hint and "公告标题和 PDF 链接不是正文" in hint
    assert ("web_search" in hint) is web_available
    assert "search_depth=advanced" not in hint
    assert "stock_zh_a_disclosure_report_cninfo" not in middleware._hint(tools, SimpleNamespace(mode="none"))
