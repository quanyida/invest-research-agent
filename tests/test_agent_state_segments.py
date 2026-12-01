# -*- coding: utf-8 -*-
"""AgentState 中的阶段游标、总览版本与失败记录。"""
from __future__ import annotations

from agentscope.state import AgentState

from agent_service.memory.agent_state_store import (
    OVERVIEW_ERROR_KEY,
    OVERVIEW_FAILED_KEY,
    OVERVIEW_VERSION_KEY,
    SEGMENT_ERROR_KEY,
    SEGMENT_FAILED_KEY,
    SEGMENT_THROUGH_KEY,
    bump_overview_version,
    clear_overview_failure,
    clear_segment_failure,
    ensure_segment_cursor,
    mark_overview_failure,
    mark_segment_failure,
    overview_version,
    segment_through,
    set_segment_through,
)


def test_ensure_segment_cursor_defaults_to_zero():
    state = AgentState()
    assert ensure_segment_cursor(state, 12) == 0
    assert state.middle_context[SEGMENT_THROUGH_KEY] == 0


def test_ensure_segment_cursor_uses_persisted_floor():
    state = AgentState()
    assert ensure_segment_cursor(state, 35, covered_floor=20) == 20
    assert segment_through(state) == 20


def test_ensure_segment_cursor_never_exceeds_current_turn():
    state = AgentState()
    assert ensure_segment_cursor(state, 8, covered_floor=20) == 8


def test_ensure_segment_cursor_keeps_existing_value():
    state = AgentState()
    set_segment_through(state, 30)
    assert ensure_segment_cursor(state, 50, covered_floor=10) == 30


def test_set_segment_through_is_monotonic():
    state = AgentState()
    assert set_segment_through(state, 10) == 10
    assert set_segment_through(state, 4) == 10
    assert segment_through(state) == 10


def test_overview_version_bumps_starting_at_one():
    state = AgentState()
    assert overview_version(state) == 0
    assert bump_overview_version(state) == 1
    assert bump_overview_version(state) == 2
    assert state.middle_context[OVERVIEW_VERSION_KEY] == 2


def test_segment_failure_is_recorded_and_cleared_without_moving_cursor():
    state = AgentState()
    set_segment_through(state, 10)
    mark_segment_failure(state, [12, 11, 12], "timeout")
    assert state.middle_context[SEGMENT_FAILED_KEY] == [11, 12]
    assert state.middle_context[SEGMENT_ERROR_KEY] == "timeout"
    assert segment_through(state) == 10
    clear_segment_failure(state)
    assert SEGMENT_FAILED_KEY not in state.middle_context
    assert SEGMENT_ERROR_KEY not in state.middle_context


def test_overview_failure_keeps_overview_but_records_error():
    state = AgentState()
    state.summary = "旧总览"
    mark_overview_failure(state, [20], "empty")
    assert state.middle_context[OVERVIEW_FAILED_KEY] == [20]
    assert state.middle_context[OVERVIEW_ERROR_KEY] == "empty"
    assert state.summary == "旧总览"
    clear_overview_failure(state)
    assert "旧总览" == state.summary
