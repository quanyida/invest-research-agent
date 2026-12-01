# -*- coding: utf-8 -*-
"""分段摘要与总览摘要的运行时行为（不依赖真实 LLM / PG）。"""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

from agentscope.message import AssistantMsg, UserMsg
from agentscope.state import AgentState

from agent_service.agents.agentscope_runtime import AgentScopeRunner
from agent_service.agents.budget import Budget
from agent_service.memory.agent_state_store import (
    OVERVIEW_FAILED_KEY,
    SEGMENT_ERROR_KEY,
    SEGMENT_FAILED_KEY,
    ensure_segment_cursor,
    overview_version,
    segment_through,
)
from agent_service.memory.history_context import (
    summary_body,
    summary_range,
    wrap_segment_summary,
    wrap_summary,
)
from agent_service.memory.summary_segments import SummarySegmentDraft


def _runner(**overrides: object) -> AgentScopeRunner:
    runner = object.__new__(AgentScopeRunner)
    values = {
        "history_turns": 2,
        "memory_segments_enabled": True,
        "memory_segment_turns": 10,
        "memory_segment_max_chars": 6000,
        "memory_overview_max_chars": 2000,
        "memory_segment_timeout_seconds": 45.0,
        "memory_overview_timeout_seconds": 45.0,
        "llm_model": "test-model",
        "agent_state_save": True,
    }
    values.update(overrides)
    runner.settings = SimpleNamespace(**values)
    return runner


def _ctx(turn: int) -> SimpleNamespace:
    return SimpleNamespace(
        turn=turn,
        budget=Budget(timeout_seconds=120, max_tools=0, max_models=40),
    )


def _run(question: str = "q") -> SimpleNamespace:
    return SimpleNamespace(
        question=question,
        conversation_id="conv",
        run_id="run",
        message_id="msg",
    )


def _context(turns: list[int]) -> list[object]:
    messages: list[object] = []
    for turn in turns:
        messages.append(
            UserMsg(name="user", content=f"q{turn}", metadata={"turn": turn})
        )
        messages.append(
            AssistantMsg(
                name="assistant",
                content=f"a{turn}",
                metadata={"turn": turn},
            )
        )
    return messages


def _audit(
    covered: list[int],
    *,
    failed: list[int] | None = None,
    complete: bool = True,
    calls: int = 1,
) -> dict[str, object]:
    return {
        "kind": "llm",
        "purpose": "memory_segment_summary",
        "calls": calls,
        "prompt_tokens": 10 * calls,
        "completion_tokens": 5 * calls,
        "covered_turns": list(covered),
        "failed_turns": list(failed or []),
        "complete": complete,
    }


def _segment(start: int, end: int) -> SummarySegmentDraft:
    return SummarySegmentDraft(
        segment_index=(start - 1) // 10 + 1,
        start_turn=start,
        end_turn=end,
        summary=wrap_segment_summary(f"段{start}-{end}", start, end),
    )


def test_roll_segments_below_threshold_skips_llm(monkeypatch) -> None:
    runner = _runner()
    state = AgentState()
    state.context = _context([1, 2, 3, 4, 5, 6, 7, 8, 9])
    agent = SimpleNamespace(state=state)
    called = False

    async def fake(*_args, **_kwargs):
        nonlocal called
        called = True
        return "", _audit([])

    monkeypatch.setattr(runner, "_summarize_segment", fake)

    segments, info, audits = asyncio.run(
        runner._roll_segments(_run(), _ctx(9), agent, answer="a9")
    )

    assert called is False
    assert segments == []
    assert audits == []
    assert info["reason"] == "below_threshold"
    assert info["triggered"] is False
    assert segment_through(state) == 0


