"""推理模型的思考阶段必须推事件，否则正文出现前前端长时间无反馈。"""
from types import SimpleNamespace

from agentscope.event import (
    ModelCallEndEvent,
    ModelCallStartEvent,
    TextBlockDeltaEvent,
    ThinkingBlockDeltaEvent,
)

from agent_service.domain.events import EventBridge


def _bridge() -> EventBridge:
    return EventBridge(collector=SimpleNamespace(records=[]))


def test_thinking_delta_emits_progress_without_text():
    bridge = _bridge()

    events = bridge.handle(
        ThinkingBlockDeltaEvent(reply_id="r1", block_id="t1", delta="The user asks")
    )

    assert events == [("thinking", {"active": True, "chars": 13})]
    assert "text" not in events[0][1]


def test_thinking_deltas_are_throttled():
    bridge = _bridge()

    bridge.handle(ThinkingBlockDeltaEvent(reply_id="r1", block_id="t1", delta="a" * 10))
    quiet = bridge.handle(
        ThinkingBlockDeltaEvent(reply_id="r1", block_id="t1", delta="b" * 10)
    )

    assert quiet == []
    assert bridge.thinking_chars == 20


def test_text_delta_closes_thinking_first():
    bridge = _bridge()

    bridge.handle(ThinkingBlockDeltaEvent(reply_id="r1", block_id="t1", delta="think"))
    events = bridge.handle(TextBlockDeltaEvent(reply_id="r1", block_id="b1", delta="答案"))

    assert events[0] == ("thinking", {"active": False, "chars": 5})
    assert events[1] == ("delta", {"text": "答案"})


def test_new_model_call_resets_thinking_counter():
    bridge = _bridge()

    bridge.handle(ThinkingBlockDeltaEvent(reply_id="r1", block_id="t1", delta="a" * 30))
    bridge.handle(ModelCallStartEvent(reply_id="r1", model_name="GLM-5.3-Flash-Event"))
    events = bridge.handle(
        ThinkingBlockDeltaEvent(reply_id="r1", block_id="t2", delta="b" * 7)
    )

    assert events == [("thinking", {"active": True, "chars": 7})]


def test_model_end_closes_thinking_when_no_text():
    bridge = _bridge()

    bridge.handle(ThinkingBlockDeltaEvent(reply_id="r1", block_id="t1", delta="think"))
    events = bridge.handle(
        ModelCallEndEvent(reply_id="r1", input_tokens=10, output_tokens=5)
    )

    assert events[0] == ("thinking", {"active": False, "chars": 5})


def test_plain_text_without_thinking_keeps_old_behaviour():
    bridge = _bridge()

    events = bridge.handle(TextBlockDeltaEvent(reply_id="r1", block_id="b1", delta="市盈率"))

    assert events == [("delta", {"text": "市盈率"})]
