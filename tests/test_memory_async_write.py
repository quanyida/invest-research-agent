# -*- coding: utf-8 -*-
"""记忆升级：异步写入开关、system 抑制、压缩中间件。"""
from __future__ import annotations

import uuid
from contextlib import contextmanager
from types import SimpleNamespace

import pytest

from agent_service.agents import compaction as compaction_mod
from agent_service.agents.compaction import CompactionMiddleware
from agent_service.agents.context import build_agent_system_prompt
from agent_service.infrastructure.events import persist

TENANT = uuid.UUID("11111111-1111-1111-1111-111111111111")
USER = uuid.UUID("22222222-2222-2222-2222-222222222222")
CONV = uuid.UUID("33333333-3333-3333-3333-333333333333")
MESSAGE = uuid.UUID("44444444-4444-4444-4444-444444444444")
REQUEST = uuid.UUID("55555555-5555-5555-5555-555555555555")
RUN = uuid.UUID("66666666-6666-6666-6666-666666666666")


class _Result:
    def __init__(self) -> None:
        self.rowcount = 1

    def first(self):
        return (1,)

    def scalar(self):
        return 1


class _Nested:
    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


class _FakeSession:
    def __init__(self) -> None:
        self.executed: list[tuple[str, dict]] = []

    def add(self, obj: object) -> None:
        return None

    def begin_nested(self):
        return _Nested()

    def execute(self, stmt, params=None):
        self.executed.append((str(stmt), dict(params or {})))
        return _Result()


def _scope(fake):
    @contextmanager
    def _ctx(_tenant_id, _user_id):
        yield fake

    return _ctx


def _persist(fake, **over):
    kwargs = dict(
        tenant_id=TENANT,
        user_id=USER,
        conversation_id=CONV,
        message_id=MESSAGE,
        request_id=REQUEST,
        question="毛利率怎么样",
        answer="the answer",
        status="done",
        meta={"run_type": "chat"},
        evidences=[],
        tool_audits=[],
        llm_audits=[],
        usage={},
        elapsed_ms=1200,
        run_id=RUN,
        worker_id="worker-a",
        attempt=1,
    )
    kwargs.update(over)
    return persist.persist_turn(**kwargs)


def test_async_path_only_publishes(monkeypatch):
    """开关打开时，对话线程不写 items/segments/topics，只登记任务。"""
    fake = _FakeSession()
    monkeypatch.setattr(persist, "tenant_scope", _scope(fake))
    monkeypatch.setattr(persist, "_async_memory_write", lambda: True)
    published: list[dict] = []
    monkeypatch.setattr(
        persist,
        "_publish_memory_task",
        lambda db, **kw: published.append(kw),
    )

    _state, finalized = _persist(
        fake, answer="## 核心结论\n毛利率同比提升 [E1-1]。\n"
    )

    assert finalized is True
    assert len(published) == 1
    assert published[0]["conversation_id"] == CONV


def test_failed_turn_does_not_publish(monkeypatch):
    published: list[dict] = []
    monkeypatch.setattr(
        persist,
        "_publish_memory_task",
        lambda db, **kw: published.append(kw),
    )
    fake = _FakeSession()
    monkeypatch.setattr(persist, "tenant_scope", _scope(fake))

    _persist(fake, status="failed", run_id=None)

    assert published == []


def _prompt_ctx(**over):
    base = dict(
        turn=3,
        allowed_tools=[],
        settings=SimpleNamespace(ifind_raw_passthrough=False),
        memory_items_block="【结论】毛利率提升",
        memory_context_block="【会话总览】第 1-10 轮……",
        skill_context_block="",
        tool_context_block="",
        memory_suppressed=False,
    )
    base.update(over)
    return SimpleNamespace(**base)


def test_system_prompt_includes_memory_when_not_suppressed():
    text = build_agent_system_prompt(_prompt_ctx())

    assert "【会话记忆（按当前问题筛选）】" in text


def test_system_prompt_keeps_memory_after_compaction():
    """压缩不再抑制业务记忆：summary 非空时记忆块照样进 system。

    重复控制交给 Context Builder 的 covered_through 过滤，而不是一刀切
    关闭注入——否则压缩之后 worker 写的新条目前 10 轮都看不到。
    """
    text = build_agent_system_prompt(_prompt_ctx(memory_suppressed=True))

    assert "【会话记忆（按当前问题筛选）】" in text
    assert "第 1-10 轮" in text


class _FakeModel:
    context_size = 10_000

    async def count_tokens(self, **_kwargs):
        return 9_000


class _FakeAgent:
    def __init__(self, *, summary: str, context: list, compress):
        self.name = "t"
        self.model = _FakeModel()
        self.context_config = SimpleNamespace(
            trigger_ratio=0.8, reserve_ratio=0.1
        )
        self.state = SimpleNamespace(summary=summary, context=context)
        self._compress = compress
        self.cache_cleared = False

    async def _prepare_model_input(self):
        return {"tools": []}

    async def _split_context_for_compression(self, _tokens, _tools):
        return self._compress

    async def _clear_unreserved_read_cache(self, _reserve):
        self.cache_cleared = True


@pytest.mark.asyncio
async def test_compaction_rewrites_summary_without_llm():
    agent = _FakeAgent(summary="", context=["m1", "m2", "m3"], compress=(["m1"], ["m2", "m3"]))
    called: list[str] = []

    async def next_handler(**_kwargs):
        called.append("llm")

    mw = CompactionMiddleware(block_provider=lambda: "【会话总览】第 1-10 轮……")
    await mw.on_compress_context(agent, {"context_config": None, "instructions": None}, next_handler)

    assert called == []
    assert agent.state.summary == "【会话总览】第 1-10 轮……"
    assert agent.state.context == ["m2", "m3"]
    assert agent.cache_cleared is True


@pytest.mark.asyncio
async def test_compaction_truncates_only_when_already_summarized():
    agent = _FakeAgent(
        summary="旧摘要", context=["m1", "m2", "m3"], compress=(["m1"], ["m2"])
    )
    called: list[str] = []

    async def next_handler(**_kwargs):
        called.append("llm")

    mw = CompactionMiddleware(block_provider=lambda: "")
    await mw.on_compress_context(agent, {"context_config": None, "instructions": None}, next_handler)

    assert called == []
    assert agent.state.summary == "旧摘要"
    assert agent.state.context == ["m2"]


@pytest.mark.asyncio
async def test_compaction_defers_to_framework_without_memory():
    agent = _FakeAgent(summary="", context=["m1"], compress=(["m1"], []))
    called: list[str] = []

    async def next_handler(**_kwargs):
        called.append("llm")

    mw = CompactionMiddleware(block_provider=lambda: "")
    await mw.on_compress_context(agent, {"context_config": None, "instructions": None}, next_handler)

    assert called == ["llm"]


def test_compaction_registered_in_runtime_module():
    assert compaction_mod.CompactionMiddleware is CompactionMiddleware