def test_roll_segments_ten_turns_creates_one_segment(monkeypatch) -> None:
    runner = _runner()
    state = AgentState()
    state.context = _context(list(range(1, 11)))
    agent = SimpleNamespace(state=state)
    seen: list[dict[str, int]] = []

    async def fake(turns, _ctx, *, start_turn, end_turn, prior_tail=""):
        seen.append(
            {
                "start": start_turn,
                "end": end_turn,
                "first": int(turns[0]["turn"]),
                "last": int(turns[-1]["turn"]),
            }
        )
        return (
            wrap_segment_summary("阶段一正文", start_turn, end_turn),
            _audit(list(range(start_turn, end_turn + 1))),
        )

    monkeypatch.setattr(runner, "_summarize_segment", fake)

    segments, info, audits = asyncio.run(
        runner._roll_segments(_run(), _ctx(10), agent, answer="a10")
    )

    assert seen == [{"start": 1, "end": 10, "first": 1, "last": 10}]
    assert info["reason"] == "ok"
    assert info["triggered"] is True
    assert len(segments) == 1
    assert segments[0].segment_index == 1
    assert segments[0].start_turn == 1
    assert segments[0].end_turn == 10
    assert segments[0].summary == wrap_segment_summary("阶段一正文", 1, 10)
    assert segment_through(state) == 10
    assert SEGMENT_FAILED_KEY not in state.middle_context
    assert len(audits) == 1
    assert info["calls"] == 1


def test_roll_segments_twenty_turns_creates_two_segments(monkeypatch) -> None:
    runner = _runner()
    state = AgentState()
    agent = SimpleNamespace(state=state)
    windows: list[tuple[int, int]] = []

    async def fake(_turns, _ctx, *, start_turn, end_turn, prior_tail=""):
        windows.append((start_turn, end_turn))
        return (
            wrap_segment_summary(f"段{start_turn}", start_turn, end_turn),
            _audit(list(range(start_turn, end_turn + 1))),
        )

    monkeypatch.setattr(runner, "_summarize_segment", fake)

    state.context = _context(list(range(1, 11)))
    first, first_info, _ = asyncio.run(
        runner._roll_segments(_run(), _ctx(10), agent, answer="a10")
    )
    state.context = _context(list(range(11, 21)))
    second, second_info, _ = asyncio.run(
        runner._roll_segments(_run(), _ctx(20), agent, answer="a20")
    )

    assert windows == [(1, 10), (11, 20)]
    assert [item.segment_index for item in first + second] == [1, 2]
    assert [item.start_turn for item in first + second] == [1, 11]
    assert first_info["reason"] == "ok"
    assert second_info["reason"] == "ok"
    assert segment_through(state) == 20


def test_roll_segments_does_not_recompress_after_success(monkeypatch) -> None:
    runner = _runner()
    state = AgentState()
    state.context = _context(list(range(1, 11)))
    agent = SimpleNamespace(state=state)
    calls: list[tuple[int, int]] = []

    async def fake(_turns, _ctx, *, start_turn, end_turn, prior_tail=""):
        calls.append((start_turn, end_turn))
        return (
            wrap_segment_summary("阶段一", start_turn, end_turn),
            _audit(list(range(start_turn, end_turn + 1))),
        )

    monkeypatch.setattr(runner, "_summarize_segment", fake)

    asyncio.run(runner._roll_segments(_run(), _ctx(10), agent, answer="a10"))
    first_summary = state.context[0]

    _segments, info, _audits = asyncio.run(
        runner._roll_segments(_run(), _ctx(10), agent, answer="a10")
    )

    assert calls == [(1, 10)]
    assert info["reason"] == "below_threshold"
    assert state.context[0] is first_summary
    assert segment_through(state) == 10


def test_roll_segments_failure_does_not_advance_cursor(monkeypatch) -> None:
    runner = _runner()
    state = AgentState()
    state.context = _context(list(range(1, 11)))
    agent = SimpleNamespace(state=state)

    async def fake(_turns, _ctx, *, start_turn, end_turn, prior_tail=""):
        return "", _audit([1, 2], failed=[3], complete=False)

    monkeypatch.setattr(runner, "_summarize_segment", fake)

    segments, info, audits = asyncio.run(
        runner._roll_segments(_run(), _ctx(10), agent, answer="a10")
    )

    assert segments == []
    assert info["reason"] == "summary_incomplete"
    assert segment_through(state) == 0
    assert state.middle_context[SEGMENT_FAILED_KEY] == list(range(1, 11))
    assert state.middle_context[SEGMENT_ERROR_KEY]
    assert len(state.context) == 20
    assert len(audits) == 1


