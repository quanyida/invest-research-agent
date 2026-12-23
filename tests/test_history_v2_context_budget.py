from dataclasses import replace
from types import SimpleNamespace

import pytest

from agentscope.agent import Agent
from agentscope.credential import OpenAICredential
from agentscope.message import AssistantMsg, UserMsg
from agentscope.model import OpenAIChatModel

from agent_service.agents.agentscope_runtime import AgentScopeRunner
from agent_service.agents.context_budget import BudgetedChatModel, ContextBudgetExceeded
from agent_service.core.config import get_settings


def test_settings_cap_and_ratio_override(monkeypatch):
    with monkeypatch.context() as env:
        env.setenv("CONTEXT_COMPRESSION_THRESHOLD", "0.83")
        env.setenv("LLM_BASE_URL", "https://router.shengsuanyun.com/v1")
        env.setenv("LLM_MODEL", "deepseek/deepseek-v4.1-flash-1214")
        env.setenv("LLM_CONTEXT_SIZE", "1500000")
        env.setenv("LLM_MODEL_CONTEXT_LIMIT", "0")
        get_settings.cache_clear()
        try:
            settings = get_settings()
            assert settings.effective_llm_context_size == 1_000_000
            assert replace(settings, llm_model_context_limit=278528).effective_llm_context_size == 278528
            assert AgentScopeRunner()._context_config().trigger_ratio == .83
        finally:
            get_settings.cache_clear()


@pytest.mark.asyncio
async def test_ninety_percent_native_compression(monkeypatch):
    with monkeypatch.context() as env:
        env.setenv("CONTEXT_COMPRESSION_THRESHOLD", "0.9")
        get_settings.cache_clear()
        try:
            cfg = AgentScopeRunner()._context_config()
        finally:
            get_settings.cache_clear()

    class Counted:
        model = "boundary-test"
        stream = False
        context_size = 1000
        formatter = SimpleNamespace(supported_input_media_types=set())
        count = 899
        compression_calls = 0

        async def count_tokens(self, messages, tools=None):
            return self.count

        async def generate_structured_output(self, messages, structured_model):
            self.compression_calls += 1
            return SimpleNamespace(finished_reason=None, usage=None,
                content={k: "COMPACTED" for k in structured_model["properties"]})

    model = Counted()
    agent = Agent(name="compaction_v2", model=model, system_prompt="test", context_config=cfg)
    await agent.observe([UserMsg("user", "prior"), AssistantMsg("assistant", "answer")])
    await agent.compress_context()
    assert model.compression_calls == 0
    model.count = 900
    await agent.compress_context()
    assert model.compression_calls == 1 and "COMPACTED" in str(agent.state.summary)


@pytest.mark.asyncio
async def test_final_guard_blocks_overflow_from_tools_and_output_reserve(monkeypatch):
    calls = []
    async def fake(self, model_name, messages, tools=None, tool_choice=None, **kw):
        calls.append((messages, tools))
        return "sent"
    monkeypatch.setattr(OpenAIChatModel, "_call_api", fake)
    model = BudgetedChatModel(credential=OpenAICredential(api_key="test", base_url="http://127.0.0.1:1/v1"),
        model="test", context_size=4096, parameters=OpenAIChatModel.Parameters(max_tokens=512))
    question = [UserMsg("user", "small question")]
    assert await model._call_api("test", question) == "sent"
    # A result payload arriving in the next assembled request cannot cause an
    # oversized provider send, even if the compressor left input unchanged.
    from agentscope.message import ToolResultBlock
    large = AssistantMsg("assistant", [ToolResultBlock(id="1", name="x", output="x" * 17000)])
    with pytest.raises(ContextBudgetExceeded, match="output_reserve=512"):
        await model._call_api("test", [*question, large], tools=[{"description": "tool schema"}])
    with pytest.raises(ContextBudgetExceeded, match="output_reserve=4000"):
        await model._call_api("test", question, max_completion_tokens=4000)
    assert len(calls) == 1
