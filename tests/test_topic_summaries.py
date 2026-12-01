# -*- coding: utf-8 -*-
"""三级摘要 L2（主题阶段摘要）的读写原语：版本、幂等、覆盖与失效。"""
from __future__ import annotations

import uuid

import pytest

from agent_service.memory import topic_summaries
from agent_service.memory.topic_summaries import TopicSummaryDraft

TENANT = uuid.UUID("11111111-1111-1111-1111-111111111111")
USER = uuid.UUID("22222222-2222-2222-2222-222222222222")
CONV = uuid.UUID("33333333-3333-3333-3333-333333333333")

class _Mappings:
    def __init__(self, rows):
        self._rows = rows

    def all(self):
        return list(self._rows)

    def first(self):
        return self._rows[0] if self._rows else None

class _Result:
    def __init__(self, rows=None, rowcount=1):
        self._rows = rows
        self.rowcount = rowcount

    def mappings(self):
        return _Mappings(self._rows or [])

    def first(self):
        if self._rows is None:
            return None
        if isinstance(self._rows, list):
            return self._rows[0] if self._rows else None
        return self._rows

class _FakeSession:
    def __init__(self, rows=None, rowcount=1):
        self._rows = rows
        self._rowcount = rowcount
        self.calls = []

    def execute(self, stmt, params=None):
        self.calls.append((str(stmt), dict(params or {})))
        return _Result(self._rows, self._rowcount)

def _draft(**overrides):
    data = dict(
        topic_index=1,
        start_segment=1,
        end_segment=5,
        start_turn=1,
        end_turn=50,
        summary="阶段范围：第1-50轮\n\n一、主题\n半导体",
        source_segment_indexes=[1, 2, 3, 4, 5],
        source_segment_versions={1: 1, 2: 2, 3: 1, 4: 1, 5: 1},
    )
    data.update(overrides)
    return TopicSummaryDraft(**data)

def test_topic_index_for_segment_boundaries():
    assert topic_summaries.topic_index_for_segment(1, 5) == 1
    assert topic_summaries.topic_index_for_segment(5, 5) == 1
    assert topic_summaries.topic_index_for_segment(6, 5) == 2
    assert topic_summaries.topic_index_for_segment(0, 5) == 1
    assert topic_summaries.topic_index_for_segment(3, 0) == 3

def test_topic_bounds_maps_segment_and_turn_ranges():
    assert topic_summaries.topic_bounds(
        1, topic_segments=5, segment_turns=10
    ) == (1, 5, 1, 50)
    assert topic_summaries.topic_bounds(
        2, topic_segments=5, segment_turns=10
    ) == (6, 10, 51, 100)

def test_upsert_topic_uses_conversation_and_index_conflict():
    db = _FakeSession(rowcount=1)
    written = topic_summaries.upsert_topics(db, TENANT, USER, CONV, [_draft()])

    assert written == 1
    sql, params = db.calls[0]
    assert "insert into conversation_topic_summaries" in sql
    assert "on conflict (conversation_id, topic_index)" in sql
    assert "summary_version + 1" in sql
    assert "needs_rebuild = false" in sql
    assert params["tenant_id"] == str(TENANT)
    assert params["user_id"] == str(USER)
    assert params["conversation_id"] == str(CONV)
    assert params["topic_index"] == 1
    assert params["start_segment"] == 1
    assert params["end_segment"] == 5
    assert params["start_turn"] == 1
    assert params["end_turn"] == 50
    assert params["source_segment_indexes"] == "[1, 2, 3, 4, 5]"
    assert params["source_segment_versions"] == '{"1": 1, "2": 2, "3": 1, "4": 1, "5": 1}'

def test_upsert_topic_rejects_invalid_draft():
    db = _FakeSession()
    with pytest.raises(ValueError):
        topic_summaries.upsert_topics(db, TENANT, USER, CONV, [_draft(topic_index=0)])
    with pytest.raises(ValueError):
        topic_summaries.upsert_topics(db, TENANT, USER, CONV, [_draft(start_segment=0)])
    with pytest.raises(ValueError):
        topic_summaries.upsert_topics(
            db, TENANT, USER, CONV, [_draft(start_segment=6, end_segment=5)]
        )
    with pytest.raises(ValueError):
        topic_summaries.upsert_topics(
            db, TENANT, USER, CONV, [_draft(start_turn=51, end_turn=50)]
        )
    with pytest.raises(ValueError):
        topic_summaries.upsert_topics(db, TENANT, USER, CONV, [_draft(summary="   ")])
    assert db.calls == []

def test_topic_draft_rejects_too_long_summary():
    too_long = "x" * (topic_summaries.MAX_TOPIC_SUMMARY_CHARS + 1)
    with pytest.raises(ValueError):
        _draft(summary=too_long).validate()