def test_roll_segments_blocks_on_missing_turns(monkeypatch) -> None:
    runner = _runner()
    state = AgentState()
    state.context = _context([1, 2, 4, 5, 6, 7, 8, 9, 10])
    agent = SimpleNamespace(state=state)
    called = False

    async def fake(*_args, **_kwargs):
        nonlocal called
        called = True
        return "", _audit([])

    monkeypatch.setattr(runner, "_summarize_segment", fake)

    segments, info, audits = asyncio.run(
        runner._roll_segments(_run(), _ctx(10), agent, answer="a10")
    )

    assert called is False
    assert segments == []
    assert audits == []
    assert info["reason"] == "missing_turns"
    assert info["failed_turns"] == [3]
    assert segment_through(state) == 0
    assert state.middle_context[SEGMENT_FAILED_KEY] == [3]


def test_roll_segments_excludes_incomplete_current_turn(monkeypatch) -> None:
    runner = _runner()
    state = AgentState()
    state.context = _context(list(range(1, 10)))
    agent = SimpleNamespace(state=state)
    called = False

    async def fake(*_args, **_kwargs):
        nonlocal called
        called = True
        return "", _audit([])

    monkeypatch.setattr(runner, "_summarize_segment", fake)

    _segments, info, _audits = asyncio.run(
        runner._roll_segments(
            _run(),
            _ctx(10),
            agent,
            answer="a10",
            include_current=False,
        )
    )

    assert called is False
    assert info["reason"] == "missing_turns"
    assert info["failed_turns"] == [10]
    assert segment_through(state) == 0


def test_roll_segments_includes_completed_current_turn(monkeypatch) -> None:
    runner = _runner()
    state = AgentState()
    state.context = _context(list(range(1, 10)))
    agent = SimpleNamespace(state=state)
    seen: list[list[int]] = []

    async def fake(turns, _ctx, *, start_turn, end_turn, prior_tail=""):
        seen.append([int(item["turn"]) for item in turns])
        return (
            wrap_segment_summary("阶段一", start_turn, end_turn),
            _audit(list(range(start_turn, end_turn + 1))),
        )

    monkeypatch.setattr(runner, "_summarize_segment", fake)

    segments, info, _audits = asyncio.run(
        runner._roll_segments(
            _run(),
            _ctx(10),
            agent,
            answer="a10",
            include_current=True,
        )
    )

    assert seen == [list(range(1, 11))]
    assert info["reason"] == "ok"
    assert len(segments) == 1
    assert segment_through(state) == 10


def test_roll_segments_retry_reuses_segment_index(monkeypatch) -> None:
    runner = _runner()
    state = AgentState()
    state.context = _context(list(range(1, 11)))
    agent = SimpleNamespace(state=state)
    attempts: list[list[int]] = []

    async def fake(turns, _ctx, *, start_turn, end_turn, prior_tail=""):
        attempts.append([int(item["turn"]) for item in turns])
        if len(attempts) == 1:
            return "", _audit([1], failed=list(range(2, 11)), complete=False)
        return (
            wrap_segment_summary("阶段一", start_turn, end_turn),
            _audit(list(range(start_turn, end_turn + 1))),
        )

    monkeypatch.setattr(runner, "_summarize_segment", fake)

    asyncio.run(runner._roll_segments(_run(), _ctx(10), agent, answer="a10"))
    assert segment_through(state) == 0
    assert state.middle_context[SEGMENT_FAILED_KEY] == list(range(1, 11))

    segments, info, _audits = asyncio.run(
        runner._roll_segments(_run(), _ctx(10), agent, answer="a10")
    )

    assert attempts == [list(range(1, 11)), list(range(1, 11))]
    assert info["reason"] == "ok"
    assert [item.segment_index for item in segments] == [1]
    assert segment_through(state) == 10
    assert SEGMENT_FAILED_KEY not in state.middle_context


