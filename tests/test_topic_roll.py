# -*- coding: utf-8 -*-
"""三级摘要 L2 的运行时行为（不依赖真实 LLM / PG）。"""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

from agentscope.state import AgentState

from agent_service.agents.agentscope_runtime import AgentScopeRunner
from agent_service.agents.budget import Budget
from agent_service.memory.agent_state_store import (
    TOPIC_ERROR_KEY,
    TOPIC_FAILED_KEY,
    segment_through,
    set_segment_through,
    set_topic_through,
    topic_through,
)
from agent_service.memory.history_context import (
    summary_range,
    topic_summary_body,
    wrap_summary,
    wrap_topic_summary,
)
from agent_service.memory.topic_summaries import TopicSummaryDraft

def _runner(**overrides: object) -> AgentScopeRunner:
    runner = object.__new__(AgentScopeRunner)
    values = {
        "history_turns": 2,
        "memory_segments_enabled": True,
        "memory_segment_turns": 10,
        "memory_segment_max_chars": 6000,
        "memory_topics_enabled": True,
        "memory_topic_segments": 5,
        "memory_topic_max_chars": 8000,
        "memory_topic_timeout_seconds": 60.0,
        "memory_overview_max_chars": 2000,
        "memory_overview_timeout_seconds": 45.0,
        "llm_model": "test-model",
        "agent_state_save": True,
    }
    values.update(overrides)
    runner.settings = SimpleNamespace(**values)
    return runner

def _ctx(turn: int = 50) -> SimpleNamespace:
    return SimpleNamespace(
        turn=turn,
        budget=Budget(timeout_seconds=120, max_tools=0, max_models=40),
    )

def _run(question: str = "q") -> SimpleNamespace:
    return SimpleNamespace(
        question=question,
        tenant_id="tenant",
        user_id="user",
        conversation_id="conv",
        run_id="run",
        message_id="msg",
        request_id="req",
    )

def _audit(segments: list[int], status: str = "ok", calls: int = 1) -> dict[str, object]:
    return {
        "kind": "llm",
        "purpose": "memory_topic_summary",
        "calls": calls,
        "prompt_tokens": 20 * calls,
        "completion_tokens": 10 * calls,
        "status": status,
        "segment_indexes": list(segments),
        "complete": status == "ok",
    }

def _rows(first: int, last: int, *, version: int = 1) -> list[dict[str, object]]:
    return [
        {
            "segment_index": index,
            "start_turn": (index - 1) * 10 + 1,
            "end_turn": index * 10,
            "summary": wrap_topic_summary(
                f"段{index}正文",
                index,
                index,
                (index - 1) * 10 + 1,
                index * 10,
            ),
            "summary_version": version,
        }
        for index in range(first, last + 1)
    ]

def test_roll_topics_below_threshold_skips_llm(monkeypatch) -> None:
    runner = _runner()
    state = AgentState()
    set_segment_through(state, 40)
    agent = SimpleNamespace(state=state)
    called = False

    async def fake(*_args, **_kwargs):
        nonlocal called
        called = True
        return "", _audit([])

    monkeypatch.setattr(runner, "_summarize_topic", fake)

    topics, info, audits = asyncio.run(runner._roll_topics(_run(), _ctx(40), agent))

    assert called is False
    assert topics == []
    assert audits == []
    assert info["reason"] == "below_threshold"
    assert info["topic_index"] == 1
    assert info["end_segment"] == 5
    assert topic_through(state) == 0