def test_list_topics_filters_status_and_orders_by_index():
    db = _FakeSession(rows=[{"topic_index": 1, "end_turn": 50}])
    rows = topic_summaries.list_topics(db, CONV)

    assert rows == [{"topic_index": 1, "end_turn": 50}]
    sql, params = db.calls[0]
    assert "status = :status" in sql
    assert "needs_rebuild = false" in sql
    assert "order by topic_index asc" in sql
    assert params["status"] == "ACTIVE"
    assert params["conversation_id"] == str(CONV)
    assert params["limit"] == topic_summaries.DEFAULT_TOPIC_LIST_LIMIT

def test_list_topics_rejects_unknown_status():
    with pytest.raises(ValueError):
        topic_summaries.list_topics(_FakeSession(), CONV, status="bogus")

def test_list_topics_rebuild_only_filters_pending_rows():
    db = _FakeSession(rows=[{"topic_index": 2, "needs_rebuild": True}])
    rows = topic_summaries.list_topics(db, CONV, valid_only=False, rebuild_only=True)

    assert rows[0]["needs_rebuild"] is True
    sql, _params = db.calls[0]
    assert "needs_rebuild = true" in sql
    assert "needs_rebuild = false" not in sql

def test_list_topics_clamps_limit_and_defaults_to_asc():
    db = _FakeSession(rows=[])
    topic_summaries.list_topics(db, CONV, limit=0)
    assert db.calls[-1][1]["limit"] == 1
    topic_summaries.list_topics(db, CONV, limit=10_000)
    assert db.calls[-1][1]["limit"] == topic_summaries.MAX_TOPIC_LIST_LIMIT
    topic_summaries.list_topics(db, CONV, order="desc")
    assert "order by topic_index desc" in db.calls[-1][0]

def test_latest_topic_takes_desc_first_row():
    db = _FakeSession(rows=[{"topic_index": 3}, {"topic_index": 1}])
    assert topic_summaries.latest_topic(db, CONV)["topic_index"] == 3
    assert "order by topic_index desc" in db.calls[0][0]

def test_get_topic_clamps_index():
    db = _FakeSession(rows=[{"topic_index": 1}])
    assert topic_summaries.get_topic(db, CONV, 0) == {"topic_index": 1}
    assert db.calls[0][1]["topic_index"] == 1

def test_topic_coverage_reads_max_active_end_turn():
    db = _FakeSession(rows=(50,))
    assert topic_summaries.topic_coverage(db, CONV) == 50
    sql, params = db.calls[0]
    assert "max(end_turn)" in sql
    assert "status = 'ACTIVE'" in sql
    assert "needs_rebuild = false" in sql
    assert params["conversation_id"] == str(CONV)

def test_topic_coverage_handles_empty_or_bad_value():
    assert topic_summaries.topic_coverage(_FakeSession(rows=None), CONV) == 0
    assert topic_summaries.topic_coverage(_FakeSession(rows=("x",)), CONV) == 0

def test_topics_needing_rebuild_uses_pending_filter():
    db = _FakeSession(rows=[{"topic_index": 2}])
    assert topic_summaries.topics_needing_rebuild(db, CONV) == [{"topic_index": 2}]
    sql, params = db.calls[0]
    assert "needs_rebuild = true" in sql
    assert "order by topic_index asc" in sql
    assert params["limit"] == 2

def test_mark_topics_stale_only_marks_matching_versions():
    db = _FakeSession(rowcount=1)
    changed = topic_summaries.mark_topics_stale_for_segments(
        db, CONV, [5, 3, 3, 0]
    )

    assert changed == 1
    sql, params = db.calls[0]
    assert "update conversation_topic_summaries" in sql
    assert "set needs_rebuild = true" in sql
    assert "s.segment_index = any(:segment_indexes)" in sql
    assert "<> s.summary_version" in sql
    assert "delete" not in sql.lower()
    assert params["segment_indexes"] == [1, 3, 5]
    assert params["conversation_id"] == str(CONV)

def test_mark_topics_stale_without_indexes_is_noop():
    db = _FakeSession()
    assert topic_summaries.mark_topics_stale_for_segments(db, CONV, []) == 0
    assert db.calls == []

def test_invalidate_topics_from_only_moves_status():
    db = _FakeSession(rowcount=2)
    assert topic_summaries.invalidate_topics_from(db, CONV, 6, reason="deleted") == 2
    sql, params = db.calls[0]
    assert "set status = 'INVALIDATED'" in sql
    assert "start_segment >= :from_segment" in sql
    assert "delete" not in sql.lower()
    assert params["from_segment"] == 6
    assert params["reason"] == "deleted"