def test_legacy_state_seeds_cursor_from_persisted_floor(monkeypatch) -> None:
    runner = _runner()
    state = AgentState()
    state.context = _context(list(range(11, 21)))
    agent = SimpleNamespace(state=state)

    assert ensure_segment_cursor(state, 20, covered_floor=10) == 10

    async def fake(_turns, _ctx, *, start_turn, end_turn, prior_tail=""):
        return (
            wrap_segment_summary("阶段二", start_turn, end_turn),
            _audit(list(range(start_turn, end_turn + 1))),
        )

    monkeypatch.setattr(runner, "_summarize_segment", fake)

    segments, info, _audits = asyncio.run(
        runner._roll_segments(_run(), _ctx(20), agent, answer="a20")
    )

    assert info["reason"] == "ok"
    assert [item.segment_index for item in segments] == [2]
    assert [item.start_turn for item in segments] == [11]
    assert segment_through(state) == 20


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


def test_refresh_overview_incrementally_merges_new_segment(monkeypatch) -> None:
    runner = _runner()
    state = AgentState()
    state.summary = wrap_summary("旧总览", [{"turn": 1}, {"turn": 10}])
    agent = SimpleNamespace(state=state)
    prompts: list[object] = []
    monkeypatch.setattr(
        runner, "_model", lambda **_kwargs: _fake_model("新总览", prompts)
    )

    info, audits = asyncio.run(
        runner._refresh_overview(
            _run(),
            _ctx(20),
            agent,
            new_segments=[_segment(11, 20)],
        )
    )

    assert info["reason"] == "ok"
    assert info["overview_version"] == 1
    assert info["through_turn"] == 20
    assert summary_body(state.summary) == "新总览"
    assert summary_range(state.summary) == (1, 20)
    assert overview_version(state) == 1
    assert len(audits) == 1
    assert audits[0]["purpose"] == "overview_summary"
    prompt_text = str(prompts[0][1].content)
    assert "旧总览" in prompt_text
    assert "段11-20" in prompt_text


def test_refresh_overview_failure_keeps_previous_overview(monkeypatch) -> None:
    runner = _runner()
    state = AgentState()
    state.summary = wrap_summary("旧总览", [{"turn": 1}, {"turn": 10}])
    agent = SimpleNamespace(state=state)

    class BoomModel:
        async def __call__(self, _messages):
            raise RuntimeError("llm down")

    monkeypatch.setattr(runner, "_model", lambda **_kwargs: BoomModel())

    info, audits = asyncio.run(
        runner._refresh_overview(
            _run(),
            _ctx(20),
            agent,
            new_segments=[_segment(11, 20)],
        )
    )

    assert info["reason"] == "overview_error"
    assert info["error"] == "error"
    assert summary_body(state.summary) == "旧总览"
    assert overview_version(state) == 0
    assert state.middle_context[OVERVIEW_FAILED_KEY] == [20]
    assert len(audits) == 1
    assert audits[0]["status"] == "error"


def test_refresh_overview_skips_without_new_segments(monkeypatch) -> None:
    runner = _runner()
    state = AgentState()
    state.summary = wrap_summary("旧总览", [{"turn": 1}, {"turn": 10}])
    agent = SimpleNamespace(state=state)

    def boom(**_kwargs):
        raise AssertionError("no model call expected")

    monkeypatch.setattr(runner, "_model", boom)

    info, audits = asyncio.run(
        runner._refresh_overview(_run(), _ctx(10), agent, new_segments=[])
    )

    assert info["reason"] == "no_segments"
    assert audits == []
    assert summary_body(state.summary) == "旧总览"
    assert overview_version(state) == 0
