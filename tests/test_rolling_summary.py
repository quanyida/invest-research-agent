from __future__ import annotations

import asyncio
from types import SimpleNamespace

from agentscope.message import AssistantMsg, UserMsg
from agentscope.state import AgentState

from agent_service.agents import agentscope_runtime
from agent_service.agents.agentscope_runtime import AgentScopeRunner
from agent_service.agents.budget import Budget
from agent_service.memory.agent_state_store import (
    SUMMARY_FAILED_KEY,
    SUMMARY_THROUGH_KEY,
    ensure_summary_cursor,
    summary_through,
)
from agent_service.memory.history_context import (
    merge_summary_texts,
    summary_range,
    turns_from_context,
    wrap_summary,
)


def _runner(**overrides: object) -> AgentScopeRunner:
    runner = object.__new__(AgentScopeRunner)
    values = {
        "history_turns": 2,
        "memory_summary_trigger_turns": 2,
        "memory_summary_max_chars": 4000,
        "llm_model": "test-model",
        "agent_state_save": True,
    }
    values.update(overrides)
    runner.settings = SimpleNamespace(**values)
    return runner


def _ctx(turn: int) -> SimpleNamespace:
    return SimpleNamespace(
        turn=turn,
        budget=Budget(timeout_seconds=60, max_tools=0, max_models=20),
    )


def _run(question: str = "q") -> SimpleNamespace:
    return SimpleNamespace(question=question, conversation_id="conv")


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
        "calls": calls,
        "prompt_tokens": 10 * calls,
        "completion_tokens": 5 * calls,
        "covered_turns": list(covered),
        "failed_turns": list(failed or []),
        "complete": complete,
    }


def test_turns_from_context_reads_turn_metadata() -> None:
    turns = turns_from_context(_context([1, 2]), current_turn=2)
    assert [item["turn"] for item in turns] == [1, 2]
    assert turns[1]["question"] == "q2"
    assert turns[1]["answer"] == "a2"


def test_turns_from_context_infers_legacy_turn_numbers() -> None:
    messages = [
        UserMsg(name="user", content="q1"),
        AssistantMsg(name="assistant", content="a1"),
        UserMsg(name="user", content="q2"),
        AssistantMsg(name="assistant", content="a2"),
    ]
    turns = turns_from_context(messages, current_turn=2)
    assert [item["turn"] for item in turns] == [1, 2]


def test_turns_from_context_revision_replaces_answer() -> None:
    messages = [
        UserMsg(name="user", content="q1", metadata={"turn": 1}),
        AssistantMsg(name="assistant", content="old", metadata={"turn": 1}),
        UserMsg(
            name="user",
            content="revise",
            metadata={"turn": 1, "revision": True},
        ),
        AssistantMsg(name="assistant", content="new", metadata={"turn": 1}),
    ]
    turns = turns_from_context(messages, current_turn=1)
    assert len(turns) == 1
    assert turns[0]["question"] == "q1"
    assert turns[0]["answer"] == "new"


def test_summary_range_and_merge_summary_texts() -> None:
    first = wrap_summary("body", [{"turn": 1}, {"turn": 3}])
    assert summary_range(first) == (1, 3)
    merged = merge_summary_texts(
        first,
        wrap_summary("more", [{"turn": 4}, {"turn": 6}]),
    )
    assert summary_range(merged) == (1, 6)


def test_ensure_summary_cursor_prefers_legacy_header() -> None:
    state = AgentState()
    state.summary = wrap_summary("old", [{"turn": 1}, {"turn": 5}])
    assert ensure_summary_cursor(state, 9, oldest_context_turn=6) == 5


def test_ensure_summary_cursor_uses_oldest_context_without_header() -> None:
    state = AgentState()
    state.summary = "plain summary"
    assert ensure_summary_cursor(state, 9, oldest_context_turn=6) == 5


def test_ensure_summary_cursor_defaults_to_zero() -> None:
    state = AgentState()
    assert ensure_summary_cursor(state, 9, oldest_context_turn=1) == 0


def test_roll_summary_below_threshold_skips_llm(monkeypatch) -> None:
    runner = _runner(memory_summary_trigger_turns=10)
    state = AgentState()
    state.context = _context([1, 2, 3, 4, 5])
    agent = SimpleNamespace(state=state)
    called = False

    async def fake(_turns, _ctx):
        nonlocal called
        called = True
        return "", _audit([])

    monkeypatch.setattr(runner, "_summarize_history", fake)

    info, audits = asyncio.run(
        runner._roll_summary(_run(), _ctx(5), agent, answer="a5")
    )

    assert called is False
    assert audits == []
    assert info["reason"] == "below_threshold"
    assert info["triggered"] is False
    assert summary_through(state) == 0


def test_roll_summary_covers_only_eligible_turns(monkeypatch) -> None:
    runner = _runner()
    state = AgentState()
    state.context = _context([1, 2, 3, 4, 5])
    agent = SimpleNamespace(state=state)
    seen: dict[str, list[int]] = {}

    async def fake(turns, _ctx):
        seen["turns"] = [int(item["turn"]) for item in turns]
        return (
            wrap_summary("summary", [{"turn": 1}, {"turn": 3}]),
            _audit([1, 2, 3]),
        )

    monkeypatch.setattr(runner, "_summarize_history", fake)

    info, audits = asyncio.run(
        runner._roll_summary(_run(), _ctx(5), agent, answer="a5")
    )

    assert seen["turns"] == [1, 2, 3]
    assert info["through_turn"] == 3
    assert info["triggered"] is True
    assert len(audits) == 1
    assert summary_through(state) == 3
    assert [m.metadata.get("turn") for m in state.context] == [4, 4, 5, 5]
    assert info["trimmed_messages"] == 6


