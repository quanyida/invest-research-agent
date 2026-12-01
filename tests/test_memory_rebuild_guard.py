# -*- coding: utf-8 -*-
"""记忆重建失败时保留旧 AgentState，并在下一轮重试。"""
from __future__ import annotations

import asyncio
import uuid
from types import SimpleNamespace

from agentscope.state import AgentState

from agent_service.agents import agentscope_runtime
from agent_service.memory.agent_state_store import (
    detect_gap,
    mark_rebuild_pending,
    rebuild_pending,
    record_saved_turn,
    reset_turn_marks,
)

TURNS = [
    {"turn": 1, "question": "q1", "answer": "a1"},
    {"turn": 2, "question": "q2", "answer": "a2"},
]

class _OkStore:
    def serialize(self, state):
        return {"schema_version": 1, "state": state.model_dump(mode="json")}

def _run(history=None):
    return SimpleNamespace(
        tenant_id=uuid.uuid4(),
        user_id=uuid.uuid4(),
        conversation_id=uuid.uuid4(),
        request_id=uuid.uuid4(),
        message_id=uuid.uuid4(),
        question="q",
        run_id=None,
        worker_id=None,
        attempt=None,
        history=list(history or []),
    )

def _runner(history_turns=1):
    runner = object.__new__(agentscope_runtime.AgentScopeRunner)
    runner.settings = SimpleNamespace(
        history_turns=history_turns,
        agent_state_save=True,
    )
    return runner

def _ctx(turn=4):
    return SimpleNamespace(
        turn=turn,
        budget=SimpleNamespace(
            expired=lambda: False,
            elapsed_ms=lambda: 12,
            remaining=lambda: 100.0,
        ),
    )

def _persist(runner, agent, store, *, meta, state_version):
    return asyncio.run(
        runner._persist(
            _run(),
            _ctx(),
            answer="answer",
            status="done",
            meta=meta,
            evidences=[],
            tool_audits=[],
            llm_audits=[],
            usage={},
            agent=agent,
            state_version=state_version,
            state_store=store,
            memory_epoch=0,
        )
    )

def test_history_unavailable_marks_rebuild_failed(monkeypatch):
    def boom(*_args, **_kwargs):
        raise RuntimeError("history service down")

    monkeypatch.setattr(agentscope_runtime, "load_history_turns", boom)

    _, _, info = asyncio.run(_runner()._rebuild_state(_run(), _ctx(), []))

    assert info["history_source"] == "unavailable"
    assert info["rebuild_failed"] is True

def test_run_history_fallback_stays_incomplete(monkeypatch):
    def boom(*_args, **_kwargs):
        raise RuntimeError("history service down")

    monkeypatch.setattr(agentscope_runtime, "load_history_turns", boom)

    _, _, info = asyncio.run(
        _runner()._rebuild_state(
            _run([{"role": "user", "content": "旧问题"}]),
            _ctx(),
            [],
        )
    )

    assert info["history_source"] == "run_history"
    assert info["history_complete"] is False
    assert info["rebuild_failed"] is True
    assert "history_run_fallback" in info["rebuild_errors"]

def test_summary_failure_marks_rebuild_failed(monkeypatch):
    monkeypatch.setattr(
        agentscope_runtime, "load_history_turns", lambda *a, **k: list(TURNS)
    )
    runner = _runner(history_turns=1)

    async def boom(_turns, _ctx):
        raise RuntimeError("summary failed")

    runner._summarize_history = boom

    _, _, info = asyncio.run(runner._rebuild_state(_run(), _ctx(), []))

    assert info["summary_skipped"] is True
    assert info["rebuild_failed"] is True

def test_pending_marker_forces_rebuild_and_is_cleared():
    state = AgentState(session_id="s")

    mark_rebuild_pending(state, 3)

    assert rebuild_pending(state) is True
    assert detect_gap(state, 4) == [1, 2, 3]

    record_saved_turn(state, 3)
    assert detect_gap(state, 4) == [1, 2]

    reset_turn_marks(state, 4)
    assert rebuild_pending(state) is False

def test_persist_skips_state_when_rebuild_failed_and_version_exists(monkeypatch):
    captured = {}

    def fake_persist_turn(**kwargs):
        captured.update(kwargs)
        return True, False

    monkeypatch.setattr(agentscope_runtime, "persist_turn", fake_persist_turn)
    agent = SimpleNamespace(state=AgentState(session_id="s"))

    saved, skipped, _ = _persist(
        _runner(),
        agent,
        _OkStore(),
        meta={"agent_state_rebuild_failed": True},
        state_version=5,
    )

    assert saved is True
    assert skipped is True
    assert captured["agent_state"] is None
    assert captured["agent_state_version"] is None
    assert captured["meta"]["agent_state_skip_reason"] == "rebuild_failed"

