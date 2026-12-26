import json
import logging
from types import SimpleNamespace

import pytest
from agentscope.formatter import OpenAIChatFormatter, DeepSeekChatFormatter
from agentscope.message import (AssistantMsg, HintBlock, SystemMsg, TextBlock,
                                ToolCallBlock, ToolResultBlock, UserMsg)

from agent_service.agents.turn_delivery import TurnDeliveryMiddleware


@pytest.mark.asyncio
@pytest.mark.parametrize("formatter", [OpenAIChatFormatter, DeepSeekChatFormatter])
async def test_two_tool_rounds_do_not_replay_question_or_add_coverage_hint(formatter, caplog, monkeypatch):
    monkeypatch.setenv("AGENT_MESSAGE_TRACE_ENABLED", "1")
    caplog.set_level(logging.INFO)
    question = UserMsg(name="user", content="private-question")
    time = AssistantMsg(name="assistant", content=[HintBlock(hint="<current-time>now</current-time>")])
    prefix = [SystemMsg(name="system", content="base"), question, time]
    ctx = SimpleNamespace(run=SimpleNamespace(question="private-question"),
                          collector=SimpleNamespace(records=[]))
    delivery = TurnDeliveryMiddleware(ctx)
    delivery.question_id = question.id
    captured = []

    async def capture(*, messages):
        captured.append(await formatter().format(messages))

    calls, results = [], []
    for index in range(3):
        if index:
            call_id, name = f"call-{index}", f"lookup-{index}"
            calls.append(ToolCallBlock(id=call_id, name=name,
                                       input=json.dumps({"query": "private-parameter"})))
            results.append(ToolResultBlock(id=call_id, name=name, output="private-result"))
        reply = AssistantMsg(name="agent", content=[TextBlock(text="draft"), *[x for pair in
                             zip(calls, results) for x in pair]])
        agent = SimpleNamespace(state=SimpleNamespace(reply_id=reply.id))
        messages = prefix + ([reply] if calls else [])
        await delivery.on_model_call(agent, {"messages": messages, "tools": []}, capture)
        assert reply.content[0].text == "draft"
        wire = captured[-1]
        assert sum("private-question" in str(x.get("content", "")) for x in wire) == 1
        assert [x["role"] for x in wire] == ["system", "user", "user"] + ["assistant", "tool"]*index
        assert "current-time" in str(wire[2]["content"])
        assert [c["id"] for x in wire for c in x.get("tool_calls", [])] == [x.id for x in calls]
        assert [x["tool_call_id"] for x in wire if x["role"] == "tool"] == [x.id for x in results]
    assert "stage=model_request" in caplog.text
    for private in ("private-question", "private-parameter", "private-result"):
        assert private not in caplog.text
