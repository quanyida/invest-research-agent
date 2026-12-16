"""统一上下文：历史窗口、画像、记忆三条来源合成一份 ChatContext。"""
from __future__ import annotations

import asyncio
import uuid
from types import SimpleNamespace

from agent_service.agents.chat_context import ChatContext, ChatContextBuilder


def _run(question: str = "最近半导体行业怎么看", history=None) -> SimpleNamespace:
    return SimpleNamespace(
        tenant_id=uuid.uuid4(),
        user_id=uuid.uuid4(),
        conversation_id=uuid.uuid4(),
        request_id=uuid.uuid4(),
        question=question,
        history=list(history or []),
    )


def _settings(**kwargs):
    base = dict(
        history_turns=3,
        user_profile_enabled=True,
        api_service_url="http://api.local",
        agent_internal_token="t",
        user_profile_cache_ttl_seconds=0,
        memory_service_url="",
    )
    base.update(kwargs)
    return SimpleNamespace(**base)


class _Result:
    def __init__(self, turns, complete=True, pages=1):
        self.turns = turns
        self.complete = complete
        self.pages = pages


def _turns(count: int) -> list[dict]:
    return [
        {"turn": index, "question": f"Q{index}", "answer": f"A{index}"}
        for index in range(1, count + 1)
    ]


def test_builder_keeps_window_and_merges_sources(monkeypatch) -> None:
    seen: dict[str, object] = {}

    def fake_history(*args, **kwargs):
        seen["kwargs"] = kwargs
        return _Result(_turns(6))

    async def fake_profile(self, run, query=""):
        return "偏好中长期，风险承受能力中等"

    async def fake_memory_context(self, run, query=""):
        return "[KNOWLEDGE_INDEX]\nCPO 光模块；关注半导体设备"

    builder = ChatContextBuilder(_settings(), history_loader=fake_history)
    monkeypatch.setattr(ChatContextBuilder, "_profile", fake_profile)
    monkeypatch.setattr(ChatContextBuilder, "_memory_context", fake_memory_context)
    chat = asyncio.run(builder.build(_run(), window=3))

    assert [item["turn"] for item in chat.recent_turns] == [4, 5, 6]
    assert chat.window == 3
    assert chat.history_complete is True
    assert "中长期" in chat.profile_text
    # L4 V3 is a separate context block; a second L2 prefetch would duplicate notes.
    assert chat.memories == []
    assert "CPO 光模块" in chat.memory_context
    assert seen["kwargs"]["settings"] is not None


def test_builder_without_history_still_gets_extras(monkeypatch) -> None:
    """快路历史另有取法时，builder 不该多读一次库。"""

    async def fake_profile(self, run, query=""):
        return "只投科技股"

    def boom(*_args, **_kwargs):
        raise AssertionError("history should not be loaded")

    builder = ChatContextBuilder(_settings(), history_loader=boom)
    async def empty_memory_context(self, run, query=""):
        return ""

    monkeypatch.setattr(ChatContextBuilder, "_profile", fake_profile)
    monkeypatch.setattr(ChatContextBuilder, "_memory_context", empty_memory_context)

    chat = asyncio.run(builder.build(_run(), window=2, with_history=False))

    assert chat.recent_turns == []
    assert chat.profile_text == "只投科技股"


def test_hint_block_separates_profile_and_memory() -> None:
    empty = ChatContext()
    assert empty.hint_block() == ""
    assert empty.has_extras is False

    chat = ChatContext(
        profile_text="偏好低估值、长期持有",
        memories=["上次讨论过光伏产能出清"],
    )
    block = chat.hint_block()

    assert "用户投资画像" in block
    assert "长期记忆" in block
    assert block.index("用户投资画像") < block.index("长期记忆")


def test_plain_messages_pairs_turns() -> None:
    chat = ChatContext(recent_turns=_turns(2))
    messages = chat.plain_messages()

    assert [item["role"] for item in messages] == [
        "user",
        "assistant",
        "user",
        "assistant",
    ]
    assert messages[0]["content"] == "Q1"
    assert chat.plain_messages(limit=1)[0]["content"] == "Q2"


def test_failed_sources_degrade_to_empty(monkeypatch) -> None:
    """画像/记忆打不通只影响个性化，不能不回答。"""

    def boom(*_args, **_kwargs):
        raise RuntimeError("api down")

    async def bad_profile(*_args, **_kwargs):
        raise RuntimeError("profile down")

    async def bad_memory(*_args, **_kwargs):
        raise RuntimeError("memory down")

    monkeypatch.setattr("agent_service.agents.chat_context.fetch_profile_text", bad_profile)
    monkeypatch.setattr("agent_service.agents.chat_context.fetch_memory_context", bad_memory)

    builder = ChatContextBuilder(
        _settings(memory_service_url="http://memory.local"),
        history_loader=boom,
    )

    chat = asyncio.run(builder.build(_run(), window=2))

    assert chat.recent_turns == []
    assert chat.history_source == "unavailable"
    assert chat.profile_text == ""
    assert chat.memories == []


def test_l4_uses_only_current_window_user_questions(monkeypatch):
    requests = []

    async def capture(*args, **kwargs):
        requests.append(kwargs)
        return "L4"

    monkeypatch.setattr("agent_service.agents.chat_context.fetch_memory_context", capture)
    builder = ChatContextBuilder(_settings(memory_service_url="http://memory.local"),
                                 history_loader=lambda *a, **kw: _Result(_turns(5)))
    run = _run("它呢？")
    chat = asyncio.run(builder.build(run, window=2, with_profile=False))
    assert chat.memory_context == "L4"
    assert requests[0]["query"] == run.question
    assert requests[0]["recent_questions"] == ("Q4", "Q5")