def test_roll_topics_five_segments_creates_one_topic(monkeypatch) -> None:
    runner = _runner()
    state = AgentState()
    set_segment_through(state, 50)
    agent = SimpleNamespace(state=state)
    seen: list[list[int]] = []

    async def fake(segments, _ctx):
        seen.append([int(item["segment_index"]) for item in segments])
        return "主题一正文", _audit([1, 2, 3, 4, 5])

    monkeypatch.setattr(runner, "_summarize_topic", fake)
    monkeypatch.setattr(
        runner,
        "_load_segment_rows_by_index",
        lambda _tenant, _user, _conv, indexes: _rows(1, 5),
    )

    topics, info, audits = asyncio.run(runner._roll_topics(_run(), _ctx(50), agent))

    assert seen == [[1, 2, 3, 4, 5]]
    assert info["reason"] == "ok"
    assert info["triggered"] is True
    assert len(topics) == 1
    topic = topics[0]
    assert topic.topic_index == 1
    assert topic.start_segment == 1
    assert topic.end_segment == 5
    assert topic.start_turn == 1
    assert topic.end_turn == 50
    assert topic.source_segment_indexes == [1, 2, 3, 4, 5]
    assert topic.source_segment_versions == {1: 1, 2: 1, 3: 1, 4: 1, 5: 1}
    assert topic_summary_body(topic.summary) == "主题一正文"
    assert topic_through(state) == 5
    assert TOPIC_FAILED_KEY not in state.middle_context
    assert len(audits) == 1
    assert info["calls"] == 1

def test_roll_topics_missing_segments_blocks_cursor(monkeypatch) -> None:
    runner = _runner()
    state = AgentState()
    set_segment_through(state, 50)
    agent = SimpleNamespace(state=state)
    called = False

    async def fake(*_args, **_kwargs):
        nonlocal called
        called = True
        return "x", _audit([1, 2, 3, 4, 5])

    monkeypatch.setattr(runner, "_summarize_topic", fake)
    monkeypatch.setattr(
        runner,
        "_load_segment_rows_by_index",
        lambda _tenant, _user, _conv, indexes: _rows(1, 4),
    )

    topics, info, audits = asyncio.run(runner._roll_topics(_run(), _ctx(50), agent))

    assert called is False
    assert topics == []
    assert audits == []
    assert info["reason"] == "missing_segments"
    assert "missing=[5]" in info["error"]
    assert topic_through(state) == 0
    assert state.middle_context[TOPIC_FAILED_KEY] == [5]
    assert state.middle_context[TOPIC_ERROR_KEY] == "missing_segments"

def test_roll_topics_llm_failure_keeps_cursor(monkeypatch) -> None:
    runner = _runner()
    state = AgentState()
    set_segment_through(state, 50)
    agent = SimpleNamespace(state=state)

    async def fake(_segments, _ctx):
        return "", _audit([1, 2, 3, 4, 5], status="error")

    monkeypatch.setattr(runner, "_summarize_topic", fake)
    monkeypatch.setattr(
        runner,
        "_load_segment_rows_by_index",
        lambda _tenant, _user, _conv, indexes: _rows(1, 5),
    )

    topics, info, audits = asyncio.run(runner._roll_topics(_run(), _ctx(50), agent))

    assert topics == []
    assert info["reason"] == "summary_failed"
    assert info["error"] == "error"
    assert topic_through(state) == 0
    assert state.middle_context[TOPIC_FAILED_KEY] == [1, 2, 3, 4, 5]
    assert len(audits) == 1

def test_rebuild_topics_keeps_child_segment_references(monkeypatch) -> None:
    runner = _runner()
    state = AgentState()
    agent = SimpleNamespace(state=state)
    row = {
        "topic_index": 2,
        "start_segment": 6,
        "end_segment": 10,
        "start_turn": 51,
        "end_turn": 100,
    }

    async def fake(segments, _ctx):
        assert [item["segment_index"] for item in segments] == [6, 7, 8, 9, 10]
        return "新主题正文", _audit([6, 7, 8, 9, 10])

    monkeypatch.setattr(runner, "_summarize_topic", fake)
    monkeypatch.setattr(
        runner,
        "_load_topic_rebuild_rows",
        lambda _tenant, _user, _conv, limit: [row],
    )
    monkeypatch.setattr(
        runner,
        "_load_segment_rows_by_index",
        lambda _tenant, _user, _conv, indexes: _rows(6, 10, version=3),
    )

    topics, info, audits = asyncio.run(runner._rebuild_topics(_run(), _ctx(100), agent))

    assert info["reason"] == "ok"
    assert info["rebuilt"] == [2]
    assert len(topics) == 1
    topic = topics[0]
    assert topic.topic_index == 2
    assert topic.source_segment_indexes == [6, 7, 8, 9, 10]
    assert topic.source_segment_versions == {6: 3, 7: 3, 8: 3, 9: 3, 10: 3}
    assert topic_summary_body(topic.summary) == "新主题正文"
    assert len(audits) == 1