def test_persist_keeps_pending_marker_when_no_old_state(monkeypatch):
    captured = {}

    def fake_persist_turn(**kwargs):
        captured.update(kwargs)
        return True, False

    monkeypatch.setattr(agentscope_runtime, "persist_turn", fake_persist_turn)
    agent = SimpleNamespace(state=AgentState(session_id="s"))
    mark_rebuild_pending(agent.state, 3)

    _, skipped, _ = _persist(
        _runner(),
        agent,
        _OkStore(),
        meta={"agent_state_rebuild_failed": True},
        state_version=0,
    )

    assert skipped is False
    assert captured["agent_state"] is not None
    assert captured["agent_state_version"] == 0
    assert rebuild_pending(agent.state) is True

def test_complete_rebuild_is_not_failed(monkeypatch):
    monkeypatch.setattr(
        agentscope_runtime, "load_history_turns", lambda *a, **k: list(TURNS)
    )
    runner = _runner(history_turns=1)

    async def summary(_turns, _ctx):
        return "summary", {"calls": 1, "covered_turns": [1], "failed_turns": []}

    runner._summarize_history = summary

    _, _, info = asyncio.run(runner._rebuild_state(_run(), _ctx(), []))

    assert info["history_complete"] is True
    assert info["summary_complete"] is True
    assert info["summary_turns"] == [1]
    assert info["rebuild_failed"] is False
    assert info["rebuild_errors"] == []


def test_partial_summary_marks_rebuild_failed(monkeypatch):
    monkeypatch.setattr(
        agentscope_runtime, "load_history_turns", lambda *a, **k: list(TURNS)
    )
    runner = _runner(history_turns=1)

    async def summary(_turns, _ctx):
        return "summary", {"calls": 1, "covered_turns": [1], "failed_turns": [1]}

    runner._summarize_history = summary

    _, _, info = asyncio.run(runner._rebuild_state(_run(), _ctx(), []))

    assert info["summary_complete"] is False
    assert info["rebuild_failed"] is True
    assert "summary_partial" in info["rebuild_errors"]


def test_uncovered_early_turns_mark_rebuild_failed(monkeypatch):
    monkeypatch.setattr(
        agentscope_runtime, "load_history_turns", lambda *a, **k: list(TURNS)
    )
    runner = _runner(history_turns=1)

    async def summary(_turns, _ctx):
        return "summary", {"calls": 1, "covered_turns": [], "failed_turns": []}

    runner._summarize_history = summary

    _, _, info = asyncio.run(runner._rebuild_state(_run(), _ctx(), []))

    assert info["summary_dropped_turns"] == [1]
    assert info["rebuild_failed"] is True
    assert "summary_dropped" in info["rebuild_errors"]


def test_budget_exhaustion_marks_rebuild_failed(monkeypatch):
    monkeypatch.setattr(
        agentscope_runtime, "load_history_turns", lambda *a, **k: list(TURNS)
    )
    runner = _runner(history_turns=1)
    ctx = SimpleNamespace(
        turn=4,
        budget=SimpleNamespace(
            expired=lambda: True,
            remaining=lambda: 0.0,
            elapsed_ms=lambda: 1,
            take_model=lambda: None,
        ),
    )

    _, _, info = asyncio.run(runner._rebuild_state(_run(), ctx, []))

    assert info["summary_skipped"] is True
    assert info["rebuild_failed"] is True
    assert "budget" in info["rebuild_errors"]


def test_truncated_history_marks_rebuild_failed(monkeypatch):
    from agent_service.clients.history_client import HistoryTurnsResult

    monkeypatch.setattr(
        agentscope_runtime,
        "load_history_turns",
        lambda *a, **k: HistoryTurnsResult(turns=list(TURNS), complete=False, pages=20),
    )
    runner = _runner(history_turns=1)

    async def summary(_turns, _ctx):
        return "summary", {"calls": 1, "covered_turns": [1], "failed_turns": []}

    runner._summarize_history = summary

    _, _, info = asyncio.run(runner._rebuild_state(_run(), _ctx(), []))

    assert info["history_complete"] is False
    assert info["rebuild_failed"] is True
    assert "history_truncated" in info["rebuild_errors"]


def test_summarize_history_marks_unrendered_turns_failed(monkeypatch):
    runner = _runner()
    runner.settings = SimpleNamespace(llm_model="test-model")
    ctx = SimpleNamespace(
        budget=SimpleNamespace(
            remaining=lambda: 100.0,
            take_model=lambda: None,
        )
    )
    monkeypatch.setattr(
        agentscope_runtime,
        "render_summary_input",
        lambda _chunk: ("rendered", [1]),
    )

    class FakeModel:
        async def __call__(self, _messages):
            return SimpleNamespace(
                content=[SimpleNamespace(type="text", text="第1轮：要点")],
                usage=SimpleNamespace(input_tokens=10, output_tokens=5),
                finished_reason="completed",
            )

    monkeypatch.setattr(runner, "_model", lambda **_kwargs: FakeModel())

    summary, audit = asyncio.run(runner._summarize_history(list(TURNS), ctx))

    assert summary
    assert audit["covered_turns"] == [1]
    assert audit["failed_turns"] == [2]
    assert audit["complete"] is False