def test_roll_summary_failure_keeps_cursor_and_context(monkeypatch) -> None:
    runner = _runner()
    state = AgentState()
    state.context = _context([1, 2, 3, 4, 5])
    agent = SimpleNamespace(state=state)

    async def fake(_turns, _ctx):
        return "", _audit([1, 2], failed=[3], complete=False)

    monkeypatch.setattr(runner, "_summarize_history", fake)

    info, audits = asyncio.run(
        runner._roll_summary(_run(), _ctx(5), agent, answer="a5")
    )

    assert info["reason"] == "summary_incomplete"
    assert summary_through(state) == 0
    assert state.summary in ("", [])
    assert len(state.context) == 10
    assert state.middle_context[SUMMARY_FAILED_KEY] == [1, 2, 3]
    assert len(audits) == 1


def test_roll_summary_is_idempotent_after_success(monkeypatch) -> None:
    runner = _runner()
    state = AgentState()
    state.context = _context([1, 2, 3, 4, 5])
    agent = SimpleNamespace(state=state)
    calls: list[list[int]] = []

    async def fake(turns, _ctx):
        calls.append([int(item["turn"]) for item in turns])
        return (
            wrap_summary("summary", [{"turn": 1}, {"turn": 3}]),
            _audit([1, 2, 3]),
        )

    monkeypatch.setattr(runner, "_summarize_history", fake)

    asyncio.run(runner._roll_summary(_run(), _ctx(5), agent, answer="a5"))
    first_summary = state.summary
    asyncio.run(runner._roll_summary(_run(), _ctx(5), agent, answer="a5"))

    assert calls == [[1, 2, 3]]
    assert state.summary == first_summary
    assert state.summary.count("summary") == 1


def test_roll_summary_retries_after_failure_without_duplicates(monkeypatch) -> None:
    runner = _runner()
    state = AgentState()
    state.context = _context([1, 2, 3, 4, 5])
    agent = SimpleNamespace(state=state)
    attempts: list[list[int]] = []

    async def fake(turns, _ctx):
        attempts.append([int(item["turn"]) for item in turns])
        if len(attempts) == 1:
            return "", _audit([1], failed=[2, 3], complete=False)
        return (
            wrap_summary("summary", [{"turn": 1}, {"turn": 3}]),
            _audit([1, 2, 3]),
        )

    monkeypatch.setattr(runner, "_summarize_history", fake)

    asyncio.run(runner._roll_summary(_run(), _ctx(5), agent, answer="a5"))
    assert summary_through(state) == 0

    asyncio.run(runner._roll_summary(_run(), _ctx(5), agent, answer="a5"))
    assert attempts == [[1, 2, 3], [1, 2, 3]]
    assert summary_through(state) == 3
    assert state.summary.count("summary") == 1


def test_roll_summary_recompresses_oversized_summary(monkeypatch) -> None:
    runner = _runner(memory_summary_max_chars=1000)
    state = AgentState()
    state.middle_context[SUMMARY_THROUGH_KEY] = 3
    state.summary = wrap_summary("old" * 600, [{"turn": 1}, {"turn": 3}])
    state.context = _context([4, 5, 6, 7, 8])
    agent = SimpleNamespace(state=state)

    async def fake(_turns, _ctx):
        return (
            wrap_summary("new" * 600, [{"turn": 4}, {"turn": 6}]),
            _audit([4, 5, 6]),
        )

    monkeypatch.setattr(runner, "_summarize_history", fake)

    class FakeModel:
        async def __call__(self, _messages):
            return SimpleNamespace(
                content=[SimpleNamespace(type="text", text="compressed")],
                usage=SimpleNamespace(input_tokens=50, output_tokens=5),
                finished_reason="completed",
            )

    monkeypatch.setattr(runner, "_model", lambda **_kwargs: FakeModel())

    info, audits = asyncio.run(
        runner._roll_summary(_run(), _ctx(8), agent, answer="a8")
    )

    assert info["compressed"] is True
    assert summary_through(state) == 6
    assert summary_range(state.summary) == (1, 6)
    assert len(audits) == 2
    assert state.summary.count("compressed") == 1


def test_roll_summary_never_loads_history(monkeypatch) -> None:
    def boom(*_args, **_kwargs):
        raise AssertionError("history should not be loaded during a normal turn")

    monkeypatch.setattr(agentscope_runtime, "load_history_turns", boom)
    runner = _runner()
    state = AgentState()
    state.context = _context([1, 2, 3, 4, 5])
    agent = SimpleNamespace(state=state)

    async def fake(_turns, _ctx):
        return (
            wrap_summary("summary", [{"turn": 1}, {"turn": 3}]),
            _audit([1, 2, 3]),
        )

    monkeypatch.setattr(runner, "_summarize_history", fake)

    info, _audits = asyncio.run(
        runner._roll_summary(_run(), _ctx(5), agent, answer="a5")
    )
    assert info["through_turn"] == 3