def _fake_model(text: str, capture: list[object] | None = None):
    class FakeModel:
        async def __call__(self, messages):
            if capture is not None:
                capture.append(messages)
            return SimpleNamespace(
                content=[SimpleNamespace(type="text", text=text)],
                usage=SimpleNamespace(input_tokens=30, output_tokens=10),
                finished_reason="completed",
            )

    return FakeModel()

def test_refresh_overview_accepts_topic_summary(monkeypatch) -> None:
    runner = _runner()
    state = AgentState()
    state.summary = wrap_summary("旧总览", [{"turn": 1}, {"turn": 50}])
    agent = SimpleNamespace(state=state)
    prompts: list[object] = []
    monkeypatch.setattr(
        runner, "_model", lambda **_kwargs: _fake_model("新总览", prompts)
    )
    topic = TopicSummaryDraft(
        topic_index=2,
        start_segment=6,
        end_segment=10,
        start_turn=51,
        end_turn=100,
        summary=wrap_topic_summary("新主题正文", 6, 10, 51, 100),
        source_segment_indexes=[6, 7, 8, 9, 10],
        source_segment_versions={6: 1, 7: 1, 8: 1, 9: 1, 10: 1},
    )

    info, audits = asyncio.run(
        runner._refresh_overview(
            _run(),
            _ctx(100),
            agent,
            new_segments=[],
            topics=[topic],
        )
    )

    assert info["reason"] == "ok"
    assert info["through_turn"] == 100
    assert info["overview_version"] == 1
    assert summary_range(state.summary) == (1, 100)
    assert len(audits) == 1
    prompt_text = str(prompts[0][1].content)
    assert "新增主题摘要" in prompt_text
    assert "新主题正文" in prompt_text
    assert "旧总览" in prompt_text

def test_refresh_overview_keeps_trailing_segments_after_topic(monkeypatch) -> None:
    runner = _runner()
    state = AgentState()
    state.summary = wrap_summary("旧总览", [{"turn": 1}, {"turn": 50}])
    agent = SimpleNamespace(state=state)
    prompts: list[object] = []
    monkeypatch.setattr(
        runner, "_model", lambda **_kwargs: _fake_model("新总览", prompts)
    )
    topic = TopicSummaryDraft(
        topic_index=1,
        start_segment=1,
        end_segment=5,
        start_turn=1,
        end_turn=50,
        summary=wrap_topic_summary("主题正文", 1, 5, 1, 50),
    )
    trailing = TopicSummaryDraft  # keep import used and type local
    from agent_service.memory.summary_segments import SummarySegmentDraft

    segment = SummarySegmentDraft(
        segment_index=6,
        start_turn=51,
        end_turn=60,
        summary=wrap_summary("阶段正文", [{"turn": 51}, {"turn": 60}]),
    )

    info, _audits = asyncio.run(
        runner._refresh_overview(
            _run(),
            _ctx(60),
            agent,
            new_segments=[segment],
            topics=[topic],
        )
    )

    assert info["reason"] == "ok"
    prompt_text = str(prompts[0][1].content)
    assert "主题正文" in prompt_text
    assert "阶段正文" in prompt_text
    assert trailing is TopicSummaryDraft