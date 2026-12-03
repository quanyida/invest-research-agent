# -*- coding: utf-8 -*-
"""记忆队列指标：积压、最老等待、各模块水位差与 Worker 计数。"""
from __future__ import annotations

from agent_service.memory import metrics


class _Rows:
    def __init__(self, rows):
        self._rows = rows

    def mappings(self):
        return self

    def first(self):
        return self._rows[0] if self._rows else None

    def all(self):
        return list(self._rows)


class _DB:
    def __init__(self, rows):
        self.rows = rows
        self.calls: list[tuple[str, dict]] = []

    def execute(self, sql, params=None):
        self.calls.append((str(sql), dict(params or {})))
        return _Rows(self.rows)


def test_queue_metrics_reports_backlog_and_oldest_wait():
    db = _DB(
        [
            {
                "pending": 7,
                "oldest_wait_seconds": 312.46,
                "in_flight": 2,
                "expired_leases": 1,
            }
        ]
    )

    data = metrics.queue_metrics(db)

    assert data == {
        "pending": 7,
        "oldest_wait_seconds": 312.5,
        "in_flight": 2,
        "expired_leases": 1,
    }


def test_conversation_lag_keeps_units_separate():
    db = _DB(
        [
            {
                "conversation_id": "c-1",
                "last_task_turn": 100,
                "item_through_turn": 95,
                "segment_through": 80,
                "topic_through_segment": 8,
                "overview_covered_turn": 90,
                "segment_total": 12,
            }
        ]
    )

    lag = metrics.conversation_lag(db, "c-1")

    # 轮次差与段差各自计算，不做跨单位相减。
    assert lag.item_lag_turns == 5
    assert lag.segment_lag_turns == 15
    assert lag.topic_lag_segments == 4
    assert lag.overview_lag_turns == 10
    assert lag.behind is True  # 主题落后 4 段，超过 3 段阈值


def test_conversation_lag_is_not_behind_when_everything_is_current():
    db = _DB(
        [
            {
                "conversation_id": "c-2",
                "last_task_turn": 100,
                "item_through_turn": 100,
                "segment_through": 100,
                "topic_through_segment": 10,
                "overview_covered_turn": 100,
                "segment_total": 10,
            }
        ]
    )

    lag = metrics.conversation_lag(db, "c-2")

    assert lag.behind is False
    assert lag.as_dict()["item_lag_turns"] == 0


def test_conversation_lag_missing_cursor_returns_none():
    assert metrics.conversation_lag(_DB([]), "missing") is None


def test_conversations_behind_orders_by_worst_segment_lag():
    db = _DB([{"conversation_id": "c-3", "last_task_turn": 80}])

    rows = metrics.conversations_behind(db, turns=30, limit=5)

    assert rows[0]["conversation_id"] == "c-3"
    assert db.calls[0][1] == {"turns": 30, "limit": 5}


def test_worker_counters_split_outcomes():
    counters = metrics.WorkerCounters()

    counters.observe("ok", 1.0)
    counters.observe("partial", 3.0, reason="budget_expired")
    counters.observe("deferred", 0.5, reason="history_incomplete")
    counters.observe("failed", 2.0)

    data = counters.as_dict()
    assert data["started"] == 4
    assert data["succeeded"] == 1
    assert data["partial"] == 1
    assert data["deferred"] == 1
    assert data["failed"] == 1
    assert data["max_seconds"] == 3.0
    assert data["average_seconds"] == 1.625
